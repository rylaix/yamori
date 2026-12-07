# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Main window: navigation shell and the wiring between pages and services."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Final

from PySide6.QtCore import QEvent, QMimeData, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QResizeEvent,
    QShortcut,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from yamori.browser import bridge
from yamori.config import FxTwitterMode, Settings
from yamori.domain.links import PostLink, extract_post_links, parse_post_link, pin_link
from yamori.domain.models import ArchivedPost, Author
from yamori.providers.timeline import ProfileLister
from yamori.services.archiver import ArchiveOutcome, Archiver, needs_animation_upgrade
from yamori.services.container import AppServices
from yamori.services.library_transfer import (
    DATABASE_NAME,
    ExportPlan,
    ExportSummary,
    ImportSummary,
    LibraryCatalog,
    LibrarySource,
    LibraryTransferError,
    catalog_library,
    export_library,
    import_library,
    open_source,
    plan_import,
)
from yamori.services.updates import Release, UpdateChecker
from yamori.sources.telegram_export import DiscoveredLink, ExportFormatError, load_saved_messages
from yamori.storage.library_format import SUFFIX, LibraryManifest
from yamori.storage.repository import FolderNameError, LinkState
from yamori.ui import icons, motion
from yamori.ui.boards import BoardsDialog
from yamori.ui.clipboard import copy_media
from yamori.ui.dialogs import PasteLinksDialog
from yamori.ui.external import ExternalOpener
from yamori.ui.formatting import file_size
from yamori.ui.heap import HeapTrimmer
from yamori.ui.images import ImageCache
from yamori.ui.library_export import ExportDialog
from yamori.ui.media_viewer import MediaViewer
from yamori.ui.pages.library import LibraryPage
from yamori.ui.pages.queue import QueuePage
from yamori.ui.pages.settings import SettingsPage
from yamori.ui.post_view import ViewerItem, ViewerRequest
from yamori.ui.profile_download import ProfileDownloadDialog
from yamori.ui.site_window import SiteWindow
from yamori.ui.site_window import available as site_windows_available
from yamori.ui.theme import TOKENS
from yamori.ui.widgets import StarfieldRail, Toast, ToastKind, UpdateBanner
from yamori.ui.workers import ArchiveQueue, BackgroundRunner

log = logging.getLogger(__name__)

_EXPORT_SUFFIXES: Final = frozenset({".json", ".html", ".htm"})
_REFRESH_DEBOUNCE_MS: Final = 120
_UPDATE_INTERVAL_MS: Final = 24 * 60 * 60 * 1000
_FIRST_UPDATE_CHECK_MS: Final = 5000
_BOARD_SYNC_MS: Final = 3 * 60 * 60 * 1000
_FIRST_BOARD_SYNC_MS: Final = 60_000


class _ProgressRelay(QObject):
    """Carries progress from a background job to the GUI thread."""

    progress = Signal(str)


def _upgrade_one(archiver: Archiver, archived: ArchivedPost) -> str | None:
    return archived.id if archiver.upgrade_animations(archived) is not None else None


