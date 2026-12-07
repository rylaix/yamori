# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Full rendering of an archived post: profile header, text, media grid, quote, stats."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Final

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from yamori.domain.models import ArchivedPost, MediaItem, MediaKind, Post, Source, TextLink
from yamori.storage.media_store import MediaStore
from yamori.ui import icons
from yamori.ui.formatting import compact_number, duration, long_date, short_date
from yamori.ui.images import ImageCache, stepped
from yamori.ui.safe_text import render_post_text
from yamori.ui.theme import TOKENS
from yamori.ui.widgets import AvatarButton, PlainLabel, button, expanding

_GRID_GAP: Final = 4
_SINGLE_MAX_HEIGHT: Final = 520


_VIDEO_SUFFIXES: Final = frozenset({".mp4", ".mov", ".webm"})


@dataclass(frozen=True, slots=True)
class ViewerItem:
    kind: MediaKind
    path: Path
    poster: Path | None
    alt_text: str | None

    @property
    def is_video_file(self) -> bool:
        """GIFs are normally animated WebP; older archives (or no ffmpeg) keep the MP4."""
        return self.path.suffix.lower() in _VIDEO_SUFFIXES


@dataclass(frozen=True, slots=True)
class ViewerRequest:
    """What the media viewer shows: the files of one post, and where the click came from."""

    items: tuple[ViewerItem, ...]
    start: int
    post_id: str
    title: str = ""
    subtitle: str = ""
    origin: QRect | None = None  # the clicked thumbnail, in global coordinates


def viewer_items(post: Post, folder_id: str, store: MediaStore) -> list[ViewerItem]:
    """The downloaded media of `post`, in order; missing files are left out."""
    return [
        ViewerItem(
            kind=item.kind,
            path=path,
            poster=store.file(folder_id, item.preview_file),
            alt_text=item.alt_text,
        )
        for item in post.media
        if (path := store.file(folder_id, item.file)) is not None
    ]


def all_viewer_items(archived: ArchivedPost, store: MediaStore) -> list[ViewerItem]:
    """Every downloaded file of a post, the quoted post's included."""
    items = viewer_items(archived.post, archived.id, store)
    if archived.post.quoted is not None:
        items += viewer_items(archived.post.quoted, archived.id, store)
    return items


class SafeTextLabel(QLabel):
    """Rich text built exclusively by `render_post_text`; links resolve via a side table."""

    link_requested = Signal(str)

    def __init__(
        self,
        text: str,
        links: Sequence[TextLink],
        role: str = "body",
        source: Source = Source.X,
    ) -> None:
        super().__init__()
        self._rich = render_post_text(text, links, TOKENS.accent, source)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setText(self._rich.html)
        self.setProperty("role", role)
        self.setWordWrap(True)
        self.setOpenExternalLinks(False)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.linkActivated.connect(self._activate)
        self.linkHovered.connect(self._hover)

    def _activate(self, href: str) -> None:
        if (target := self._rich.target(href)) is not None:
            self.link_requested.emit(target)

    def _hover(self, href: str) -> None:
        target = self._rich.target(href) if href else None
        if target:
            # Show the real destination; escaped and wrapped so it can only be plain text.
            QToolTip.showText(self.cursor().pos(), f"<span>{escape(target)}</span>", self)
        else:
            QToolTip.hideText()


