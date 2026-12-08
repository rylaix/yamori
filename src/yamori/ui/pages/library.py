# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Library: collections sidebar, multi-select post list, and a detail or batch pane."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from functools import partial
from typing import Final

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QItemSelectionModel,
    QObject,
    QPoint,
    QPointF,
    QRect,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QContextMenuEvent,
    QGuiApplication,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from yamori.domain.links import extract_post_links
from yamori.domain.models import ArchivedPost, MediaKind
from yamori.storage.media_store import MediaStore
from yamori.storage.repository import MAX_FOLDER_NAME, Folder, LibraryEntry
from yamori.ui import icons, motion
from yamori.ui.images import ImageCache
from yamori.ui.models import (
    ALL_POSTS,
    ENTRY_ROLE,
    FAVORITES,
    Collection,
    CollectionKind,
    MediaFilter,
    PostFilterProxy,
    PostListModel,
    SortOrder,
)
from yamori.ui.pages.collections import CollectionsPanel
from yamori.ui.post_view import PostDetail, ViewerItem, all_viewer_items
from yamori.ui.theme import TOKENS
from yamori.ui.tiles import GAP, PostTileDelegate, tile_size
from yamori.ui.widgets import EmptyState, PlainLabel, SegmentedControl, button, expanding

_MODES: Final = ("narrow", "medium", "wide")
_FOLDERS_WIDTH: Final = 210


class _FolderSlot(QWidget):
    """Holds the folders panel so it can slide in from the left, clipped by this slot."""

    def __init__(self, panel: QWidget) -> None:
        super().__init__()
        self._panel = panel
        panel.setParent(self)
        self.open_width = _FOLDERS_WIDTH
        self._shift = 0
        self.setMinimumWidth(panel.minimumWidth())

    def set_shift(self, shift: int) -> None:
        """Move the panel `shift` pixels to the left (only moves it, no relayout)."""
        if shift != self._shift:
            self._shift = shift
            self._panel.move(-shift, 0)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.isVisible() and self.width() >= self._panel.minimumWidth():
            self.open_width = self.width()
        self._panel.setGeometry(-self._shift, 0, self.width(), self.height())


def _copy_label(media: Sequence[ViewerItem]) -> str:
    if len(media) > 1:
        return f"Copy {len(media)} files"
    kind = media[0].kind
    if kind is MediaKind.PHOTO:
        return "Copy image"
    return "Copy video" if kind is MediaKind.VIDEO else "Copy GIF"


def _menu_text(name: str) -> str:
    return name.replace("&", "&&")  # '&' would otherwise become a keyboard mnemonic


