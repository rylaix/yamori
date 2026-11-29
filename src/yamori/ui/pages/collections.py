# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Sidebar of collections: all posts, favorites and user folders (also drop targets)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent, QFont, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
)

from yamori.storage.repository import Folder
from yamori.ui import icons
from yamori.ui.models import ALL_POSTS, FAVORITES, Collection, CollectionKind, decode_post_ids
from yamori.ui.theme import TOKENS
from yamori.ui.widgets import PlainLabel

_COLLECTION_ROLE: Final = Qt.ItemDataRole.UserRole + 1
_COUNT_ROLE: Final = Qt.ItemDataRole.UserRole + 2
_ICON_ROLE: Final = Qt.ItemDataRole.UserRole + 3
_HEADER_ROLE: Final = Qt.ItemDataRole.UserRole + 4
AnyIndex = QModelIndex | QPersistentModelIndex


class _CollectionDelegate(QStyledItemDelegate):
    def sizeHint(self, option: QStyleOptionViewItem, index: AnyIndex) -> QSize:
        return QSize(option.rect.width(), 30 if index.data(_HEADER_ROLE) else 36)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: AnyIndex) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(6, 2, -6, -2)
        if index.data(_HEADER_ROLE):
            font = QFont(option.font)
            font.setPointSizeF(9.0)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor(TOKENS.faint))
            painter.drawText(rect.adjusted(8, 8, 0, 0), Qt.AlignmentFlag.AlignLeft, "Folders")
            painter.restore()
            return

        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        drop_target = bool(index.data(Qt.ItemDataRole.AccessibleDescriptionRole))
        if selected or hovered or drop_target:
            painter.setPen(QColor(TOKENS.accent) if drop_target else Qt.PenStyle.NoPen)
            painter.setBrush(
                QColor(TOKENS.accent_soft if selected or drop_target else TOKENS.hover)
            )
            painter.drawRoundedRect(rect, 8, 8)

        icon_name, icon_color = index.data(_ICON_ROLE)
        painter.drawPixmap(
            rect.left() + 10, rect.center().y() - 8, icons.pixmap(icon_name, icon_color, 16)
        )
        count = str(index.data(_COUNT_ROLE) or 0)
        metrics = painter.fontMetrics()
        count_width = metrics.horizontalAdvance(count)
        painter.setPen(QColor(TOKENS.muted))
        painter.drawText(
            QRect(rect.right() - count_width - 10, rect.top(), count_width, rect.height()),
            Qt.AlignmentFlag.AlignVCenter,
            count,
        )
        painter.setPen(QColor(TOKENS.text if selected else TOKENS.text_soft))
        name_rect = QRect(
            rect.left() + 34, rect.top(), rect.width() - 54 - count_width, rect.height()
        )
        name = metrics.elidedText(
            index.data(Qt.ItemDataRole.DisplayRole), Qt.TextElideMode.ElideRight, name_rect.width()
        )
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter, name)
        painter.restore()


class _DropList(QListWidget):
    """Accepts post ids dragged from the library onto Favorites or a folder."""

    posts_dropped = Signal(object, list)

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self._hover: QListWidgetItem | None = None

    def _target(self, position: QPoint) -> QListWidgetItem | None:
        item = self.itemAt(position)
        if item is None:
            return None
        collection = item.data(_COLLECTION_ROLE)
        return (
            item if collection is not None and collection.kind is not CollectionKind.ALL else None
        )

    def _set_hover(self, item: QListWidgetItem | None) -> None:
        if self._hover is not None:
            self._hover.setData(Qt.ItemDataRole.AccessibleDescriptionRole, None)
        self._hover = item
        if item is not None:
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, "drop")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if decode_post_ids(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        target = self._target(event.position().toPoint())
        self._set_hover(target)
        if target is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: object) -> None:
        self._set_hover(None)

    def dropEvent(self, event: QDropEvent) -> None:
        target = self._target(event.position().toPoint())
        self._set_hover(None)
        ids = decode_post_ids(event.mimeData())
        if target is None or not ids:
            event.ignore()
            return
        event.acceptProposedAction()
        self.posts_dropped.emit(target.data(_COLLECTION_ROLE), ids)