class MainWindow(QMainWindow):
    def __init__(self, services: AppServices) -> None:
        super().__init__()
        self._services = services
        motion.set_enabled(services.settings.animations)
        self._images = ImageCache()
        self._heap = HeapTrimmer(self)
        self._runner = BackgroundRunner(services.settings.parallel_downloads, self)
        self._io = BackgroundRunner(1, self)  # imports / disk scans, never blocked by downloads
        # GIF → WebP conversion is slow (ffmpeg, minutes per file); it must never delay imports.
        self._convert = BackgroundRunner(1, self)
        self._scans = BackgroundRunner(2, self)  # profile timelines, page by page
        self._lister = ProfileLister(services.http, services.parser)
        self._profile_dialogs: dict[str, ProfileDownloadDialog] = {}
        self._moving_library = False  # an export or import is running
        self._transfer_relay = _ProgressRelay(self)
        self._queue = ArchiveQueue(services.archiver, self._runner, self)
        self._opener = ExternalOpener(
            services.context.host_environment, services.context.sandboxed, self
        )
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(_REFRESH_DEBOUNCE_MS)
        self._refresh_timer.timeout.connect(self._refresh_queue)
        self._updates = UpdateChecker(services.http, services.parser)
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(_UPDATE_INTERVAL_MS)
        self._update_timer.timeout.connect(self._check_updates)
        runtime = services.context.paths.runtime
        self._pinterest = SiteWindow(runtime / "pinterest", "pinterest", "Pinterest", self)
        self._x_window = SiteWindow(runtime / "x", "x", "X", self)
        self._awaiting: set[str] = set()  # pins whose page the Pinterest window is fetching
        self._checking: set[str] = set()  # followed boards the window is scrolling through
        self._boards_dialog: BoardsDialog | None = None
        self._board_timer = QTimer(self)
        self._board_timer.setInterval(_BOARD_SYNC_MS)
        self._board_timer.timeout.connect(self._check_boards)

        self.setWindowTitle("Yamori")
        self.setWindowIcon(QIcon(icons.brand(128)))
        self.resize(1360, 860)
        self.setMinimumSize(640, 520)
        self.setAcceptDrops(True)

        self._library = LibraryPage(services.media_store, self._images)
        self._queue_page = QueuePage()
        self._settings_page = SettingsPage(services.settings, services.context)
        shell = self._build_shell()
        self._viewer = MediaViewer(shell)
        self._toast = Toast(shell)
        self._connect()
        self._install_shortcuts()

        self._library.set_folders(services.repository.folders())
        self._library.set_entries(services.repository.entries())
        self._refresh_queue()
        if services.settings.auto_archive:
            QTimer.singleShot(400, self._archive_pending)
        QTimer.singleShot(1200, self._upgrade_legacy_gifs)
        if site_windows_available():
            QTimer.singleShot(_FIRST_BOARD_SYNC_MS, self._check_boards)
            self._board_timer.start()
        if services.settings.check_updates:
            QTimer.singleShot(_FIRST_UPDATE_CHECK_MS, self._check_updates)
            self._update_timer.start()

    # -- shell -------------------------------------------------------------------------------

    def _build_shell(self) -> QWidget:
        root = QWidget()
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        rail = StarfieldRail()
        rail.setObjectName("NavRail")
        rail.setFixedWidth(84)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(10, 16, 10, 16)
        rail_layout.setSpacing(6)
        mark = QLabel()
        mark.setPixmap(icons.brand(40))
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setToolTip("Yamori 夜守, a Rylaix tool")
        rail_layout.addWidget(mark)
        rail_layout.addSpacing(18)

        self._pages = motion.AnimatedStack(Qt.Orientation.Vertical, 36)
        self._nav_indicator = motion.SlidingIndicator(rail)
        self._nav = QButtonGroup(self)
        self._nav.setExclusive(True)
        for index, (label, icon_name, page) in enumerate(
            (
                ("Library", "library", self._library),
                ("Queue", "queue", self._queue_page),
                ("Settings", "settings", self._settings_page),
            )
        ):
            self._pages.addWidget(page)
            entry = QToolButton()
            entry.setText(label)
            entry.setIcon(icons.icon(icon_name, TOKENS.muted, active=TOKENS.text, size=22))
            entry.setIconSize(QSize(22, 22))
            entry.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            entry.setCheckable(True)
            entry.setChecked(index == 0)
            entry.setFixedSize(64, 60)
            entry.setCursor(Qt.CursorShape.PointingHandCursor)
            entry.setToolTip(f"{label} (Ctrl+{index + 1})")
            self._nav.addButton(entry, index)
            rail_layout.addWidget(entry, alignment=Qt.AlignmentFlag.AlignHCenter)
        rail_layout.addSpacing(10)
        rail_layout.addWidget(self._pinterest_button(), alignment=Qt.AlignmentFlag.AlignHCenter)
        rail_layout.addWidget(self._x_button(), alignment=Qt.AlignmentFlag.AlignHCenter)
        rail_layout.addStretch(1)
        shield = QLabel()
        sandboxed = self._services.context.sandboxed
        shield.setPixmap(icons.pixmap("shield", TOKENS.success if sandboxed else TOKENS.faint, 20))
        shield.setToolTip(
            "Running inside the bubblewrap sandbox" if sandboxed else "Not sandboxed (see Settings)"
        )
        shield.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rail_layout.addWidget(shield)
        self._nav.idClicked.connect(self._switch_page)
        rail.installEventFilter(self)

        layout.addWidget(rail)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._update_banner = UpdateBanner()
        column.addWidget(self._update_banner)
        column.addWidget(self._pages, 1)
        layout.addLayout(column, 1)
        self.setCentralWidget(root)
        return root

    def _pinterest_button(self) -> QToolButton:
        entry = QToolButton()
        entry.setText("Pinterest")
        entry.setIcon(icons.icon("pin", TOKENS.muted, active=TOKENS.text, size=22))
        entry.setIconSize(QSize(22, 22))
        entry.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        entry.setFixedSize(64, 60)
        entry.setCursor(Qt.CursorShape.PointingHandCursor)
        if site_windows_available():
            entry.setToolTip("Browse Pinterest and save pins and boards")
            entry.clicked.connect(self._pinterest.show)
        else:
            entry.setEnabled(False)
            entry.setToolTip("This build of Yamori does not include the Pinterest window")
        return entry

    def _x_button(self) -> QToolButton:
        entry = QToolButton()
        entry.setText("X")
        entry.setIcon(icons.icon("reply", TOKENS.muted, active=TOKENS.text, size=22))
        entry.setIconSize(QSize(22, 22))
        entry.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        entry.setFixedSize(64, 60)
        entry.setCursor(Qt.CursorShape.PointingHandCursor)
        if site_windows_available():
            entry.setToolTip("Browse X, signed in or not, and save posts")
            entry.clicked.connect(self._x_window.show)
        else:
            entry.setEnabled(False)
            entry.setToolTip("This build of Yamori does not include the X window")
        return entry

    def _connect(self) -> None:
        library = self._library
        library.link_requested.connect(self._open_link)
        library.media_requested.connect(self._open_media)
        library.reveal_requested.connect(self._reveal_post)
        library.profile_download_requested.connect(self._download_profile)
        library.copy_requested.connect(self._copy_text)
        library.copy_media_requested.connect(self._copy_media)
        self._viewer.message.connect(self._toast.show_message)
        self._viewer.reveal_requested.connect(self._reveal_post)
        library.import_requested.connect(self._choose_export)
        library.paste_requested.connect(self._paste_clipboard)
        library.delete_requested.connect(self._delete_posts)
        library.refetch_requested.connect(self._refetch)
        library.favorite_requested.connect(self._set_favorite)
        library.add_to_folder_requested.connect(self._add_to_folder)
        library.remove_from_folder_requested.connect(self._remove_from_folder)
        library.create_folder_requested.connect(self._create_folder)
        library.rename_folder_requested.connect(self._rename_folder)
        library.delete_folder_requested.connect(self._delete_folder)

        queue = self._queue_page
        queue.import_requested.connect(self._choose_export)
        queue.paste_requested.connect(lambda: self._paste_links(""))
        queue.archive_pending_requested.connect(self._archive_pending)
        queue.retry_requested.connect(self._retry_failed)
        queue.requeue_requested.connect(self._requeue)
        queue.remove_requested.connect(self._forget_links)

        self._settings_page.settings_submitted.connect(self._apply_settings)
        self._settings_page.check_updates_requested.connect(
            lambda: self._check_updates(manual=True)
        )
        self._update_banner.open_requested.connect(self._open_link)
        self._update_banner.skip_requested.connect(self._skip_release)
        self._settings_page.export_library_requested.connect(self._export_library)
        self._transfer_relay.progress.connect(self._toast.show_progress)
        self._settings_page.import_library_requested.connect(self._import_library)
        self._settings_page.reveal_data_requested.connect(
            lambda: self._opener.reveal_folder(self._services.context.paths.data)
        )

        self._pinterest.pins_found.connect(self._on_pins_found)
        self._pinterest.page_received.connect(self._on_pin_page)
        self._pinterest.pins_missing.connect(self._on_pins_missing)
        self._pinterest.follow_requested.connect(self._on_follow_board)
        self._pinterest.board_checked.connect(self._on_board_checked)
        self._queue_page.boards_requested.connect(self._show_boards)
        self._pinterest.stopped.connect(self._on_pinterest_stopped)
        self._pinterest.open_requested.connect(self._open_link)
        self._pinterest.signed_out.connect(
            lambda: self._toast.show_message(
                "Signed out of Pinterest. The window's cookies and cache are deleted.",
                ToastKind.SUCCESS,
            )
        )
        self._pinterest.failed.connect(lambda text: self._toast.show_message(text, ToastKind.ERROR))
        self._x_window.posts_found.connect(self._on_x_posts)
        self._x_window.open_requested.connect(self._open_link)
        self._x_window.signed_out.connect(
            lambda: self._toast.show_message(
                "Signed out of X. The window's cookies and cache are deleted.", ToastKind.SUCCESS
            )
        )
        self._x_window.failed.connect(lambda text: self._toast.show_message(text, ToastKind.ERROR))

        self._queue.outcome.connect(self._on_outcome)
        self._queue.progress.connect(self._queue_page.set_progress)
        self._queue.drained.connect(self._on_drained)

    def _install_shortcuts(self) -> None:
        bindings = (
            (QKeySequence.StandardKey.Paste, self._paste_from_clipboard),
            (QKeySequence.StandardKey.Copy, self._copy_from_selection),
            (QKeySequence.StandardKey.Find, self._focus_search),
            (QKeySequence("Ctrl+I"), self._choose_export),
            (QKeySequence(Qt.Key.Key_Delete), self._delete_current),
            (QKeySequence("Ctrl+1"), lambda: self._switch_page(0)),
            (QKeySequence("Ctrl+2"), lambda: self._switch_page(1)),
            (QKeySequence("Ctrl+3"), lambda: self._switch_page(2)),
        )
        for sequence, handler in bindings:
            QShortcut(sequence, self, handler)

    def _focus_search(self) -> None:
        self._switch_page(0)
        self._library.focus_search()

    def _switch_page(self, index: int) -> None:
        self._pages.setCurrentIndex(index)
        self._nav.button(index).setChecked(True)
        self._nav_indicator.follow(self._nav.button(index))
        if self._pages.currentWidget() is self._settings_page:
            self._measure_storage()

    # -- importing ---------------------------------------------------------------------------

    def _choose_export(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Telegram export",
            str(self._services.context.paths.inbox),
            "Telegram export (result.json messages*.html *.json *.html);;All files (*)",
            options=QFileDialog.Option.DontUseNativeDialog | QFileDialog.Option.ReadOnly,
        )
        if path:
            self._import_export(Path(path))

    def _import_export(self, path: Path) -> None:
        self._toast.show_message(f"Reading {path.name}…")
        self._io.submit(
            lambda: load_saved_messages(path, self._services.parser),
            self._on_export_loaded,
            self._on_import_failed,
        )

    def _on_export_loaded(self, discovered: list[DiscoveredLink]) -> None:
        self._enqueue((d.link for d in discovered), source="telegram", found=len(discovered))

    def _on_import_failed(self, error: Exception) -> None:
        message = (
            str(error)
            if isinstance(error, ExportFormatError | OSError)
            else "Unexpected file format."
        )
        self._toast.show_message(f"Import failed: {message}", ToastKind.ERROR, 6000)

    def _paste_from_clipboard(self) -> None:
        focused = QApplication.focusWidget()
        if isinstance(focused, QLineEdit | QPlainTextEdit):
            return  # let text fields handle their own paste
        self._paste_clipboard()

    def _paste_clipboard(self) -> None:
        """Queue the links in the clipboard, or open the paste dialog if it holds none."""
        text = QGuiApplication.clipboard().text()
        links = extract_post_links(text)
        if links:
            self._enqueue(links, source="clipboard", found=len(links))
        else:
            self._paste_links(text)

    def _paste_links(self, initial: str) -> None:
        dialog = PasteLinksDialog(initial, self)
        if dialog.exec() and dialog.links:
            self._enqueue(dialog.links, source="manual", found=len(dialog.links))

    def _enqueue(self, links: Iterable[PostLink], *, source: str, found: int) -> None:
        added = self._services.repository.enqueue(links, source)
        self._refresh_queue()
        if not found:
            self._toast.show_message("No X post or Pinterest pin links found.", ToastKind.ERROR)
            return
        known = found - len(added)
        detail = f" ({known} already known)" if known else ""
        self._toast.show_message(
            f"{len(added)} new link{'s' * (len(added) != 1)} queued{detail}.",
            ToastKind.SUCCESS,
        )
        if added and self._services.settings.auto_archive:
            self._submit(added)

    # -- moving the library -------------------------------------------------------------------

    def _reporter(self, verb: str) -> Callable[[int, int], None]:
        """A progress callback for a background job that shows the percentage, now and then."""
        relay, shown = self._transfer_relay, [-1]

        def report(done: int, total: int) -> None:
            percent = done * 100 // max(total, 1)
            if percent != shown[0]:
                shown[0] = percent
                relay.progress.emit(f"{verb}… {percent}%")

        return report

    def _export_library(self) -> None:
        if self._moving_library:
            self._toast.show_message("The library is being moved already.", ToastKind.ERROR)
            return
        repository, store = self._services.repository, self._services.media_store
        dialog = ExportDialog(repository.folders(), self)
        dialog.export_requested.connect(self._write_export)
        open_dialog: list[ExportDialog] = [dialog]  # emptied once closed: counting may outlast it

        def counted(catalog: LibraryCatalog) -> None:
            if open_dialog:
                open_dialog[0].set_catalog(catalog)

        self._io.submit(
            lambda: catalog_library(repository, store), counted, self._on_transfer_failed
        )
        dialog.exec()
        open_dialog.clear()
        dialog.deleteLater()

    def _write_export(self, plan: ExportPlan) -> None:
        folder = self._services.context.paths.data / "exports"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        suggested = folder / f"yamori-library-{datetime.now():%Y-%m-%d}{SUFFIX}"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export library",
            str(suggested),
            f"Yamori library (*{SUFFIX})",
            options=QFileDialog.Option.DontUseNativeDialog,
        )
        if not path:
            return
        self._moving_library = True
        self._toast.show_progress("Exporting library…")
        store = self._services.media_store
        report = self._reporter("Exporting library")
        self._io.submit(
            lambda: export_library(plan, store, Path(path), progress=report),
            self._on_exported,
            self._on_transfer_failed,
        )

    def _on_exported(self, summary: ExportSummary) -> None:
        self._moving_library = False
        noun = "post" if summary.posts == 1 else "posts"
        where = (
            summary.paths[0].name
            if len(summary.paths) == 1
            else f"{len(summary.paths)} files in {summary.paths[0].parent.name}/"
        )
        self._toast.show_message(
            f"Exported {summary.posts} {noun} ({file_size(summary.size)}) to {where}.",
            ToastKind.SUCCESS,
            6000,
        )

    def _import_library(self, replace: bool) -> None:
        if self._moving_library:
            self._toast.show_message("The library is being moved already.", ToastKind.ERROR)
            return
        if replace and (self._queue.busy or self._awaiting or self._checking):
            self._toast.show_message(
                "Wait until the queue has finished, then replace the library.", ToastKind.ERROR
            )
            return
        paths = self._services.context.paths
        start = paths.data / "exports"
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Replace library with" if replace else "Import library",
            str(start if start.is_dir() else paths.inbox),
            f"Yamori library (*{SUFFIX} {DATABASE_NAME});;All files (*)",
            options=QFileDialog.Option.DontUseNativeDialog | QFileDialog.Option.ReadOnly,
        )
        if not path:
            return
        chosen = Path(path)
        if chosen.resolve() in {paths.database.resolve(), paths.data.resolve()}:
            self._toast.show_message("That is this library.", ToastKind.ERROR)
            return
        self._moving_library = True
        self._toast.show_progress("Reading the library…")
        parser = self._services.parser

        def load() -> tuple[LibrarySource, LibraryManifest]:
            source = open_source(chosen)
            try:
                return source, source.read_manifest(parser)
            except BaseException:
                source.close()
                raise

        self._io.submit(load, partial(self._confirm_import, replace), self._on_transfer_failed)

    def _confirm_import(self, replace: bool, loaded: tuple[LibrarySource, LibraryManifest]) -> None:
        source, manifest = loaded
        repository = self._services.repository
        current = repository.post_keys()
        new, already = plan_import(manifest, set() if replace else current)
        total = len(manifest.posts)
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        backup = self._services.context.paths.data / f"replaced-{stamp}"
        box = QMessageBox(self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setStandardButtons(QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if replace:
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Replace library")
            box.setText(
                f"Replace your library ({len(current)} posts) with {source.label} ({total} posts)?"
            )
            box.setInformativeText(
                f"Your current library is moved to data/{backup.name} first, so nothing is "
                "lost. You can import it back from there, or delete that folder once you no "
                "longer need it. Settings stay as they are."
            )
            box.button(QMessageBox.StandardButton.Yes).setText("Replace library")
        else:
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Import library")
            box.setText(f"Add {new} new post{'s' * (new != 1)} from {source.label}?")
            box.setInformativeText(
                f"{already} of its {total} posts are in your library already and stay as they "
                "are. Favorites, folders and followed boards are combined."
            )
            box.button(QMessageBox.StandardButton.Yes).setText(
                f"Import {new} post{'s' * (new != 1)}" if new else "Combine folders"
            )
        if box.exec() != QMessageBox.StandardButton.Yes:
            source.close()
            self._moving_library = False
            self._toast.hide()
            return
        services = self._services
        busy = {link_id for link_id in current if self._queue.is_active(link_id)}
        report = self._reporter("Replacing library" if replace else "Importing library")
        report(0, 1)

        def run() -> ImportSummary:
            try:
                return import_library(
                    source,
                    manifest,
                    services.repository,
                    services.media_store,
                    max_file_bytes=services.settings.max_media_bytes,
                    replace_into=backup if replace else None,
                    busy=busy,
                    progress=report,
                )
            finally:
                source.close()

        self._io.submit(run, self._on_imported, self._on_transfer_failed)

    def _on_imported(self, summary: ImportSummary) -> None:
        self._moving_library = False
        repository = self._services.repository
        self._library.set_folders(repository.folders())
        self._library.set_entries(repository.entries())
        self._refresh_queue()
        self._refresh_boards()
        parts = [f"{summary.added} post{'s' * (summary.added != 1)} imported"]
        if summary.already:
            parts.append(f"{summary.already} already here")
        if summary.missing_files:
            parts.append(f"{summary.missing_files} files missing or unreadable")
        if summary.skipped:
            parts.append(f"{summary.skipped} skipped while downloading")
        text = ", ".join(parts) + "."
        if summary.backup is not None:
            text += f" The old library is in data/{summary.backup.name}."
        self._toast.show_message(text, ToastKind.SUCCESS, 8000)
        if self._services.settings.auto_archive:
            self._archive_pending()

    def _on_transfer_failed(self, error: Exception) -> None:
        self._moving_library = False
        message = (
            str(error)
            if isinstance(error, LibraryTransferError | OSError)
            else f"Unexpected error: {error}"
        )
        self._toast.show_message(message, ToastKind.ERROR, 8000)

    # -- profiles ----------------------------------------------------------------------------

    def _download_profile(self, author: Author) -> None:
        key = author.handle.casefold()
        dialog = self._profile_dialogs.get(key)
        if dialog is None:
            dialog = ProfileDownloadDialog(
                author,
                self._lister,
                self._services.repository,
                self._scans,
                fxtwitter_off=self._services.settings.fxtwitter is FxTwitterMode.OFF,
                parent=self,
            )
            dialog.queue_requested.connect(partial(self._queue_profile_posts, author.handle))
            dialog.finished.connect(partial(self._forget_profile_dialog, key))
            self._profile_dialogs[key] = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _forget_profile_dialog(self, key: str, _result: int = 0) -> None:
        dialog = self._profile_dialogs.pop(key, None)
        if dialog is not None:
            dialog.deleteLater()

    def _queue_profile_posts(self, handle: str, links: list[PostLink]) -> None:
        repository = self._services.repository
        added = {link.post_id for link in repository.enqueue(links, "profile")}
        repository.revive(link.post_id for link in links if link.post_id not in added)
        self._refresh_queue()
        count = len(links)
        self._toast.show_message(
            f"{count} post{'s' * (count != 1)} from @{handle} queued.", ToastKind.SUCCESS
        )
        if self._services.settings.auto_archive:
            self._submit(links)

    # -- Pinterest window --------------------------------------------------------------------

    def _on_pins_found(self, found: bridge.PinsFound) -> None:
        if not found.ids:
            self._toast.show_message(
                "Pinterest only shows these pins to signed-in visitors. Sign in to save them.",
                ToastKind.ERROR,
                6000,
            )
            return
        links = [pin_link(pin_id) for pin_id in found.ids]
        repository = self._services.repository
        added = repository.enqueue(links, "pinterest")
        known = {link.post_id for link in added}
        revived = repository.revive(link.post_id for link in links if link.post_id not in known)
        retry = {*known, *revived}
        self._announce_queued(links, retry, "pin")
        self._refresh_queue()
        if retry and self._services.settings.auto_archive:
            self._submit([link for link in links if link.post_id in retry])

    def _on_x_posts(self, found: bridge.PostsFound) -> None:
        candidates = (parse_post_link(f"https://x.com/i/status/{i}") for i in found.ids)
        links = [link for link in candidates if link is not None]
        repository = self._services.repository
        known = {link.post_id for link in repository.enqueue(links, "x-window")}
        revived = repository.revive(link.post_id for link in links if link.post_id not in known)
        retry = {*known, *revived}
        self._announce_queued(links, retry, "post")
        self._refresh_queue()
        if retry and self._services.settings.auto_archive:
            self._submit([link for link in links if link.post_id in retry])

    def _announce_queued(self, links: list[PostLink], queued: set[str], noun: str) -> None:
        """Say how many of `links` were queued, and where the others already are."""
        others = [link.post_id for link in links if link.post_id not in queued]
        states = self._services.repository.states(others)
        saved = sum(1 for key in others if states.get(key) is LinkState.ARCHIVED)
        waiting = len(others) - saved
        notes = [f"{saved} already in your library"] if saved else []
        if waiting:
            notes.append(f"{waiting} already in the queue")
        detail = f" ({', '.join(notes)})" if notes else ""
        self._toast.show_message(
            f"{len(queued)} {noun}{'s' * (len(queued) != 1)} queued{detail}.", ToastKind.SUCCESS
        )

    def _submit(self, links: Iterable[PostLink]) -> None:
        """Archive `links`; pins go through the Pinterest window if it may hold a sign-in.

        Pinterest hides many pins from logged-out visitors (secret boards, mature content),
        so a pin page fetched with the window's session reaches far more of them.
        """
        direct: list[PostLink] = []
        via_window: list[PostLink] = []
        use_window = site_windows_available() and self._pinterest.has_session
        for link in links:
            if (
                use_window
                and link.post_id.startswith("p")
                and not self._queue.is_active(link.post_id)
            ):
                via_window.append(link)
            else:
                direct.append(link)
        if direct:
            self._queue.submit(direct)
        fresh = [link.post_id for link in via_window if link.post_id not in self._awaiting]
        if fresh:
            self._awaiting.update(fresh)
            self._pinterest.fetch([key.removeprefix("p") for key in fresh])

    def _on_pins_missing(self, message: bridge.PinsMissing) -> None:
        keys = [f"p{pin_id}" for pin_id in message.ids if f"p{pin_id}" in self._awaiting]
        self._awaiting.difference_update(keys)
        self._queue.submit(pin_link(key[1:]) for key in keys)  # try the public page instead

    # -- followed boards ---------------------------------------------------------------------

    def _check_boards(self) -> None:
        boards = self._services.repository.boards()
        if not boards or not site_windows_available():
            return
        if not self._pinterest.has_session:
            for board in boards:
                self._services.repository.record_board_error(
                    board.id, "Sign in in the Pinterest window to sync this board"
                )
            self._refresh_boards()
            return
        for board in boards:
            if board.url not in self._checking:
                self._checking.add(board.url)
                self._pinterest.scan(board.url)
        self._refresh_boards()

    def _on_follow_board(self, message: bridge.FollowBoard) -> None:
        repository = self._services.repository
        try:
            board = repository.follow_board(message.url, message.name)
        except FolderNameError as exc:
            self._toast.show_message(str(exc), ToastKind.ERROR)
            return
        self._library.set_folders(repository.folders())
        self._toast.show_message(
            f"Following “{board.name}”. Its pins go into the folder of the same name.",
            ToastKind.SUCCESS,
        )
        self._checking.add(board.url)
        self._pinterest.scan(board.url)
        self._refresh_boards()

    def _on_board_checked(self, message: bridge.BoardScanned) -> None:
        self._checking.discard(message.url)
        repository = self._services.repository
        board = next((b for b in repository.boards() if b.url == message.url), None)
        if board is None:  # unfollowed meanwhile
            return
        if message.error and not message.ids:
            repository.record_board_error(board.id, message.error)
            self._refresh_boards()
            return
        keys = [f"p{pin_id}" for pin_id in message.ids]
        new = repository.record_board_check(
            board.id, keys, complete=message.complete and not message.error, name=message.name
        )
        if message.error:
            repository.record_board_error(board.id, message.error)
        if board.folder_id is not None:
            repository.add_to_folder(board.folder_id, keys)  # pins already in the library
            self._library.apply_entries(repository.entries(keys))
        if new:
            links = [pin_link(key[1:]) for key in new]
            added = {link.post_id for link in repository.enqueue(links, "board")}
            retry = added | set(repository.revive(key for key in new if key not in added))
            self._submit([link for link in links if link.post_id in retry])
            self._refresh_queue()
            if retry and board.checked_at is not None:
                self._toast.show_message(
                    f"{len(retry)} new pin{'s' * (len(retry) != 1)} on “{board.name}”.",
                    ToastKind.SUCCESS,
                )
        self._refresh_boards()

    def _show_boards(self) -> None:
        if self._boards_dialog is None:
            dialog = BoardsDialog(self)
            dialog.check_requested.connect(self._check_boards)
            dialog.unfollow_requested.connect(self._unfollow_board)
            dialog.open_requested.connect(self._pinterest.show)
            self._boards_dialog = dialog
        self._refresh_boards()
        self._boards_dialog.show()
        self._boards_dialog.raise_()

    def _unfollow_board(self, board_id: int) -> None:
        self._services.repository.unfollow_board(board_id)
        self._refresh_boards()

    def _refresh_boards(self) -> None:
        if self._boards_dialog is not None:
            self._boards_dialog.set_boards(
                self._services.repository.boards(), checking=bool(self._checking)
            )

    def _on_pinterest_stopped(self) -> None:
        if self._checking:
            self._checking.clear()
            self._refresh_boards()
        if self._awaiting:
            keys = sorted(self._awaiting)
            self._awaiting.clear()
            self._queue.submit(pin_link(key[1:]) for key in keys)

    def _on_pin_page(self, message: bridge.PinPage) -> None:
        """A pin page: one Yamori asked for, or one the user saved (even if deleted before)."""
        link = pin_link(message.pin_id)
        if link.post_id in self._awaiting:
            self._awaiting.discard(link.post_id)
            self._services.archiver.supply_page(link.post_id, message.page)
            self._queue.submit([link])
            return
        repository = self._services.repository
        if not repository.enqueue([link], "pinterest") and not repository.revive(
            [link.post_id], deleted=True
        ):
            self._toast.show_message("This pin is already in your library.")
            return
        self._services.archiver.supply_page(link.post_id, message.page)
        self._refresh_queue()
        self._queue.submit([link])
        self._toast.show_message("Saving the pin…")

    # -- archiving ---------------------------------------------------------------------------

    def _archive_pending(self) -> None:
        self._submit(self._services.repository.links_in(LinkState.PENDING))
        self._refresh_queue()

    def _retry_failed(self) -> None:
        links = self._services.repository.links_in(LinkState.FAILED, LinkState.UNAVAILABLE)
        self._requeue([link.post_id for link in links])

    def _requeue(self, post_ids: list[str]) -> None:
        repository = self._services.repository
        repository.requeue(post_ids)
        wanted = set(post_ids)
        self._submit(
            [link for link in repository.links_in(LinkState.PENDING) if link.post_id in wanted]
        )
        self._refresh_queue()

    def _forget_links(self, post_ids: list[str]) -> None:
        self._services.repository.forget_links(
            pid for pid in post_ids if not self._queue.is_active(pid)
        )
        self._refresh_queue()

    def _on_outcome(self, outcome: ArchiveOutcome) -> None:
        if outcome.archived is not None:
            key = outcome.archived.id  # differs from the link for pin.it short links
            repository = self._services.repository
            for folder_id in repository.board_folders(key):
                repository.add_to_folder(folder_id, [key])
            self._library.apply_entries(repository.entries([key]))
        self._refresh_timer.start()

    def _on_drained(self, archived: int, failed: int) -> None:
        # Only this batch counts: failures left over from earlier runs are on the Queue page.
        saved = f"{archived} post{'s' * (archived != 1)} archived"
        if not failed:
            self._toast.show_message(f"{saved}.", ToastKind.SUCCESS)
        else:
            if archived:
                text = f"{saved}, {failed} could not be archived (see Queue)."
            else:
                text = f"{failed} post{'s' * (failed != 1)} could not be archived (see Queue)."
            self._toast.show_message(text, ToastKind.ERROR)
        self._refresh_queue()

    def _refresh_queue(self) -> None:
        records = self._services.repository.links()
        working = {r.post_id for r in records if self._queue.is_active(r.post_id)}
        self._queue_page.set_records(records, working)

    # -- post actions ------------------------------------------------------------------------

    def _open_link(self, url: str) -> None:
        self._opener.request_open(url, self)

    def _open_media(self, request: ViewerRequest) -> None:
        self._viewer.open(request)

    def _copy_media(self, items: list[ViewerItem]) -> None:
        self._toast.show_message(copy_media(items))

    def _copy_from_selection(self) -> None:
        """Ctrl+C: selected text where there is some, otherwise the selected posts' media."""
        focused = QApplication.focusWidget()
        if isinstance(focused, QLineEdit | QPlainTextEdit):
            return
        if isinstance(focused, QLabel) and focused.hasSelectedText():
            QGuiApplication.clipboard().setText(focused.selectedText())
            return
        if self._pages.currentWidget() is self._library:
            self._library.copy_selected_media()

    def _copy_text(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)
        self._toast.show_message("Link copied to clipboard.")

    def _reveal_post(self, post_id: str) -> None:
        folder = self._services.media_store.folder(post_id)
        if not self._opener.reveal_folder(folder):
            self._toast.show_message("Folder path copied to clipboard.")

    def _refetch(self, post_ids: list[str]) -> None:
        self._requeue(post_ids)
        noun = "post" if len(post_ids) == 1 else f"{len(post_ids)} posts"
        self._toast.show_message(f"Downloading {noun} again…")

    def _delete_current(self) -> None:
        focused = QApplication.focusWidget()
        if isinstance(focused, QLineEdit | QPlainTextEdit):
            return
        if self._pages.currentWidget() is self._library and (ids := self._library.selected_ids()):
            self._delete_posts(ids)

    def _delete_posts(self, post_ids: list[str]) -> None:
        busy = [pid for pid in post_ids if self._queue.is_active(pid)]
        post_ids = [pid for pid in post_ids if pid not in busy]
        if not post_ids:
            self._toast.show_message("Those posts are being downloaded right now.", ToastKind.ERROR)
            return
        repository = self._services.repository
        entries = repository.entries(post_ids)
        files = sum(len(e.archived.post.media) for e in entries)
        count = len(entries)
        box = QMessageBox(self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Delete posts" if count > 1 else "Delete post")
        box.setText(
            f"Delete {count} posts from your library?"
            if count > 1
            else "Delete this post from your library?"
        )
        skipped = f" {len(busy)} post(s) currently downloading are skipped." if busy else ""
        box.setInformativeText(
            f"{files} media file(s), saved avatars and metadata are removed from disk. Deleted "
            f"posts will not be downloaded again if they show up in a later import.{skipped}"
        )
        box.setStandardButtons(QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes)
        box.button(QMessageBox.StandardButton.Yes).setText(
            f"Delete {count}" if count > 1 else "Delete"
        )
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        repository.delete_posts(post_ids)
        for post_id in post_ids:
            self._services.media_store.delete(post_id)
        self._library.remove(post_ids)
        self._refresh_queue()
        self._toast.show_message(f"{count} post{'s' * (count != 1)} deleted.")

    # -- organisation ------------------------------------------------------------------------

    def _set_favorite(self, post_ids: list[str], favorite: bool) -> None:
        self._services.repository.set_favorite(post_ids, favorite)
        self._reload_entries(post_ids)
        verb = "added to" if favorite else "removed from"
        self._toast.show_message(
            f"{len(post_ids)} post{'s' * (len(post_ids) != 1)} {verb} favorites."
        )

    def _add_to_folder(self, post_ids: list[str], folder_id: int) -> None:
        self._services.repository.add_to_folder(folder_id, post_ids)
        self._reload_entries(post_ids)
        self._toast.show_message(f"Added to “{self._folder_name(folder_id)}”.", ToastKind.SUCCESS)

    def _remove_from_folder(self, post_ids: list[str], folder_id: int) -> None:
        self._services.repository.remove_from_folder(folder_id, post_ids)
        self._reload_entries(post_ids)
        self._toast.show_message(f"Removed from “{self._folder_name(folder_id)}”.")

    def _create_folder(self, name: str, post_ids: list[str]) -> None:
        try:
            folder = self._services.repository.create_folder(name)
        except FolderNameError as exc:
            self._toast.show_message(str(exc), ToastKind.ERROR)
            return
        self._library.set_folders(self._services.repository.folders())
        if post_ids:
            self._add_to_folder(post_ids, folder.id)
        else:
            self._toast.show_message(f"Folder “{folder.name}” created.", ToastKind.SUCCESS)

    def _rename_folder(self, folder_id: int, name: str) -> None:
        try:
            self._services.repository.rename_folder(folder_id, name)
        except FolderNameError as exc:
            self._toast.show_message(str(exc), ToastKind.ERROR)
            return
        self._library.set_folders(self._services.repository.folders())

    def _delete_folder(self, folder_id: int) -> None:
        name = self._folder_name(folder_id)
        box = QMessageBox(self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Delete folder")
        box.setText(f"Delete the folder “{name}”?")
        box.setInformativeText("Only the folder is removed. Its posts stay in your library.")
        box.setStandardButtons(QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes)
        box.button(QMessageBox.StandardButton.Yes).setText("Delete folder")
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        repository = self._services.repository
        repository.delete_folder(folder_id)
        self._library.set_folders(repository.folders())
        self._library.set_entries(repository.entries())

    def _upgrade_legacy_gifs(self) -> None:
        """Convert GIFs archived as MP4 by older versions into animated WebP, in the background."""
        candidates = [
            entry.archived
            for entry in self._services.repository.entries()
            if needs_animation_upgrade(entry.archived.post) and not self._queue.is_active(entry.id)
        ]
        if not candidates:
            return
        archiver = self._services.archiver
        remaining = len(candidates)
        converted = 0

        def settle(post_id: str | None) -> None:
            # One job per post: each converted post shows up as soon as it is ready.
            nonlocal remaining, converted
            remaining -= 1
            if post_id is not None:
                converted += 1
                self._reload_entries([post_id])
            if remaining == 0 and converted:
                noun = "post" if converted == 1 else "posts"
                self._toast.show_message(f"Converted GIFs in {converted} {noun} to animated WebP.")

        for archived in candidates:
            self._convert.submit(
                partial(_upgrade_one, archiver, archived), settle, lambda _error: settle(None)
            )

    def _reload_entries(self, post_ids: list[str]) -> None:
        self._library.apply_entries(self._services.repository.entries(post_ids))

    def _folder_name(self, folder_id: int) -> str:
        folders = {f.id: f.name for f in self._services.repository.folders()}
        return folders.get(folder_id, "folder")

    # -- settings ----------------------------------------------------------------------------

    def _apply_settings(self, settings: Settings) -> None:
        motion.set_enabled(settings.animations)
        was_checking = self._services.settings.check_updates
        needs_restart = self._services.update_settings(settings)
        if settings.check_updates and not was_checking:
            self._update_timer.start()
            self._check_updates()
        elif not settings.check_updates:
            self._update_timer.stop()
        self._runner.set_max_threads(settings.parallel_downloads)
        if needs_restart:  # everything else applies silently, as it changes
            self._toast.show_message("Restart Yamori to use the new proxy.")

    # -- updates -----------------------------------------------------------------------------

    def _check_updates(self, manual: bool = False) -> None:
        self._settings_page.set_update_status("Checking GitHub…")
        self._io.submit(
            self._updates.check,
            partial(self._on_update_checked, manual),
            partial(self._on_update_failed, manual),
        )

    def _on_update_checked(self, manual: bool, release: Release | None) -> None:
        if release is None:
            self._settings_page.set_update_status(f"Yamori {self._updates.current}, up to date")
            if manual:
                self._toast.show_message("You're on the newest Yamori.", ToastKind.SUCCESS)
            return
        self._settings_page.set_update_status(f"Yamori {release.version} is available")
        if manual or release.version != self._services.settings.skipped_version:
            self._update_banner.show_release(release.version, release.url, release.notes)

    def _on_update_failed(self, manual: bool, error: Exception) -> None:
        log.info("Update check failed: %s", error)
        self._settings_page.set_update_status(f"Yamori {self._updates.current}, check failed")
        if manual:
            self._toast.show_message(f"Couldn't reach GitHub: {error}", ToastKind.ERROR, 6000)

    def _skip_release(self, version: str) -> None:
        self._update_banner.hide()
        skipped = self._services.settings.model_copy(update={"skipped_version": version})
        self._services.update_settings(skipped)
        self._settings_page.load(skipped)
        self._toast.show_message(f"Okay, I won't bring up {version} again.")

    def _measure_storage(self) -> None:
        store = self._services.media_store
        self._io.submit(
            store.size_on_disk, lambda size: self._settings_page.set_storage_usage(file_size(size))
        )

    # -- Qt events ---------------------------------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # Keep the nav highlight under the checked button whenever the rail is laid out anew.
        if event.type() in {QEvent.Type.Show, QEvent.Type.Resize}:
            # Look the checked button up when the timer fires, not now: a page switch may
            # land in between, and following a stale button left the pill on the old page.
            QTimer.singleShot(0, self._place_nav_indicator)
        return super().eventFilter(watched, event)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None:
            motion.ticker().attach(handle)  # pace animations by this window's frames

    def _place_nav_indicator(self) -> None:
        checked = self._nav.checkedButton()
        if checked is not None:
            self._nav_indicator.follow(checked, animate=False)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._droppable(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        mime = event.mimeData()
        local = [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]
        exports = [p for p in local if p.is_dir() or p.suffix.lower() in _EXPORT_SUFFIXES]
        if exports:
            self._import_export(exports[0])
        elif mime.hasText():
            links = extract_post_links(mime.text())
            self._enqueue(links, source="drop", found=len(links))
        event.acceptProposedAction()

    @staticmethod
    def _droppable(mime: QMimeData) -> bool:
        return mime.hasUrls() or mime.hasText()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._toast.reposition()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._pinterest.close()
        self._x_window.close()
        for dialog in list(self._profile_dialogs.values()):
            dialog.close()
        self._scans.shutdown()
        self._runner.shutdown()
        self._io.shutdown()
        self._images.loader.shutdown()
        self._convert.shutdown()
        super().closeEvent(event)