class MediaTile(QAbstractButton):
    menu_requested = Signal(QPoint)  # global position

    def __init__(
        self, item: MediaItem, image: Path | None, images: ImageCache, *, single: bool
    ) -> None:
        super().__init__()
        self._item = item
        self._image = image
        self._images = images
        self._single = single
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        policy.setHeightForWidth(single)
        self.setSizePolicy(policy)
        self.setMinimumHeight(120)
        if item.alt_text:
            self.setToolTip(f"<p style='white-space:pre-wrap'>{escape(item.alt_text)}</p>")

    def hasHeightForWidth(self) -> bool:
        return self._single

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.menu_requested.emit(event.globalPos())

    def heightForWidth(self, width: int) -> int:
        w, h = self._item.width or 16, self._item.height or 9
        return max(160, min(_SINGLE_MAX_HEIGHT, round(width * h / max(w, 1))))

    def sizeHint(self) -> QSize:
        return QSize(400, self.heightForWidth(400) if self._single else 200)

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        rect = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(rect, 12, 12)
        painter.setClipPath(clip)
        painter.fillRect(rect, QColor("#000000"))
        pixmap = (
            self._images.cover(self._image, stepped(self.size()), self.devicePixelRatioF())
            if self._image is not None
            else None
        )
        if pixmap is not None:
            painter.drawPixmap(_centered(pixmap, rect), pixmap, QRectF(pixmap.rect()))
        else:
            glyph = icons.pixmap("film" if self._item.kind.is_motion else "image", TOKENS.faint, 32)
            painter.drawPixmap(self.width() // 2 - 16, self.height() // 2 - 16, glyph)

        if self.underMouse():
            painter.fillRect(rect, QColor(255, 255, 255, 18))
        if self._item.kind.is_motion:
            self._paint_motion_overlay(painter)

    def _paint_motion_overlay(self, painter: QPainter) -> None:
        center = self.rect().center()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 150))
        painter.drawEllipse(center, 26, 26)
        painter.drawPixmap(center.x() - 11, center.y() - 12, icons.pixmap("play", "#ffffff", 24))
        label = "GIF" if self._item.kind is MediaKind.GIF else duration(self._item.duration_ms)
        if label:
            font = QFont()
            font.setPointSizeF(9)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            badge = QRectF(
                10, self.height() - 30, painter.fontMetrics().horizontalAdvance(label) + 14, 20
            )
            path = QPainterPath()
            path.addRoundedRect(badge, 6, 6)
            painter.fillPath(path, QColor(0, 0, 0, 180))
            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)