class CollectionsPanel(QFrame):
    selected = Signal(object)  # Collection
    create_requested = Signal()
    rename_requested = Signal(int)
    delete_requested = Signal(int)
    posts_dropped = Signal(object, list)  # Collection, post ids

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Collections")
        self.setMinimumWidth(190)
        self.setMaximumWidth(260)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 14, 8, 10)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(10, 0, 4, 0)
        header.addWidget(PlainLabel("Collections", "faint"))
        header.addStretch(1)
        add = QToolButton()
        add.setIcon(icons.icon("folder_plus", TOKENS.muted, active=TOKENS.text, size=16))
        add.setToolTip("New folder")
        add.setAutoRaise(True)
        add.setCursor(Qt.CursorShape.PointingHandCursor)
        add.clicked.connect(self.create_requested)
        header.addWidget(add)
        layout.addLayout(header)

        self._list = _DropList()
        self._list.setObjectName("CollectionList")
        self._list.setItemDelegate(_CollectionDelegate(self._list))
        self._list.setMouseTracking(True)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._context_menu)
        self._list.currentItemChanged.connect(self._on_current)
        self._list.posts_dropped.connect(self.posts_dropped)
        layout.addWidget(self._list, 1)
        self._current = ALL_POSTS

    def current(self) -> Collection:
        return self._current

    def select(self, collection: Collection) -> None:
        for row in range(self._list.count()):
            if self._list.item(row).data(_COLLECTION_ROLE) == collection:
                self._list.setCurrentRow(row)
                return
        self._list.setCurrentRow(0)

    def set_data(
        self, folders: Sequence[Folder], total: int, favorites: int, folder_sizes: Mapping[int, int]
    ) -> None:
        current = self._current
        self._list.blockSignals(True)
        self._list.clear()
        self._add(ALL_POSTS, "All posts", total, ("library", TOKENS.muted))
        self._add(FAVORITES, "Favorites", favorites, ("star_filled", TOKENS.favorite))
        header = QListWidgetItem()
        header.setData(_HEADER_ROLE, True)
        header.setFlags(Qt.ItemFlag.NoItemFlags)
        self._list.addItem(header)
        for folder in folders:
            collection = Collection(CollectionKind.FOLDER, folder.id)
            self._add(
                collection, folder.name, folder_sizes.get(folder.id, 0), ("folder", TOKENS.accent)
            )
        self._list.blockSignals(False)
        self.select(current)

    def _add(self, collection: Collection, name: str, count: int, icon: tuple[str, str]) -> None:
        item = QListWidgetItem(name)
        item.setData(_COLLECTION_ROLE, collection)
        item.setData(_COUNT_ROLE, count)
        item.setData(_ICON_ROLE, icon)
        self._list.addItem(item)

    def _on_current(self, item: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        collection = item.data(_COLLECTION_ROLE) if item is not None else None
        if collection is None:
            return
        if collection != self._current:
            self._current = collection
            self.selected.emit(collection)

    def _context_menu(self, position: QPoint) -> None:
        item = self._list.itemAt(position)
        collection = item.data(_COLLECTION_ROLE) if item is not None else None
        menu = QMenu(self)
        if collection is not None and collection.kind is CollectionKind.FOLDER:
            folder_id = collection.folder_id
            menu.addAction(
                icons.icon("paste", TOKENS.text),
                "Rename…",
                lambda: self.rename_requested.emit(folder_id),
            )
            menu.addAction(
                icons.icon("trash", TOKENS.danger),
                "Delete folder",
                lambda: self.delete_requested.emit(folder_id),
            )
            menu.addSeparator()
        menu.addAction(icons.icon("folder_plus", TOKENS.text), "New folder…", self.create_requested)
        menu.exec(self._list.viewport().mapToGlobal(position))
