# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Settings: grouped rows that apply as soon as they change, plus environment details."""

from __future__ import annotations

from typing import Final

from pydantic import ValidationError
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics, QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from yamori import __version__
from yamori.bootstrap import BootContext
from yamori.config import FxTwitterMode, Settings
from yamori.ui.widgets import (
    ChevronComboBox,
    PlainLabel,
    SegmentedControl,
    SettingRow,
    Stepper,
    Switch,
    button,
    hline,
)

_FX_OPTIONS: Final = (
    (FxTwitterMode.OFF, "Never"),
    (FxTwitterMode.FALLBACK, "As fallback"),
    (FxTwitterMode.PREFERRED, "Preferred"),
)
_FX_DETAIL: Final = {
    FxTwitterMode.OFF: "Only X itself is contacted. Some age-restricted posts will be unavailable.",
    FxTwitterMode.FALLBACK: "Used only when X refuses a post. FxTwitter sees those post IDs.",
    FxTwitterMode.PREFERRED: "Asked first, for richer data (banner, bio, views). FxTwitter sees "
    "every post you save.",
}
_SIZE_PRESETS: Final = ((256, "256 MB"), (512, "512 MB"), (1024, "1 GB"), (2048, "2 GB"),
                        (4096, "4 GB"), (8192, "8 GB"))  # fmt: skip
_CONTENT_WIDTH: Final = 860


def _group(title: str, rows: list[QWidget]) -> QFrame:
    panel = QFrame()
    panel.setObjectName("Panel")
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(22, 16, 22, 8)
    layout.setSpacing(0)
    layout.addWidget(PlainLabel(title, "subtitle"))
    layout.addSpacing(4)
    for index, row in enumerate(rows):
        if index:
            layout.addWidget(hline())
        layout.addWidget(row)
    return panel