class MediaGrid(QWidget):
    activated = Signal(int, QRect)  # index, the tile in global coordinates
    menu_requested = Signal(int, QPoint)

    def __init__(self, tiles: list[MediaTile]) -> None:
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(_GRID_GAP)
        count = len(tiles)
        # Layouts for 1-4 items; more than four (rare) continue in rows of two.
        positions: list[tuple[int, int, int, int]]
        if count == 1:
            positions = [(0, 0, 1, 2)]
        elif count == 3:
            positions = [(0, 0, 2, 1), (0, 1, 1, 1), (1, 1, 1, 1)]
        else:
            positions = [(i // 2, i % 2, 1, 1) for i in range(count)]
        for index, (tile, (row, column, rows, columns)) in enumerate(
            zip(tiles, positions, strict=True)
        ):
            tile.clicked.connect(
                lambda _=False, i=index, t=tile: self.activated.emit(
                    i, QRect(t.mapToGlobal(QPoint(0, 0)), t.size())
                )
            )
            tile.menu_requested.connect(lambda at, i=index: self.menu_requested.emit(i, at))
            grid.addWidget(tile, row, column, rows, columns)
        if count > 1:
            rows_used = max(r + rs for r, _, rs, _ in positions)
            self.setFixedHeight(rows_used * 220 + (rows_used - 1) * _GRID_GAP)


class StatsRow(QWidget):
    def __init__(self, post: Post) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(22)
        stats = post.engagement
        for icon_name, value, tip in (
            ("reply", stats.replies, "Replies"),
            ("repost", stats.reposts, "Reposts"),
            ("heart", stats.likes, "Likes"),
            ("bookmark", stats.bookmarks, "Bookmarks"),
            ("eye", stats.views, "Views"),
            ("star", stats.saves, "Saves"),
        ):
            if value is None:
                continue
            cell = QHBoxLayout()
            cell.setSpacing(6)
            glyph = QLabel()
            glyph.setPixmap(icons.pixmap(icon_name, TOKENS.muted, 16))
            cell.addWidget(glyph)
            number = PlainLabel(compact_number(value), "muted")
            number.setToolTip(f"{value:,} {tip.lower()}")
            cell.addWidget(number)
            layout.addLayout(cell)
        layout.addStretch(1)


class ProfileHeader(QFrame):
    """Banner + avatar + name + bio: the 'profile' part of an archived post."""

    profile_requested = Signal()
    link_requested = Signal(str)
    download_requested = Signal()

    def __init__(self, archived: ArchivedPost, store: MediaStore, images: ImageCache) -> None:
        super().__init__()
        self.setObjectName("Card")
        author = archived.post.author
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 16)
        layout.setSpacing(0)

        avatar = images.avatar(
            store.file(archived.id, author.avatar_file),
            author.name,
            _AVATAR,
            self.devicePixelRatioF(),
        )
        banner = _Banner(store.file(archived.id, author.banner_file), images, avatar)
        site = "pinterest.com" if author.source is Source.PINTEREST else "x.com"
        banner.avatar.setToolTip(f"Open profile on {site}")
        banner.avatar.clicked.connect(self.profile_requested)
        layout.addWidget(banner)

        details = QVBoxLayout()
        details.setContentsMargins(18, 10, 18, 0)
        details.setSpacing(2)
        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        name = button_like_label(author.name, "name")
        name.clicked.connect(self.profile_requested)
        name_row.addWidget(name)
        if author.verified:
            badge = QLabel()
            badge.setPixmap(icons.pixmap("verified", TOKENS.accent, 18))
            badge.setToolTip("Verified")
            name_row.addWidget(badge)
        name_row.addStretch(1)
        if author.source is Source.X:
            download = button(
                "Download posts", "queue", "ghost", f"Save posts from @{author.handle}'s profile"
            )
            download.clicked.connect(self.download_requested)
            name_row.addWidget(download)
        details.addLayout(name_row)
        handle = button_like_label(f"@{author.handle}", "handle")
        handle.clicked.connect(self.profile_requested)
        details.addWidget(handle, alignment=Qt.AlignmentFlag.AlignLeft)
        if author.description:
            bio = SafeTextLabel(author.description, (), role="")
            bio.setContentsMargins(0, 8, 0, 0)
            bio.link_requested.connect(self.link_requested)
            details.addWidget(bio)
        layout.addLayout(details)


_AVATAR: Final = 76
_BANNER_HEIGHT: Final = 150


class _Banner(QWidget):
    """Profile banner with the avatar overlapping its lower edge."""

    def __init__(self, path: Path | None, images: ImageCache, avatar: QPixmap) -> None:
        super().__init__()
        self._path = path
        self._images = images
        self._image_height = _BANNER_HEIGHT if path else 72
        self.setFixedHeight(self._image_height + _AVATAR // 2)
        self.avatar = AvatarButton(_AVATAR, ring=TOKENS.surface, parent=self)
        self.avatar.set_pixmap(avatar)
        self.avatar.move(18, self._image_height - _AVATAR // 2)

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(0, 0, self.width(), self._image_height)
        clip = QPainterPath()
        clip.addRoundedRect(area.adjusted(1, 1, -1, 16), 15, 15)
        clip = clip.intersected(_rect_path(area))
        painter.setClipPath(clip)
        size = stepped(QSize(self.width(), self._image_height))
        pixmap = (
            self._images.cover(self._path, size, self.devicePixelRatioF()) if self._path else None
        )
        if pixmap is not None:
            painter.drawPixmap(_centered(pixmap, area), pixmap, QRectF(pixmap.rect()))
        else:
            gradient = QLinearGradient(area.topLeft(), area.bottomRight())
            gradient.setColorAt(0, QColor(TOKENS.accent_soft))
            gradient.setColorAt(1, QColor(TOKENS.raised))
            painter.fillRect(area, gradient)


def _board_link(post: Post) -> TextLink | None:
    if post.board is None:
        return None
    return TextLink(url=post.board.url, display=post.board.name)


def _centered(pixmap: QPixmap, area: QRectF) -> QRectF:
    """Where a slightly larger, size-stepped cover pixmap lands so it stays centered on `area`."""
    ratio = pixmap.devicePixelRatio() or 1.0
    width, height = pixmap.width() / ratio, pixmap.height() / ratio
    return QRectF(area.center().x() - width / 2, area.center().y() - height / 2, width, height)


def _rect_path(rect: QRectF) -> QPainterPath:
    path = QPainterPath()
    path.addRect(rect)
    return path


def button_like_label(text: str, variant: str) -> QPushButton:
    """Flat, link-styled button. QPushButton text is always plain, so it's safe for names."""
    widget = QPushButton(text)
    widget.setProperty("variant", variant)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setFlat(True)
    return widget


class PostCard(QFrame):
    """A post body. Nested (quoted) posts reuse this class in compact mode."""

    link_requested = Signal(str)
    media_requested = Signal(object, int, object)  # Post, index, thumbnail rect (global)
    media_menu_requested = Signal(object, int, QPoint)  # Post, index, global position

    def __init__(
        self,
        post: Post,
        folder_id: str,
        store: MediaStore,
        images: ImageCache,
        *,
        nested: bool = False,
    ) -> None:
        super().__init__()
        self.setObjectName("QuoteCard" if nested else "Card")
        layout = QVBoxLayout(self)
        margin = 14 if nested else 18
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(12)

        if nested:
            layout.addLayout(self._compact_header(post, folder_id, store, images))
        if post.reply_to:
            reply = SafeTextLabel(f"Replying to @{post.reply_to}", (), role="muted")
            reply.link_requested.connect(self.link_requested)
            layout.addWidget(reply)
        if post.title:
            title = PlainLabel(post.title, "subtitle")
            title.setWordWrap(True)
            layout.addWidget(title)
        if post.text:
            body = SafeTextLabel(
                post.text, post.links, role="" if nested else "body", source=post.source
            )
            body.link_requested.connect(self.link_requested)
            layout.addWidget(body)

        if post.media:
            tiles = [
                MediaTile(
                    item,
                    store.file(folder_id, item.preview_file if item.kind.is_motion else item.file),
                    images,
                    single=len(post.media) == 1,
                )
                for item in post.media
            ]
            grid = MediaGrid(tiles)
            grid.activated.connect(
                lambda index, origin: self.media_requested.emit(post, index, origin)
            )
            grid.menu_requested.connect(
                lambda index, at: self.media_menu_requested.emit(post, index, at)
            )
            layout.addWidget(grid)

        if post.quoted is not None:
            quoted = PostCard(post.quoted, folder_id, store, images, nested=True)
            quoted.link_requested.connect(self.link_requested)
            quoted.media_requested.connect(self.media_requested)
            quoted.media_menu_requested.connect(self.media_menu_requested)
            layout.addWidget(quoted)

        if post.website is not None or post.board is not None:
            layout.addLayout(self._pin_details(post))

        if not nested:
            meta = QHBoxLayout()
            meta.setSpacing(8)
            meta.addWidget(PlainLabel(long_date(post.created_at), "muted"))
            if post.sensitive:
                meta.addWidget(PlainLabel("Sensitive", "chip-warning"))
            if post.lang and post.lang not in {"und", "zxx", "qme"}:
                meta.addWidget(PlainLabel(post.lang.upper(), "chip"))
            meta.addStretch(1)
            layout.addLayout(meta)
            layout.addWidget(StatsRow(post))

    def _pin_details(self, post: Post) -> QVBoxLayout:
        """Where a pin was saved from and the board it was saved to, as plain link buttons."""
        column = QVBoxLayout()
        column.setSpacing(2)
        for prefix, link in (
            ("From", post.website),
            ("Saved to", _board_link(post)),
        ):
            if link is None:
                continue
            row = QHBoxLayout()
            row.setSpacing(6)
            row.addWidget(PlainLabel(prefix, "muted"))
            target = button_like_label(link.display, "handle")
            target.setToolTip(link.url)
            target.clicked.connect(lambda _=False, url=link.url: self.link_requested.emit(url))
            row.addWidget(target)
            row.addStretch(1)
            column.addLayout(row)
        return column

    def _compact_header(
        self, post: Post, folder_id: str, store: MediaStore, images: ImageCache
    ) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        avatar = AvatarButton(22)
        avatar.set_pixmap(
            images.avatar(
                store.file(folder_id, post.author.avatar_file),
                post.author.name,
                22,
                self.devicePixelRatioF(),
            )
        )
        avatar.clicked.connect(lambda: self.link_requested.emit(post.author.profile_url))
        row.addWidget(avatar)
        name = PlainLabel(post.author.name)
        name.setStyleSheet("font-weight: 700;")
        row.addWidget(name)
        row.addWidget(PlainLabel(f"@{post.author.handle} · {short_date(post.created_at)}", "muted"))
        row.addStretch(1)
        return row


class PostDetail(QWidget):
    """Scrollable content of the detail pane."""

    link_requested = Signal(str)
    media_requested = Signal(object)  # ViewerRequest
    copy_requested = Signal(object)  # list[ViewerItem]
    reveal_requested = Signal()
    profile_download_requested = Signal(object)  # Author

    def __init__(self, archived: ArchivedPost, store: MediaStore, images: ImageCache) -> None:
        super().__init__()
        self._archived = archived
        self._store = store
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 32)
        layout.setSpacing(14)

        header = ProfileHeader(archived, store, images)
        header.profile_requested.connect(
            lambda: self.link_requested.emit(archived.post.author.profile_url)
        )
        header.link_requested.connect(self.link_requested)
        header.download_requested.connect(
            lambda: self.profile_download_requested.emit(archived.post.author)
        )
        layout.addWidget(header)

        card = PostCard(archived.post, archived.id, store, images)
        card.link_requested.connect(self.link_requested)
        card.media_requested.connect(self._open_media)
        card.media_menu_requested.connect(self._media_menu)
        layout.addWidget(card)

        footer = QHBoxLayout()
        footer.addWidget(
            PlainLabel(
                f"Archived {long_date(archived.archived_at)} via {archived.provider}"
                f"  ·  ID {archived.id}",
                "faint",
            )
        )
        footer.addWidget(expanding())
        layout.addLayout(footer)
        layout.addStretch(1)

    def _pick(self, post: Post, index: int) -> tuple[list[ViewerItem], int] | None:
        """The post's files and the position of the clicked one among those on disk."""
        items = viewer_items(post, self._archived.id, self._store)
        if not items:
            return None
        clicked = self._store.file(self._archived.id, post.media[index].file)
        position = next((i for i, item in enumerate(items) if item.path == clicked), None)
        return items, min(index, len(items) - 1) if position is None else position

    def _open_media(self, post: Post, index: int, origin: QRect | None = None) -> None:
        picked = self._pick(post, index)
        if picked is None:
            return
        items, start = picked
        self.media_requested.emit(
            ViewerRequest(
                items=tuple(items),
                start=start,
                post_id=self._archived.id,
                title=post.author.name,
                subtitle=short_date(post.created_at),
                origin=origin,
            )
        )

    def _media_menu(self, post: Post, index: int, at: QPoint) -> None:
        picked = self._pick(post, index)
        menu = QMenu(self)
        if picked is not None:
            items, start = picked
            item = items[start]
            noun = (
                "video"
                if item.kind is MediaKind.VIDEO
                else "GIF"
                if item.kind.is_motion
                else "image"
            )
            menu.addAction(icons.icon("fullscreen", TOKENS.text), f"Open {noun}",
                           lambda: self._open_media(post, index))  # fmt: skip
            menu.addAction(icons.icon("copy", TOKENS.text), f"Copy {noun}",
                           lambda: self.copy_requested.emit([item]))  # fmt: skip
            if len(items) > 1:
                menu.addAction(icons.icon("copy", TOKENS.text), f"Copy all {len(items)} files",
                               lambda: self.copy_requested.emit(items))  # fmt: skip
            menu.addSeparator()
        menu.addAction(
            icons.icon("folder", TOKENS.text), "Show in folder", self.reveal_requested.emit
        )
        menu.exec(at)