class LibraryPage(QWidget):
    # navigation / single-post
    link_requested = Signal(str)
    media_requested = Signal(object)
    copy_requested = Signal(str)
    copy_media_requested = Signal(object)  # list[ViewerItem]
    reveal_requested = Signal(str)
    profile_download_requested = Signal(object)  # Author
    import_requested = Signal()
    paste_requested = Signal()
    # work on one or many posts (lists of post ids)
    delete_requested = Signal(list)
    refetch_requested = Signal(list)
    favorite_requested = Signal(list, bool)
    add_to_folder_requested = Signal(list, int)
    remove_from_folder_requested = Signal(list, int)
    # folders
    create_folder_requested = Signal(str, list)  # name, posts to put in it
    rename_folder_requested = Signal(int, str)
    delete_folder_requested = Signal(int)

    def __init__(self, store: MediaStore, images: ImageCache) -> None:
        super().__init__()
        self.setObjectName("Page")
        self._store = store
        self._images = images
        self._folders: list[Folder] = []
        self._shown: ArchivedPost | None = None
        self._layout_mode = ""
        self._labels_need = 0  # width the detail bar needs with its button labels shown
        self._collections_override: bool | None = None
        self._detail_open = False
        self._columns = 0
        self._pressed: str | None = None
        self._prefetched_row = -1
        self._fitting = False
        self._grid_timer = QTimer(self)
        self._grid_timer.setSingleShot(True)
        self._grid_timer.setInterval(0)
        self._grid_timer.timeout.connect(self._fit_grid)
        self._model = PostListModel()
        self._proxy = PostFilterProxy()
        self._proxy.setSourceModel(self._model)
        self._proxy.sort(0, Qt.SortOrder.DescendingOrder)

        # The window's minimum comes from its widest page, hidden ones included; a fixed
        # minimum keeps it from changing with the layout below.
        self.setMinimumWidth(self.MINIMUM_WIDTH)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._toolbar())

        self._stack = motion.AnimatedStack(Qt.Orientation.Vertical, 18)
        import_button = button("Import Telegram export", "import", variant="primary")
        import_button.clicked.connect(self.import_requested)
        self._stack.addWidget(
            EmptyState(
                "library",
                "Nothing hoarded yet!",
                "Paste X or Pinterest links with Ctrl+V or a right click, or give me the .json "
                "file Telegram makes for you. "
                "No login, no password. I'll keep every post safe, offline.",
                import_button,
                mood="excited",
            )
        )
        self._browser_root = self._browser()
        self._stack.addWidget(self._browser_root)
        root.addWidget(self._stack, 1)

    # -- construction ------------------------------------------------------------------------

    def _toolbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("ActionBar")
        rows = QVBoxLayout(bar)
        rows.setContentsMargins(20, 16, 24, 14)
        rows.setSpacing(0)
        self._toolbar_rows = rows
        row = QHBoxLayout()
        row.setSpacing(12)
        rows.addLayout(row)
        self._toolbar_second_row = QHBoxLayout()
        self._toolbar_second_row.setSpacing(12)
        rows.addLayout(self._toolbar_second_row)
        self._toolbar_first_row = row

        self._collections_toggle = button("", "folder", "ghost", "Show or hide folders")
        self._collections_toggle.clicked.connect(self._toggle_collections)
        row.addWidget(self._collections_toggle)
        self._title = PlainLabel("Library", "title")
        self._title_jp = PlainLabel("夜守", "jp")
        row.addWidget(self._title)
        row.addWidget(self._title_jp, alignment=Qt.AlignmentFlag.AlignVCenter)
        self._count = PlainLabel("", "mono")
        row.addWidget(self._count, alignment=Qt.AlignmentFlag.AlignBottom)
        row.addWidget(expanding())

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search text, names, @handles…")
        self._search.setClearButtonEnabled(True)
        self._search.installEventFilter(self)  # Ctrl+V with links in the clipboard adds them
        self._search.setMinimumWidth(180)
        self._search.setMaximumWidth(360)
        self._search.addAction(
            QAction(icons.icon("search"), "", self._search),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self._search.textChanged.connect(
            lambda text: self._refilter(partial(self._proxy.set_query, text))
        )
        row.addWidget(self._search, 1)

        self._filters = QWidget()
        filters = QHBoxLayout(self._filters)
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setSpacing(12)
        media = SegmentedControl(
            [(MediaFilter.ALL, "All"), (MediaFilter.PHOTOS, "Photos"),
             (MediaFilter.VIDEOS, "Videos"), (MediaFilter.TEXT, "Text")]
        )  # fmt: skip
        media.changed.connect(self._on_media_filter)
        filters.addWidget(media)

        order = SegmentedControl(
            [(SortOrder.ARCHIVED, "Recently saved"), (SortOrder.POSTED, "Recently posted")]
        )
        order.changed.connect(self._on_sort)
        filters.addWidget(order)
        row.addWidget(self._filters)
        self._filters_wrapped = False
        return bar

    def _browser(self) -> QWidget:
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)
        self._splitter = splitter

        self._collections = CollectionsPanel()
        self._collections.selected.connect(self._on_collection)
        self._collections.create_requested.connect(lambda: self._prompt_new_folder([]))
        self._collections.rename_requested.connect(self._prompt_rename_folder)
        self._collections.delete_requested.connect(self.delete_folder_requested)
        self._collections.posts_dropped.connect(self._on_posts_dropped)
        self._folder_slot = _FolderSlot(self._collections)
        splitter.addWidget(self._folder_slot)
        self._folders_shown = True
        self._folder_motion = QVariantAnimation(self)
        self._folder_motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._folder_motion.valueChanged.connect(self._slide_folders)
        self._folder_motion.finished.connect(self._folders_settled)
        self._folder_ghost: QLabel | None = None  # picture of the panel while it slides away

        self._list = QListView()
        self._list.setObjectName("PostList")
        self._list.setModel(self._proxy)
        self._row_motion = motion.RowMotion(self._list)
        self._tile_delegate = PostTileDelegate(
            self._store, self._images, self._row_motion, self._list
        )
        self._list.setItemDelegate(self._tile_delegate)
        self._list.setViewMode(QListView.ViewMode.IconMode)
        self._list.setFlow(QListView.Flow.LeftToRight)
        self._list.setWrapping(True)
        self._list.setResizeMode(QListView.ResizeMode.Adjust)
        self._list.setMovement(QListView.Movement.Static)
        self._list.setSpacing(0)
        self._list.setGridSize(tile_size(220))
        self._list.setUniformItemSizes(True)
        self._list.viewport().installEventFilter(self)
        self._images.loader.ready.connect(self._list.viewport().update)
        self._list.verticalScrollBar().valueChanged.connect(self._prefetch)
        self._list.clicked.connect(lambda _: self._open_detail())
        self._list.activated.connect(lambda _: self._open_detail())
        self._list.setMouseTracking(True)
        self._list.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        # A scrollbar that comes and goes changes the grid's width, which reflows the tiles,
        # which can make it go again: keep it, so the width the grid fills never flips.
        self._list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._list.setDragEnabled(True)
        self._list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self._list.setDefaultDropAction(Qt.DropAction.CopyAction)
        self._list.setMinimumWidth(260)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._context_menu)
        self._list.selectionModel().selectionChanged.connect(self._sync_detail)
        for keys, handler in (
            ("F", self._toggle_favorite_selection),
            ("Esc", self._on_escape),
        ):
            shortcut = QShortcut(QKeySequence(keys), self._list, handler)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        splitter.addWidget(self._list)

        detail = QFrame()
        detail.setObjectName("DetailSheet")
        detail.setMinimumWidth(360)
        detail.installEventFilter(self)
        self._detail = detail
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(0)
        self._action_bar = self._single_actions()
        detail_layout.addWidget(self._action_bar)
        self._detail_stack = motion.AnimatedStack(Qt.Orientation.Vertical, 14)
        self._placeholder = EmptyState("image", "Pick a post. I'll hold the rest.", "", mood="smug")
        self._detail_stack.addWidget(self._placeholder)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._detail_stack.addWidget(self._scroll)
        self._batch = self._batch_panel()
        self._detail_stack.addWidget(self._batch)
        detail_layout.addWidget(self._detail_stack, 1)
        back = QShortcut(QKeySequence("Esc"), detail, self._on_escape)
        back.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        splitter.addWidget(detail)

        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([210, 700, 520])
        return splitter

    def _single_actions(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("ActionBar")
        # Its labels come and go with the room it has, so it must not ask for room itself.
        bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 10, 16, 10)
        row.setSpacing(6)
        self._back = button("", "chevron_left", "ghost", "Back to the grid (Esc)")
        self._back.clicked.connect(self._close_detail)
        self._back.hide()
        row.addWidget(self._back)
        self._favorite_button = button("Favorite", "star", "ghost", "Toggle favorite (F)")
        self._favorite_button.clicked.connect(self._toggle_favorite_selection)
        row.addWidget(self._favorite_button)
        folders = self._folder_button("Folders", "ghost")
        row.addWidget(folders)
        self._labelled: list[tuple[QPushButton, str]] = [
            (self._favorite_button, "Favorite"),
            (folders, "Folders"),
        ]

        single: tuple[tuple[str, str, Callable[[ArchivedPost], None], str], ...] = (
            ("Open original", "external", lambda a: self.link_requested.emit(a.post.url),
             "Open the original post or pin (asks first)"),
            ("Files", "folder", lambda a: self.reveal_requested.emit(a.id),
             "Show downloaded files"),
            ("Copy link", "copy", lambda a: self.copy_requested.emit(a.post.url),
             "Copy the link to the original post or pin"),
        )  # fmt: skip
        for label, icon_name, handler, tip in single:
            widget = button(label, icon_name, "ghost", tip)
            widget.clicked.connect(partial(self._with_shown, handler))
            row.addWidget(widget)
            self._labelled.append((widget, label))
        row.addWidget(expanding())
        refetch = button("", "refresh", "ghost", "Download again")
        refetch.clicked.connect(lambda: self.refetch_requested.emit(self.selected_ids()))
        row.addWidget(refetch)
        delete = button("Delete", "trash", "danger", "Delete (Del)")
        delete.clicked.connect(lambda: self.delete_requested.emit(self.selected_ids()))
        row.addWidget(delete)
        self._labelled.append((delete, "Delete"))
        return bar

    def _folder_button(self, label: str, variant: str | None = None) -> QPushButton:
        widget = button(label, "folder_plus", variant, "Add to or remove from folders")
        menu = QMenu(widget)
        menu.aboutToShow.connect(lambda: self._fill_folder_menu(menu, self.selected_ids()))
        widget.setMenu(menu)
        return widget

    def _batch_panel(self) -> QWidget:
        panel = QWidget()
        outer = QVBoxLayout(panel)
        outer.addStretch(1)
        card = QFrame()
        card.setObjectName("Card")
        card.setMaximumWidth(520)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(28, 26, 28, 24)
        layout.setSpacing(10)
        self._batch_title = PlainLabel("", "title")
        layout.addWidget(self._batch_title)
        self._batch_summary = PlainLabel("", "muted")
        layout.addWidget(self._batch_summary)
        layout.addSpacing(10)

        first = QHBoxLayout()
        favorite = button("Favorite", "star_filled", "primary")
        favorite.clicked.connect(lambda: self.favorite_requested.emit(self.selected_ids(), True))
        unfavorite = button("Unfavorite", "star")
        unfavorite.clicked.connect(lambda: self.favorite_requested.emit(self.selected_ids(), False))
        first.addWidget(favorite)
        first.addWidget(unfavorite)
        first.addWidget(self._folder_button("Folders"))
        first.addStretch(1)
        layout.addLayout(first)

        second = QHBoxLayout()
        self._batch_remove = button("Remove from folder", "folder_minus", "ghost")
        self._batch_remove.clicked.connect(self._remove_selection_from_current_folder)
        refetch = button("Download again", "refresh", "ghost")
        refetch.clicked.connect(lambda: self.refetch_requested.emit(self.selected_ids()))
        second.addWidget(self._batch_remove)
        second.addWidget(refetch)
        second.addStretch(1)
        layout.addLayout(second)

        layout.addSpacing(8)
        third = QHBoxLayout()
        clear = button("Clear selection", None, "ghost", "Esc")
        clear.clicked.connect(self._list.clearSelection)
        self._batch_delete = button("Delete", "trash", "danger")
        self._batch_delete.clicked.connect(lambda: self.delete_requested.emit(self.selected_ids()))
        third.addWidget(clear)
        third.addStretch(1)
        third.addWidget(self._batch_delete)
        layout.addLayout(third)

        hint = PlainLabel(
            "Tip: Ctrl/Shift-click to select, Ctrl+A for all, drag posts onto a folder.", "faint"
        )
        layout.addSpacing(6)
        layout.addWidget(hint)
        outer.addWidget(card, alignment=Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(2)
        return panel

    # -- responsive layout -----------------------------------------------------------------------

    WIDE: Final = 1240  # folders, grid and post side by side
    NARROW: Final = 880  # below this the post opens over the grid
    WRAP: Final = 1120  # below this the filters get a row of their own
    # A layout switch changes what the page needs, which can move the window back over the
    # line it just crossed (tiling compositors answer every such change with a new size).
    # Switching back needs this much more room, so a resize can't bounce between layouts.
    HYSTERESIS: Final = 32
    MINIMUM_WIDTH: Final = 520
    _MIN_TILE: Final = 188
    _MAX_TILE: Final = 300

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._apply_breakpoints()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            watched is self._search
            and isinstance(event, QKeyEvent)
            and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
            and event.matches(QKeySequence.StandardKey.Paste)
            and extract_post_links(QGuiApplication.clipboard().text())
        ):
            if event.type() == QEvent.Type.KeyPress:
                self.paste_requested.emit()
            event.accept()
            return True
        if not hasattr(self, "_detail"):  # still being built
            return super().eventFilter(watched, event)
        if watched is self._list.viewport():
            self._track_pointer(event)
        if event.type() == QEvent.Type.Resize:
            if watched is self._list.viewport():
                self._grid_timer.start()  # reflow after the resize, never inside it
            elif watched is self._detail:
                self._fit_action_labels()
        return super().eventFilter(watched, event)

    def _track_pointer(self, event: QEvent) -> None:
        """Feed the tiles' pointer spotlight and press response."""
        kind = event.type()
        if kind == QEvent.Type.MouseMove and isinstance(event, QMouseEvent):
            self._list.setProperty("pointer", event.position())
            self._list.viewport().update()
        elif kind == QEvent.Type.Leave:
            self._list.setProperty("pointer", None)
            self._release_press()
        elif kind == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
            index = self._list.indexAt(event.position().toPoint())
            entry = index.data(ENTRY_ROLE) if index.isValid() else None
            if entry is not None:
                self._pressed = entry.id
                self._row_motion.set_target("press", entry.id, 1.0, motion.SNAPPY)
        elif kind == QEvent.Type.MouseButtonRelease:
            self._release_press()

    def _prefetch(self, value: int) -> None:
        """Queue thumbnails for the next screen in the direction of scrolling."""
        grid = self._list.gridSize()
        columns = max(1, self._columns)
        if not grid.isValid() or grid.height() <= 0:
            return
        first_row = value // grid.height()
        if first_row == self._prefetched_row:
            return
        direction = 1 if first_row >= self._prefetched_row else -1
        self._prefetched_row = first_row
        screen_rows = self._list.viewport().height() // grid.height() + 1
        # Look further ahead the faster the content moves: about half a second of travel.
        bar = self._list.verticalScrollBar()
        kinetics = bar.findChild(motion._Kinetics) if bar is not None else None
        speed = abs(kinetics.velocity) if kinetics is not None else 0.0
        ahead = screen_rows + int(speed * 0.5 / grid.height()) + 1
        if direction > 0:
            rows = range(first_row + screen_rows, first_row + screen_rows + ahead)
        else:
            rows = range(max(0, first_row - ahead), first_row)
        delegate = self._list.itemDelegate()
        if not isinstance(delegate, PostTileDelegate):
            return
        ratio = self._list.devicePixelRatioF()
        for row in rows:
            for column in range(columns):
                entry = self._proxy.index(row * columns + column, 0).data(ENTRY_ROLE)
                if entry is not None:
                    delegate.prefetch(entry.archived, grid, ratio)

    def _release_press(self) -> None:
        if self._pressed is not None:
            self._row_motion.set_target("press", self._pressed, 0.0, motion.BOUNCY)
            self._pressed = None

    def _cascade(self) -> None:
        """Tiles re-enter one after another after a filter, folder or sort change."""
        if not motion.enabled() or not self._list.isVisible():
            return
        columns = max(1, self._columns)
        visible_rows = max(
            1, self._list.viewport().height() // max(1, self._list.gridSize().height()) + 1
        )
        for row in range(min(self._proxy.rowCount(), columns * visible_rows)):
            entry = self._proxy.index(row, 0).data(ENTRY_ROLE)
            if entry is not None:
                delay = 0.028 * (row // columns) + 0.018 * (row % columns)
                self._row_motion.spring("appear", entry.id, 0.0, 1.0, motion.GLIDE, delay)

    def _mode(self) -> str:
        width = self.width()
        mode = self._mode_at(width)
        if self._layout_mode and _MODES.index(mode) > _MODES.index(self._layout_mode):
            # Growing: only switch once clearly past the line.
            mode = max(self._layout_mode, self._mode_at(width - self.HYSTERESIS), key=_MODES.index)
        return mode

    def _mode_at(self, width: int) -> str:
        return "wide" if width >= self.WIDE else ("medium" if width >= self.NARROW else "narrow")

    def _apply_breakpoints(self) -> None:
        mode = self._mode()
        changed = mode != self._layout_mode
        self._layout_mode = mode
        if changed:
            self._collections_override = None  # each size starts from its natural layout
        show_folders = (
            self._collections_override if self._collections_override is not None else mode == "wide"
        )
        if show_folders != self._folders_shown or (
            self._folder_motion.state() != QVariantAnimation.State.Running
            and self._folder_slot.isVisible() != show_folders
        ):
            self._folder_motion.stop()
            self._folders_shown = show_folders
            self._folders_settled()
        narrow = mode == "narrow"
        self._back.setVisible(narrow)
        self._detail.setVisible(not narrow or self._detail_open)
        self._list.setVisible(not narrow or not self._detail_open)
        # The filters drop to their own row once the toolbar runs out of room.
        wrap = self.width() < self.WRAP + (self.HYSTERESIS if self._filters_wrapped else 0)
        if wrap != self._filters_wrapped:
            self._filters_wrapped = wrap
            self._toolbar_rows.setSpacing(12 if wrap else 0)
            source, target = (
                (self._toolbar_first_row, self._toolbar_second_row)
                if wrap
                else (self._toolbar_second_row, self._toolbar_first_row)
            )
            source.removeWidget(self._filters)
            if wrap:
                target.addWidget(self._filters)
                target.addStretch(1)
            else:
                while (item := source.takeAt(0)) is not None:  # drop the leftover stretch
                    del item
                target.addWidget(self._filters)
        self._grid_timer.start()

    def _fit_grid(self, *, animate: bool = True) -> None:
        """Reflow the grid: as many columns as fit, tiles stretched to fill the row exactly."""
        if self._fitting:
            return
        self._fitting = True
        try:
            self._reflow(animate=animate)
        finally:
            self._fitting = False

    def _reflow(self, *, animate: bool = True) -> None:
        available = self._list.viewport().width() - 10
        if available <= 0:
            return
        columns = max(1, available // (self._MIN_TILE + GAP))
        columns = max(columns, -(-available // (self._MAX_TILE + GAP)))
        tile_width = max(80, available // columns - GAP)
        grid = tile_size(tile_width)
        if grid != self._list.gridSize():
            previous, self._columns = self._columns, columns
            if animate and columns != previous and previous:
                motion.transition(self._list, lambda: self._list.setGridSize(grid))
            else:
                self._list.setGridSize(grid)

    def _fit_action_labels(self) -> None:
        """Show button labels only when the whole bar fits; otherwise icons (with tooltips).

        The labelled width is measured once, while the labels are showing, instead of putting
        them back on every resize: that briefly raised the bar's size hint and made the
        splitter move again, which resized the panel and called this once more.
        """
        labelled = bool(self._labelled[0][0].text())
        if labelled:
            self._labels_need = self._action_bar.sizeHint().width()
        show = self._labels_need <= self._detail.width() if self._labels_need else True
        if show != labelled:
            for widget, label in self._labelled:
                widget.setText(label if show else "")
            if show:
                self._labels_need = self._action_bar.sizeHint().width()
                if self._labels_need > self._detail.width():
                    for widget, _ in self._labelled:
                        widget.setText("")

    def _toggle_collections(self) -> None:
        showing = not self._folders_shown
        self._collections_override = showing
        self._folders_shown = showing
        self._folder_motion.stop()
        self._drop_ghost()
        if not motion.enabled() or not self._browser_root.isVisible():
            self._folders_settled()
            return
        # The grid takes its new layout at once; the tiles are drawn where they were and
        # glide home while the panel slides, so nothing is resized frame by frame.
        before = self._tile_places()
        slot, sizes = self._folder_slot, self._splitter.sizes()
        if showing:
            width = slot.open_width
            slot.set_shift(width)
            slot.setVisible(True)
            self._splitter.refresh()  # take the change in now, not on the next layout pass
            self._splitter.setSizes([width, max(sizes[1] - width, 0), sizes[2]])
        else:
            ghost = QLabel(self)  # not in the splitter: it would take the label as a pane
            ghost.setPixmap(slot.grab())
            ghost.setGeometry(QRect(slot.mapTo(self, QPoint(0, 0)), slot.size()))
            ghost.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            ghost.show()
            ghost.raise_()
            self._folder_ghost = ghost
            slot.setVisible(False)
            self._splitter.refresh()
            self._splitter.setSizes([0, sizes[0] + sizes[1], sizes[2]])
        self._fit_grid(animate=False)
        self._list.doItemsLayout()
        duration = motion.ms(motion.SLOW - 100)
        self._glide_tiles(before, self._tile_places(), duration)
        self._folder_motion.setDuration(duration)
        self._folder_motion.setStartValue(0.0)
        self._folder_motion.setEndValue(1.0)
        self._folder_motion.start()

    def _slide_folders(self, value: object) -> None:
        progress = float(value)  # type: ignore[arg-type]
        if self._folder_ghost is not None:
            ghost = self._folder_ghost
            left = self._splitter.mapTo(self, QPoint(0, 0)).x()
            ghost.move(left - round(ghost.width() * progress), ghost.y())
        else:
            slot = self._folder_slot
            slot.set_shift(round(slot.width() * (1.0 - progress)))

    def _folders_settled(self) -> None:
        self._drop_ghost()
        slot = self._folder_slot
        slot.set_shift(0)
        if slot.isVisible() != self._folders_shown:
            slot.setVisible(self._folders_shown)
        self._grid_timer.start()

    def _drop_ghost(self) -> None:
        if self._folder_ghost is not None:
            self._folder_ghost.deleteLater()
            self._folder_ghost = None

    def _tile_places(self) -> dict[str, QRect]:
        """Where each visible tile is, in the browser's coordinates."""
        view = self._list
        area = view.viewport().rect()
        origin = view.viewport().mapTo(self._browser_root, QPoint(0, 0))
        places: dict[str, QRect] = {}
        model = view.model()
        for row in range(model.rowCount()):
            index = model.index(row, 0)
            rect = view.visualRect(index)
            if rect.top() > area.bottom():
                break  # the grid runs top to bottom: the rest is further down
            if rect.isValid() and rect.intersects(area):
                entry = index.data(ENTRY_ROLE)
                if entry is not None:
                    places[entry.archived.post.key] = rect.translated(origin)
        return places

    def _glide_tiles(self, before: dict[str, QRect], after: dict[str, QRect], ms: int) -> None:
        moves: dict[str, tuple[float, float, float]] = {}
        fresh: list[str] = []
        for key, new in after.items():
            old = before.get(key)
            if old is None:
                fresh.append(key)
            elif old != new:
                delta = QPointF(old.center() - new.center())
                moves[key] = (delta.x(), delta.y(), old.width() / max(new.width(), 1))
        self._tile_delegate.glide(moves, fresh, ms)

    def _open_detail(self) -> None:
        if self._layout_mode != "narrow" or self._detail_open:
            return
        self._detail_open = True
        motion.transition(self._browser_root, self._apply_breakpoints, QPoint(48, 0))

    def _close_detail(self) -> None:
        if not self._detail_open:
            return
        self._detail_open = False
        motion.transition(self._browser_root, self._apply_breakpoints, QPoint(-48, 0))

    def _on_escape(self) -> None:
        if self._layout_mode == "narrow" and self._detail_open:
            self._close_detail()
        else:
            self._list.clearSelection()

    # -- public API ----------------------------------------------------------------------------

    def set_entries(self, entries: Sequence[LibraryEntry]) -> None:
        self._model.reset(entries)
        self._refresh_chrome()
        if entries and not self._list.selectionModel().hasSelection():
            self._select_row(0)

    def apply_entries(self, entries: Iterable[LibraryEntry]) -> None:
        """Insert or update entries (after archiving, favoriting, filing...)."""
        entries = list(entries)
        had_selection = self._list.selectionModel().hasSelection()
        for entry in entries:
            before = self._model.entry(entry.id)
            if before is None:  # newly archived: slide in and glow for a moment
                self._row_motion.spring("appear", entry.id, 0.0, 1.0, motion.GLIDE)
                self._row_motion.kick("glow", entry.id, 1.0, 0.0, 1800, QEasingCurve.Type.InQuad)
            elif entry.favorite and not before.favorite:
                self._row_motion.spring("pop", entry.id, 0.2, 1.0, motion.BOUNCY)
        self._model.upsert(entries)
        self._refresh_chrome()
        if not had_selection:
            self._select_row(0)
        self._sync_detail()

    def remove(self, post_ids: Iterable[str]) -> None:
        self._model.remove(post_ids)
        self._refresh_chrome()
        self._sync_detail()

    def set_folders(self, folders: Sequence[Folder]) -> None:
        self._folders = list(folders)
        current = self._collections.current()
        if current.kind is CollectionKind.FOLDER and current.folder_id not in {
            f.id for f in folders
        }:
            self._collections.select(ALL_POSTS)
        self._refresh_chrome()

    def show_collection(self, collection: Collection) -> None:
        self._collections.select(collection)

    def selected_ids(self) -> list[str]:
        return [entry.id for entry in self._selected_entries()]

    def focus_search(self) -> None:
        self._search.setFocus()
        self._search.selectAll()

    # -- selection & detail ------------------------------------------------------------------

    def _selected_entries(self) -> list[LibraryEntry]:
        rows = sorted(self._list.selectionModel().selectedRows(), key=lambda i: i.row())
        return [index.data(ENTRY_ROLE) for index in rows]

    def _select_row(self, row: int) -> None:
        index = self._proxy.index(row, 0)
        if index.isValid():
            self._list.selectionModel().setCurrentIndex(
                index, QItemSelectionModel.SelectionFlag.ClearAndSelect
            )

    def _sync_detail(self, *_: object) -> None:
        selection = self._selected_entries()
        self._action_bar.setVisible(len(selection) == 1)
        if not selection:
            self._shown = None
            self._detail_stack.setCurrentWidget(self._placeholder)
            return
        if len(selection) > 1:
            self._show_batch(selection)
            return
        (entry,) = selection
        self._favorite_button.setText("Unfavorite" if entry.favorite else "Favorite")
        self._favorite_button.setIcon(
            icons.icon("star_filled" if entry.favorite else "star",
                       TOKENS.favorite if entry.favorite else TOKENS.text)
        )  # fmt: skip
        if self._shown is not entry.archived:
            self._show_post(entry.archived)

    def _show_post(self, archived: ArchivedPost) -> None:
        self._shown = archived
        motion.transition(self._detail_stack, lambda: self._swap_detail(archived), QPoint(0, 14))

    def _swap_detail(self, archived: ArchivedPost) -> None:
        detail = PostDetail(archived, self._store, self._images)
        detail.link_requested.connect(self.link_requested)
        detail.media_requested.connect(self.media_requested)
        detail.copy_requested.connect(self.copy_media_requested)
        detail.profile_download_requested.connect(self.profile_download_requested)
        detail.reveal_requested.connect(lambda: self.reveal_requested.emit(archived.id))
        detail.setMaximumWidth(820)
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)
        layout.addWidget(detail, 100)
        layout.addStretch(1)
        old = self._scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self._scroll.setWidget(holder)
        self._scroll.verticalScrollBar().setValue(0)
        self._detail_stack.setCurrentWidget(self._scroll)

    def _show_batch(self, selection: Sequence[LibraryEntry]) -> None:
        self._shown = None
        count = len(selection)
        posts = [e.archived.post for e in selection]
        favorites = sum(e.favorite for e in selection)
        media = sum(len(p.media) for p in posts)
        authors = len({p.author.handle.casefold() for p in posts})
        self._batch_title.setText(f"{count} posts selected")
        self._batch_summary.setText(
            f"{media} media files · {authors} author{'s' * (authors != 1)} · {favorites} favorited"
        )
        self._batch_delete.setText(f"Delete {count} posts")
        current = self._collections.current()
        self._batch_remove.setVisible(current.kind is CollectionKind.FOLDER)
        self._detail_stack.setCurrentWidget(self._batch)

    def _with_shown(self, handler: Callable[[ArchivedPost], None], *_: object) -> None:
        if self._shown is not None:
            handler(self._shown)

    # -- folders & favorites -----------------------------------------------------------------

    def _fill_folder_menu(self, menu: QMenu, post_ids: list[str]) -> None:
        menu.clear()
        entries = [e for pid in post_ids if (e := self._model.entry(pid)) is not None]
        for folder in self._folders:
            inside = bool(entries) and all(folder.id in e.folders for e in entries)
            action = menu.addAction(icons.icon("folder", TOKENS.accent), _menu_text(folder.name))
            action.setCheckable(True)
            action.setChecked(inside)
            signal = self.remove_from_folder_requested if inside else self.add_to_folder_requested
            action.triggered.connect(partial(signal.emit, post_ids, folder.id))
        if self._folders:
            menu.addSeparator()
        menu.addAction(
            icons.icon("folder_plus", TOKENS.text),
            "New folder…",
            partial(self._prompt_new_folder, post_ids),
        )

    def _toggle_favorite_selection(self) -> None:
        selection = self._selected_entries()
        if selection:
            make_favorite = not all(e.favorite for e in selection)
            self.favorite_requested.emit([e.id for e in selection], make_favorite)

    def _remove_selection_from_current_folder(self) -> None:
        current = self._collections.current()
        if current.kind is CollectionKind.FOLDER and current.folder_id is not None:
            self.remove_from_folder_requested.emit(self.selected_ids(), current.folder_id)

    def _prompt_new_folder(self, post_ids: list[str]) -> None:
        name, ok = QInputDialog.getText(self, "New folder", "Folder name:")
        if ok and name.strip():
            self.create_folder_requested.emit(name[:MAX_FOLDER_NAME], post_ids)

    def _prompt_rename_folder(self, folder_id: int) -> None:
        folder = next((f for f in self._folders if f.id == folder_id), None)
        if folder is None:
            return
        name, ok = QInputDialog.getText(self, "Rename folder", "Folder name:", text=folder.name)
        if ok and name.strip() and name != folder.name:
            self.rename_folder_requested.emit(folder_id, name[:MAX_FOLDER_NAME])

    def _on_posts_dropped(self, collection: Collection, post_ids: list[str]) -> None:
        if collection == FAVORITES:
            self.favorite_requested.emit(post_ids, True)
        elif collection.kind is CollectionKind.FOLDER and collection.folder_id is not None:
            self.add_to_folder_requested.emit(post_ids, collection.folder_id)

    def _media_of(self, entries: Iterable[LibraryEntry]) -> list[ViewerItem]:
        return [item for e in entries for item in all_viewer_items(e.archived, self._store)]

    def copy_selected_media(self) -> bool:
        """Copy the files of the selected posts; False when nothing is selected."""
        selection = self._selected_entries()
        if not selection:
            return False
        self.copy_media_requested.emit(self._media_of(selection))
        return True

    def _add_paste_action(self, menu: QMenu) -> None:
        menu.addAction(icons.icon("paste", TOKENS.text), "Paste links", self.paste_requested.emit)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        # Right-clicking anywhere the grid doesn't cover, such as the empty library.
        menu = QMenu(self)
        self._add_paste_action(menu)
        menu.exec(event.globalPos())

    def _context_menu(self, position: QPoint) -> None:
        clicked = self._list.indexAt(position)
        if clicked.isValid() and not self._list.selectionModel().isSelected(clicked):
            self._list.selectionModel().setCurrentIndex(
                clicked, QItemSelectionModel.SelectionFlag.ClearAndSelect
            )
        selection = self._selected_entries() if clicked.isValid() else []
        menu = QMenu(self)
        self._add_paste_action(menu)
        if not selection:
            menu.exec(self._list.viewport().mapToGlobal(position))
            return
        menu.addSeparator()
        ids = [e.id for e in selection]
        if len(selection) == 1:
            archived = selection[0].archived
            menu.addAction(icons.icon("external", TOKENS.text),
                           f"Open on {archived.post.source.label}",
                           lambda: self.link_requested.emit(archived.post.url))  # fmt: skip
            menu.addAction(icons.icon("copy", TOKENS.text), "Copy link",
                           lambda: self.copy_requested.emit(archived.post.url))  # fmt: skip
        media = self._media_of(selection)
        if media:
            copy = menu.addAction(icons.icon("image", TOKENS.text), _copy_label(media),
                                  lambda: self.copy_media_requested.emit(media))  # fmt: skip
            copy.setShortcut(QKeySequence.StandardKey.Copy)
        if len(selection) == 1:
            menu.addAction(icons.icon("folder", TOKENS.text), "Show in folder",
                           lambda: self.reveal_requested.emit(ids[0]))  # fmt: skip
        menu.addSeparator()
        make_favorite = not all(e.favorite for e in selection)
        menu.addAction(
            icons.icon("star_filled" if make_favorite else "star", TOKENS.favorite),
            "Add to favorites" if make_favorite else "Remove from favorites",
            lambda: self.favorite_requested.emit(ids, make_favorite),
        )
        folders = menu.addMenu(icons.icon("folder_plus", TOKENS.text), "Folders")
        self._fill_folder_menu(folders, ids)
        current = self._collections.current()
        if current.kind is CollectionKind.FOLDER and current.folder_id is not None:
            folder_id = current.folder_id
            remove = partial(self.remove_from_folder_requested.emit, ids, folder_id)
            menu.addAction(
                icons.icon("folder_minus", TOKENS.text), "Remove from this folder", remove
            )
        menu.addSeparator()
        menu.addAction(icons.icon("refresh", TOKENS.text), "Download again",
                       lambda: self.refetch_requested.emit(ids))  # fmt: skip
        noun = "post" if len(ids) == 1 else f"{len(ids)} posts"
        menu.addAction(icons.icon("trash", TOKENS.danger), f"Delete {noun}",
                       lambda: self.delete_requested.emit(ids))  # fmt: skip
        menu.exec(self._list.viewport().mapToGlobal(position))

    # -- filtering ---------------------------------------------------------------------------

    def _on_collection(self, collection: Collection) -> None:
        self._refilter(partial(self._proxy.set_collection, collection))
        self._cascade()

    def _on_media_filter(self, key: str) -> None:
        self._refilter(partial(self._proxy.set_media_filter, MediaFilter(key)))
        self._cascade()

    def _on_sort(self, key: str) -> None:
        self._model.sort_order = SortOrder(key)
        self._refilter(self._proxy.invalidate)
        self._cascade()

    def _refilter(self, change: Callable[[], None]) -> None:
        change()
        self._refresh_chrome()
        self._sync_detail()

    def _refresh_chrome(self) -> None:
        entries = self._model.entries()
        total = len(entries)
        self._stack.setCurrentIndex(0 if total == 0 else 1)
        sizes = Counter(folder for e in entries for folder in e.folders)
        favorites = sum(e.favorite for e in entries)
        self._collections.set_data(self._folders, total, favorites, sizes)

        current = self._collections.current()
        names = {f.id: f.name for f in self._folders}
        title = {
            CollectionKind.ALL: "Library",
            CollectionKind.FAVORITES: "Favorites",
            CollectionKind.FOLDER: names.get(current.folder_id or -1, "Folder"),
        }[current.kind]
        self._title.setText(title)
        shown = self._proxy.rowCount()
        in_collection = sum(current.contains(e) for e in entries)
        self._count.setText(
            f"{in_collection} posts"
            if shown == in_collection
            else f"{shown} of {in_collection} posts"
        )
        if current.kind is CollectionKind.FOLDER and not in_collection:
            self._placeholder.set_text(
                "This folder is empty",
                "Select posts (Ctrl/Shift-click) and use Folders, or drag them onto it.",
                "sad",
            )
        elif current.kind is CollectionKind.FAVORITES and not in_collection:
            self._placeholder.set_text(
                "No favorites yet", "Press F on a post you love. I won't tell anyone.", "calm"
            )
        else:
            self._placeholder.set_text(
                "Pick a post. I'll hold the rest.", "Click any tile to open it here.", "smug"
            )