class SettingsPage(QWidget):
    settings_submitted = Signal(object)
    reveal_data_requested = Signal()
    check_updates_requested = Signal()
    export_library_requested = Signal()
    import_library_requested = Signal(bool)  # True: replace the library instead of adding

    def __init__(self, settings: Settings, context: BootContext) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.setMinimumWidth(520)
        self._settings: Settings = settings
        self._loading = False
        self._commit_timer = QTimer(self)
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(250)  # coalesce quick clicks into one save
        self._commit_timer.timeout.connect(self._submit)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        holder = QWidget()
        scroll.setWidget(holder)
        centering = QHBoxLayout(holder)
        centering.setContentsMargins(24, 18, 24, 32)
        content = QWidget()
        content.setMaximumWidth(_CONTENT_WIDTH)
        centering.addWidget(content, 1)
        centering.addStretch(0)
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)
        heading = QHBoxLayout()
        heading.setSpacing(12)
        heading.addWidget(PlainLabel("Settings", "title"))
        heading.addWidget(PlainLabel("設定", "jp"), alignment=Qt.AlignmentFlag.AlignVCenter)
        heading.addStretch(1)
        root.addLayout(heading)

        # -- where posts come from
        self._fx = SegmentedControl([(mode.value, label) for mode, label in _FX_OPTIONS])
        self._fx.changed.connect(self._on_fx_changed)
        self._fx_row = SettingRow("Use FxTwitter", "", self._fx)
        self._wayback = Switch()
        self._auto = Switch()
        sources = _group(
            "Sources",
            [
                self._fx_row,
                SettingRow(
                    "Search the Wayback Machine",
                    "When no other source has a post, look for a copy archive.org saved. "
                    "archive.org sees which posts are looked up.",
                    self._wayback,
                ),
                SettingRow(
                    "Download new links right away",
                    "Start archiving as soon as links are imported or pasted.",
                    self._auto,
                ),
            ],
        )
        root.addWidget(sources)

        # -- downloads and network
        self._parallel = Stepper(1, 6)
        self._max_media = ChevronComboBox()
        self._max_media.setMinimumWidth(120)
        for megabytes, label in _SIZE_PRESETS:
            self._max_media.addItem(label, megabytes)
        self._proxy = QLineEdit()
        self._proxy.setPlaceholderText("http://127.0.0.1:8080")
        self._proxy.setClearButtonEnabled(True)
        self._proxy.setMinimumWidth(240)
        self._proxy_row = SettingRow(
            "HTTP proxy",
            "Optional. Takes effect after restarting Yamori. System proxy settings are "
            "ignored on purpose.",
            self._proxy,
        )
        network = _group(
            "Downloads",
            [
                SettingRow(
                    "Downloads at a time",
                    "More is faster on a good connection, but X may slow you down.",
                    self._parallel,
                ),
                SettingRow(
                    "Largest file to download",
                    "Bigger videos are skipped, so the post can be retried later.",
                    self._max_media,
                ),
                self._proxy_row,
            ],
        )
        root.addWidget(network)

        # -- interface
        self._animations = Switch()
        interface = _group(
            "Interface",
            [
                SettingRow(
                    "Animations",
                    "Transitions, hover effects and smooth scrolling. Turn off for a calmer, "
                    "instant interface.",
                    self._animations,
                )
            ],
        )
        root.addWidget(interface)

        # -- updates
        self._check_updates = Switch()
        self._update_status = PlainLabel(f"Yamori {__version__}", "muted")
        check_now = button("Check now", "refresh", None)
        check_now.clicked.connect(self.check_updates_requested)
        updates = _group(
            "Updates",
            [
                SettingRow(
                    "Check for updates",
                    "Once a day, ask GitHub whether a newer Yamori is out. GitHub sees your IP "
                    "address and nothing else.",
                    self._check_updates,
                ),
                SettingRow("Version", "", _pair(self._update_status, check_now)),
            ],
        )
        root.addWidget(updates)

        # -- moving the library
        export = button("Export…", "queue", None)
        export.clicked.connect(self.export_library_requested)
        import_ = button("Import…", "import", None)
        import_.clicked.connect(lambda: self.import_library_requested.emit(False))
        replace = button("Replace…", "refresh", "danger")
        replace.clicked.connect(lambda: self.import_library_requested.emit(True))
        library = _group(
            "Library",
            [
                SettingRow(
                    "Export library",
                    "Save every post with its media, favorites, folders and followed boards "
                    "into one .yamori file. Settings are not included.",
                    export,
                ),
                SettingRow(
                    "Import library",
                    "Add the posts of a .yamori file, or of another Yamori's data folder (pick "
                    "its library.sqlite3). Posts you already have stay as they are.",
                    import_,
                ),
                SettingRow(
                    "Replace library",
                    "Swap this library for another one. The current library is moved to a "
                    "folder next to it first, not deleted.",
                    replace,
                ),
            ],
        )
        root.addWidget(library)

        # -- environment (read-only)
        self._location = PlainLabel(str(context.paths.root), "mono")
        self._location_text = str(context.paths.root)
        self._location.setToolTip(self._location_text)
        self._location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        sandbox_text = (
            "On: bubblewrap, no access to your home folder"
            if context.sandboxed
            else "Off: install bubblewrap, then start the AppImage or ./run-sandboxed.sh"
        )
        self._storage = PlainLabel("…", "muted")
        reveal = button("Show folder", "folder", None)
        reveal.clicked.connect(self.reveal_data_requested)
        environment = _group(
            "This copy of Yamori",
            [
                SettingRow("Stored in", "", self._location),
                SettingRow("Sandbox", sandbox_text, QWidget()),
                SettingRow("Media on disk", "", _pair(self._storage, reveal)),
            ],
        )
        root.addWidget(environment)
        root.addStretch(1)

        self._wayback.toggled.connect(self._changed)
        self._auto.toggled.connect(self._changed)
        self._animations.toggled.connect(self._changed)
        self._check_updates.toggled.connect(self._changed)
        self._parallel.value_changed.connect(self._changed)
        self._max_media.currentIndexChanged.connect(self._changed)
        self._proxy.editingFinished.connect(self._changed)
        self.load(settings)

    # -- public API ------------------------------------------------------------------------

    def load(self, settings: Settings) -> None:
        self._loading = True
        try:
            self._settings = settings
            self._fx.select(settings.fxtwitter.value)
            self._fx_row.detail.setText(_FX_DETAIL[settings.fxtwitter])
            self._fx_row.detail.show()
            self._wayback.set_checked_quietly(settings.wayback)
            self._auto.set_checked_quietly(settings.auto_archive)
            self._animations.set_checked_quietly(settings.animations)
            self._check_updates.set_checked_quietly(settings.check_updates)
            self._parallel.set_value(settings.parallel_downloads)
            index = self._max_media.findData(settings.max_media_megabytes)
            if index < 0:  # a custom value from an older version: keep it selectable
                self._max_media.addItem(f"{settings.max_media_megabytes} MB",
                                        settings.max_media_megabytes)  # fmt: skip
                index = self._max_media.count() - 1
            self._max_media.setCurrentIndex(index)
            self._proxy.setText(settings.proxy_url or "")
            self._show_proxy_error(None)
        finally:
            self._loading = False

    def set_storage_usage(self, text: str) -> None:
        self._storage.setText(text)

    def set_update_status(self, text: str) -> None:
        self._update_status.setText(text)

    # -- behaviour ---------------------------------------------------------------------------

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        metrics = QFontMetrics(self._location.font())
        width = max(120, min(self.width() - 320, 520))
        self._location.setText(
            metrics.elidedText(self._location_text, Qt.TextElideMode.ElideMiddle, width)
        )

    def _on_fx_changed(self, key: str) -> None:
        self._fx_row.detail.setText(_FX_DETAIL[FxTwitterMode(key)])
        self._changed()

    def _changed(self, *_: object) -> None:
        if not self._loading:
            self._commit_timer.start()

    def _submit(self) -> None:
        try:
            updated = Settings(
                fxtwitter=FxTwitterMode(self._fx.current()),
                wayback=self._wayback.isChecked(),
                auto_archive=self._auto.isChecked(),
                animations=self._animations.isChecked(),
                check_updates=self._check_updates.isChecked(),
                skipped_version=self._settings.skipped_version,
                parallel_downloads=self._parallel.value(),
                max_media_megabytes=int(self._max_media.currentData()),
                proxy_url=self._proxy.text() or None,
            )
        except ValidationError as exc:
            self._show_proxy_error(str(exc.errors()[0]["msg"]).removeprefix("Value error, "))
            return
        self._show_proxy_error(None)
        if updated != self._settings:
            self._settings = updated
            self.settings_submitted.emit(updated)

    def _show_proxy_error(self, message: str | None) -> None:
        default = (
            "Optional. Takes effect after restarting Yamori. System proxy settings are "
            "ignored on purpose."
        )
        self._proxy_row.detail.setText(f"Not saved: {message}." if message else default)
        self._proxy_row.detail.setProperty("role", "error" if message else "faint")
        self._proxy_row.detail.style().unpolish(self._proxy_row.detail)
        self._proxy_row.detail.style().polish(self._proxy_row.detail)


def _pair(first: QWidget, second: QWidget) -> QWidget:
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    row.addWidget(first)
    row.addWidget(second)
    return holder
