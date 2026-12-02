# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Qt item models over the repository's data."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from functools import cache
from html import escape
from typing import Any, Final

from PySide6.QtCore import (
    QAbstractListModel,
    QAbstractTableModel,
    QByteArray,
    QMimeData,
    QModelIndex,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import QColor, QFont

from yamori.storage.repository import LibraryEntry, LinkRecord, LinkState
from yamori.ui.theme import MONO_FAMILIES, TOKENS

AnyIndex = QModelIndex | QPersistentModelIndex
POST_ROLE: Final = Qt.ItemDataRole.UserRole + 1
SEARCH_ROLE: Final = Qt.ItemDataRole.UserRole + 2
SORT_ROLE: Final = Qt.ItemDataRole.UserRole + 3
ENTRY_ROLE: Final = Qt.ItemDataRole.UserRole + 4
POST_IDS_MIME: Final = "application/x-yamori-post-ids"
_ROOT: Final = QModelIndex()
_POST_KEY: Final = re.compile(r"p?[0-9]{1,20}")


class MediaFilter(StrEnum):
    ALL = "all"
    PHOTOS = "photos"
    VIDEOS = "videos"
    TEXT = "text"


class CollectionKind(StrEnum):
    ALL = "all"
    FAVORITES = "favorites"
    FOLDER = "folder"


@dataclass(frozen=True, slots=True)
class Collection:
    kind: CollectionKind
    folder_id: int | None = None

    def contains(self, entry: LibraryEntry) -> bool:
        match self.kind:
            case CollectionKind.ALL:
                return True
            case CollectionKind.FAVORITES:
                return entry.favorite
            case CollectionKind.FOLDER:
                return self.folder_id in entry.folders


ALL_POSTS: Final = Collection(CollectionKind.ALL)
FAVORITES: Final = Collection(CollectionKind.FAVORITES)


def encode_post_ids(post_ids: Sequence[str]) -> QMimeData:
    mime = QMimeData()
    mime.setData(POST_IDS_MIME, QByteArray("\n".join(post_ids).encode("ascii")))
    return mime


def decode_post_ids(mime: QMimeData) -> list[str]:
    """Post keys from an internal drag; anything that is not a numeric id or "p<id>" is dropped."""
    if not mime.hasFormat(POST_IDS_MIME):
        return []
    raw = bytes(mime.data(POST_IDS_MIME).data()).decode("ascii", errors="ignore")
    return [pid for pid in raw.split("\n") if _POST_KEY.fullmatch(pid)]


class SortOrder(StrEnum):
    ARCHIVED = "archived"
    POSTED = "posted"


class PostListModel(QAbstractListModel):
    def __init__(self) -> None:
        super().__init__()
        self._entries: list[LibraryEntry] = []
        self.sort_order = SortOrder.ARCHIVED

    def rowCount(self, parent: AnyIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self._entries)

    def data(self, index: AnyIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        entry = self._entries[index.row()]
        archived = entry.archived
        if role == ENTRY_ROLE:
            return entry
        if role == POST_ROLE:
            return archived
        if role == Qt.ItemDataRole.DisplayRole:
            return archived.post.author.name
        if role == SEARCH_ROLE:
            post = archived.post
            extra = [post.quoted.text if post.quoted else "", post.title or ""]
            if post.board is not None:
                extra.append(post.board.name)
            return "\n".join(
                [post.author.name, f"@{post.author.handle}", post.text, *extra]
            ).casefold()
        if role == SORT_ROLE:
            moment = (
                archived.archived_at
                if self.sort_order is SortOrder.ARCHIVED
                else archived.post.created_at
            )
            return moment.timestamp()
        return None

    def flags(self, index: AnyIndex) -> Qt.ItemFlag:
        base = super().flags(index)
        return base | Qt.ItemFlag.ItemIsDragEnabled if index.isValid() else base

    def mimeTypes(self) -> list[str]:
        return [POST_IDS_MIME]

    def mimeData(self, indexes: Sequence[QModelIndex]) -> QMimeData:
        ids = dict.fromkeys(self._entries[i.row()].id for i in indexes if i.isValid())
        return encode_post_ids(list(ids))

    def supportedDragActions(self) -> Qt.DropAction:
        return Qt.DropAction.CopyAction

    def reset(self, entries: Sequence[LibraryEntry]) -> None:
        self.beginResetModel()
        self._entries = list(entries)
        self.endResetModel()

    def upsert(self, entries: Iterable[LibraryEntry]) -> None:
        """Insert new entries at the top, update existing ones in place."""
        for entry in entries:
            row = self.row_of(entry.id)
            if row is None:
                self.beginInsertRows(_ROOT, 0, 0)
                self._entries.insert(0, entry)
                self.endInsertRows()
            else:
                self._entries[row] = entry
                changed = self.index(row)
                self.dataChanged.emit(changed, changed)

    def remove(self, post_ids: Iterable[str]) -> None:
        doomed = set(post_ids)
        for row in reversed(range(len(self._entries))):
            if self._entries[row].id in doomed:
                self.beginRemoveRows(_ROOT, row, row)
                del self._entries[row]
                self.endRemoveRows()

    def entries(self) -> list[LibraryEntry]:
        return list(self._entries)

    def entry(self, post_id: str) -> LibraryEntry | None:
        row = self.row_of(post_id)
        return None if row is None else self._entries[row]

    def row_of(self, post_id: str) -> int | None:
        return next((i for i, e in enumerate(self._entries) if e.id == post_id), None)


class PostFilterProxy(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self._terms: tuple[str, ...] = ()
        self._media = MediaFilter.ALL
        self._collection = ALL_POSTS
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(True)

    def set_query(self, query: str) -> None:
        self.beginFilterChange()
        self._terms = tuple(query.casefold().split())
        self.endFilterChange()

    def set_media_filter(self, media: MediaFilter) -> None:
        self.beginFilterChange()
        self._media = media
        self.endFilterChange()

    def set_collection(self, collection: Collection) -> None:
        self.beginFilterChange()
        self._collection = collection
        self.endFilterChange()

    def filterAcceptsRow(self, source_row: int, source_parent: AnyIndex) -> bool:
        index = self.sourceModel().index(source_row, 0, source_parent)
        entry: LibraryEntry = index.data(ENTRY_ROLE)
        if not self._collection.contains(entry):
            return False
        post = entry.archived.post
        media_ok = {
            MediaFilter.ALL: True,
            MediaFilter.PHOTOS: post.has_photos,
            MediaFilter.VIDEOS: post.has_video,
            MediaFilter.TEXT: not post.media,
        }[self._media]
        if not media_ok:
            return False
        haystack: str = index.data(SEARCH_ROLE)
        return all(term in haystack for term in self._terms)


_STATE_COLORS: Final = {
    LinkState.PENDING: TOKENS.info,
    LinkState.ARCHIVED: TOKENS.success,
    LinkState.FAILED: TOKENS.danger,
    LinkState.UNAVAILABLE: TOKENS.warning,
    LinkState.DISMISSED: TOKENS.faint,
}
_STATE_LABELS: Final = {
    LinkState.PENDING: "Pending",
    LinkState.ARCHIVED: "Archived",
    LinkState.FAILED: "Failed",
    LinkState.UNAVAILABLE: "Unavailable",
    LinkState.DISMISSED: "Deleted",
}


class LinkTableModel(QAbstractTableModel):
    HEADERS: Final = ("Status", "Post", "Source", "Tries", "Updated", "Details")

    def __init__(self) -> None:
        super().__init__()
        self._records: list[LinkRecord] = []
        self._working: set[str] = set()
        self._pulse = 1.0

    def rowCount(self, parent: AnyIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self._records)

    def columnCount(self, parent: AnyIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index: AnyIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        record = self._records[index.row()]
        column = index.column()
        working = record.post_id in self._working
        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(record, column, working)
        if role == Qt.ItemDataRole.ForegroundRole and column == 0:
            color = QColor(TOKENS.accent if working else _STATE_COLORS[record.state])
            if working:
                color.setAlphaF(self._pulse)
            return color
        if role == Qt.ItemDataRole.ForegroundRole and column == 5:
            return QColor(TOKENS.muted)
        if role == Qt.ItemDataRole.FontRole and column == 1:
            return _mono_font()  # URLs read best in the universe's mono face
        if role == Qt.ItemDataRole.ToolTipRole and column == 5 and record.error:
            # Tooltips auto-detect rich text: escape the untrusted message and wrap it ourselves.
            return f"<p style='white-space:pre-wrap'>{escape(record.error)}</p>"
        return None

    @staticmethod
    def _display(record: LinkRecord, column: int, working: bool) -> str:
        match column:
            case 0:
                return "●  Working…" if working else f"●  {_STATE_LABELS[record.state]}"
            case 1:
                return record.link.canonical_url.removeprefix("https://")
            case 2:
                return record.source.capitalize()
            case 3:
                return str(record.attempts)
            case 4:
                return _relative(record.updated_at)
            case _:
                return record.error or ""

    def reset(self, records: Sequence[LinkRecord], working: set[str]) -> None:
        self.beginResetModel()
        self._records = list(records)
        self._working = set(working)
        self.endResetModel()

    def record(self, row: int) -> LinkRecord:
        return self._records[row]

    def set_pulse(self, opacity: float) -> None:
        """Opacity of the "Working…" status; animated by the queue page while downloading."""
        self._pulse = opacity
        for row, record in enumerate(self._records):
            if record.post_id in self._working:
                cell = self.index(row, 0)
                self.dataChanged.emit(cell, cell, [Qt.ItemDataRole.ForegroundRole])


@cache
def _mono_font() -> QFont:
    font = QFont()
    font.setFamilies(list(MONO_FAMILIES))
    font.setPointSizeF(9.2)
    return font


def _relative(moment: datetime) -> str:
    seconds = (datetime.now(moment.tzinfo) - moment).total_seconds()
    if seconds < 60:
        return "just now"
    for size, unit in ((86_400, "d"), (3_600, "h"), (60, "m")):
        if seconds >= size:
            return f"{int(seconds // size)}{unit} ago"
    return moment.astimezone().strftime("%Y-%m-%d")
