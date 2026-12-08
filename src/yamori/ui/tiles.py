# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Media-first tiles for the library grid (custom painted, fast with thousands of posts).

A tile is the post's first image (or its text, for text-only posts) with a caption strip
below: avatar, author and date. Badges on the image tell videos, GIFs and multi-media posts
apart; a pink star marks favorites. Hover lifts the tile and lets the image breathe a little;
selection draws a lilac ring.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Final

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import (
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from yamori.domain.models import ArchivedPost, MediaKind
from yamori.storage.media_store import MediaStore
from yamori.storage.repository import LibraryEntry
from yamori.ui import icons
from yamori.ui.formatting import duration, short_date
from yamori.ui.images import ImageCache
from yamori.ui.models import ENTRY_ROLE
from yamori.ui.motion import SNAPPY, RowMotion, mix
from yamori.ui.theme import DISPLAY_FAMILIES, MONO_FAMILIES, TOKENS

GAP: Final = 14  # space between tiles
CAPTION: Final = 54  # height of the caption strip under the image
IMAGE_RATIO: Final = 1.18  # image height / width: slightly portrait, like most saved art
_RADIUS: Final = 16.0
_AVATAR: Final = 24
_SIZE_STEP: Final = 8  # cache thumbnails at stepped sizes so live resizing stays cheap


def tile_size(width: int) -> QSize:
    """Grid cell size (including the gap) for tiles `width` pixels wide."""
    return QSize(width + GAP, round(width * IMAGE_RATIO) + CAPTION + GAP)


class PostTileDelegate(QStyledItemDelegate):
    def __init__(
        self,
        store: MediaStore,
        images: ImageCache,
        motion: RowMotion | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._images = images
        self._motion = motion
        self._waiting: set[str] = set()  # tiles showing a placeholder until decoded
        self._glides: dict[str, tuple[float, float, float]] = {}
        self._name_font = QFont()
        self._name_font.setWeight(QFont.Weight.DemiBold)
        self._name_font.setPointSizeF(9.8)
        self._meta_font = QFont()
        self._meta_font.setPointSizeF(8.8)
        self._badge_font = QFont()
        self._badge_font.setFamilies(list(MONO_FAMILIES))
        self._badge_font.setPointSizeF(8.2)
        self._badge_font.setWeight(QFont.Weight.Bold)
        self._handle_font = QFont()
        self._handle_font.setFamilies(list(MONO_FAMILIES))
        self._handle_font.setPointSizeF(8.2)
        self._quote_font = QFont()
        self._quote_font.setFamilies(list(DISPLAY_FAMILIES))
        self._quote_font.setPointSizeF(12.5)
        self._quote_font.setWeight(QFont.Weight.Medium)

    def glide(
        self, moves: dict[str, tuple[float, float, float]], fresh: Sequence[str], ms: int
    ) -> None:
        """Draw tiles where they were and slide them to their new places over `ms`.

        `moves` maps a post to (dx, dy, scale) of its old place relative to the new one;
        `fresh` tiles weren't on screen before and fade in instead.
        """
        if self._motion is None:
            return
        self._glides = moves
        for key in moves:
            self._motion.kick("glide", key, 1.0, 0.0, ms)
        for key in fresh:
            self._motion.spring("appear", key, 0.0, 1.0, delay=ms / 3000)

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        view = self.parent()
        grid = view.gridSize() if isinstance(view, QListView) else QSize()
        return grid if grid.isValid() else tile_size(220)

    # -- painting ------------------------------------------------------------------------------

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        entry: LibraryEntry | None = index.data(ENTRY_ROLE)
        if entry is None:
            return
        key = entry.archived.post.key
        glide = self._motion.value("glide", key, 0.0) if self._motion else 0.0
        move = self._glides.get(key) if glide else None
        if move is None:
            self._draw(painter, option, entry, None, 1.0)
            return
        dx, dy, size = move
        if abs(dy) * 2 < option.rect.height():  # same row: travel there
            self._draw(
                painter, option, entry, (dx * glide, dy * glide, 1.0 + (size - 1.0) * glide), 1.0
            )
        else:  # wrapped to another row: fade out there and in here, instead of cutting across
            self._draw(painter, option, entry, move, glide)
            self._draw(painter, option, entry, (0.0, 0.0, 1.0 - 0.06 * glide), 1.0 - glide)

    def _draw(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        entry: LibraryEntry,
        place: tuple[float, float, float] | None,
        alpha: float,
    ) -> None:
        """Paint one tile, shifted by `place` (dx, dy, scale) and faded to `alpha`."""
        archived = entry.archived
        post = archived.post
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        hover, select, appear, glow = self._levels(post.key, hovered, selected)
        ratio = painter.device().devicePixelRatioF() if painter.device() else 1.0

        tile = QRectF(option.rect).adjusted(GAP / 2, GAP / 2, -GAP / 2, -GAP / 2)
        view = self.parent()
        overscroll = int(view.property("overscroll") or 0) if isinstance(view, QListView) else 0
        press = self._motion.value("press", post.key, 0.0) if self._motion else 0.0
        painter.save()
        if overscroll:  # rubber-band stretch at the ends of the grid
            painter.translate(0, overscroll)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
            | QPainter.RenderHint.TextAntialiasing
        )
        if alpha < 1.0:
            painter.setOpacity(alpha)
        if place is not None:  # the grid reflowed: drawn on the way from its old place
            dx, dy, scale = place
            center = tile.center()
            painter.translate(center.x() + dx, center.y() + dy)
            painter.scale(scale, scale)
            painter.translate(-center)
        if appear != 1.0:  # a freshly archived post springs into place (may overshoot a hair)
            painter.setOpacity(alpha * min(1.0, max(0.0, appear)))
            scale = 0.9 + 0.1 * appear
            center = tile.center()
            painter.translate(center)
            painter.scale(scale, scale)
            painter.translate(-center)
        if press:  # held down: the tile sinks a little under the pointer
            scale = 1.0 - 0.035 * press
            center = tile.center()
            painter.translate(center)
            painter.scale(scale, scale)
            painter.translate(-center)
        tile.translate(0, -3.0 * hover * (1.0 - press))
        self._paint_shadow(painter, tile, hover)

        shape = QPainterPath()
        shape.addRoundedRect(tile, _RADIUS, _RADIUS)
        painter.fillPath(shape, mix(TOKENS.surface, TOKENS.raised, max(hover, select) * 0.6))

        image_rect = QRectF(tile.left(), tile.top(), tile.width(), tile.height() - CAPTION)
        painter.save()
        image_clip = QPainterPath()
        image_clip.addRoundedRect(image_rect, _RADIUS, _RADIUS)
        bottom_square = QPainterPath()
        bottom_square.addRect(image_rect.adjusted(0, _RADIUS, 0, 0))
        painter.setClipPath(image_clip.united(bottom_square).intersected(shape))
        thumb = self._thumbnail(archived)
        if thumb is not None and self._paint_image(
            painter, post.key, thumb, image_rect, ratio, hover
        ):
            self._paint_spotlight(painter, image_rect, hover, view, overscroll)
            self._paint_badges(painter, archived, image_rect)
        else:
            self._paint_text_face(painter, archived, image_rect)
        painter.restore()

        self._paint_caption(painter, entry, tile, ratio)

        ring = mix(QColor(0, 0, 0, 0), TOKENS.border_strong, hover * 0.8)
        ring = mix(ring, TOKENS.accent, select)
        if ring.alpha():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ring, 1.0 + 1.2 * select))
            painter.drawRoundedRect(tile.adjusted(0.5, 0.5, -0.5, -0.5), _RADIUS, _RADIUS)
        if glow > 0.0:
            self._paint_glow(painter, tile, glow)
        painter.restore()

    def _levels(self, key: str, hovered: bool, selected: bool) -> tuple[float, float, float, float]:
        if self._motion is None:
            return float(hovered), float(selected), 1.0, 0.0
        motion = self._motion
        return (
            motion.follow("hover", key, 1.0 if hovered else 0.0),
            motion.follow("select", key, 1.0 if selected else 0.0),
            motion.value("appear", key, 1.0),
            motion.value("glow", key, 0.0),
        )

    def _thumbnail(self, archived: ArchivedPost) -> Path | None:
        for item in archived.post.media:
            candidate = item.preview_file if item.kind.is_motion else item.file
            if item.kind is MediaKind.GIF and candidate is None:
                candidate = item.file  # animated WebP: its first frame is the thumbnail
            if (path := self._store.file(archived.id, candidate)) is not None:
                return path
        return None

    @staticmethod
    def image_size(width: float, height: float) -> QSize:
        """The cached thumbnail size for an image area (stepped, so resizing reuses it)."""
        step = _SIZE_STEP
        return QSize(max(step, round(width / step) * step), max(step, round(height / step) * step))

    def prefetch(self, archived: ArchivedPost, grid: QSize, ratio: float) -> None:
        """Start decoding a tile's thumbnail before it scrolls into view."""
        path = self._thumbnail(archived)
        if path is not None:
            size = self.image_size(grid.width() - GAP, grid.height() - GAP - CAPTION)
            self._images.request(path, size, ratio, urgent=False)

    def _paint_image(
        self, painter: QPainter, key: str, path: Path, rect: QRectF, ratio: float, hover: float
    ) -> bool:
        size = self.image_size(rect.width(), rect.height())
        pixmap = self._images.peek(path, size, ratio)
        if pixmap is None:
            # Never decode while painting: ask a worker; meanwhile scale the thumbnail decoded
            # for the old tile size if there is one (the grid just reflowed), else a placeholder
            # that fades in later.
            self._images.request(path, size, ratio, urgent=True)
            pixmap = self._images.stand_in(path, ratio)
        if pixmap is None:
            self._waiting.add(key)
            painter.fillRect(rect, QColor(TOKENS.raised))
            return True
        fade = 1.0
        if key in self._waiting and self._motion is not None:
            self._waiting.discard(key)
            self._motion.spring("thumb", key, 0.0, 1.0, SNAPPY)
        if self._motion is not None:
            fade = min(1.0, max(0.0, self._motion.value("thumb", key, 1.0)))
        if fade < 1.0:
            painter.fillRect(rect, QColor(TOKENS.raised))
            painter.setOpacity(painter.opacity() * fade)
        zoom = 1.0 + 0.045 * hover  # hovered images breathe in a little
        target = QRectF(0, 0, rect.width() * zoom, rect.height() * zoom)
        target.moveCenter(rect.center())
        painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
        return True

    def _paint_text_face(self, painter: QPainter, archived: ArchivedPost, rect: QRectF) -> None:
        """Text-only posts show their words where an image would be."""
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0, QColor(TOKENS.raised))
        gradient.setColorAt(1, QColor(TOKENS.accent_soft))
        painter.fillRect(rect, gradient)
        text = " ".join(archived.post.text.split())
        if not text:
            count = len(archived.post.media)
            text = f"{count} attachment{'s' * (count != 1)}" if count else "No text"
        inner = rect.adjusted(18, 18, -18, -18).toRect()
        metrics = QFontMetrics(self._quote_font)
        lines = max(1, inner.height() // metrics.lineSpacing())
        painter.setFont(self._quote_font)
        painter.setPen(QColor(TOKENS.text))
        _draw_wrapped(painter, self._quote_font, text, inner, lines)

    def _paint_badges(self, painter: QPainter, archived: ArchivedPost, rect: QRectF) -> None:
        media = archived.post.media
        motion = next((m for m in media if m.kind.is_motion), None)
        left = rect.left() + 10
        top = rect.top() + 10
        if motion is not None:
            label = "GIF" if motion.kind is MediaKind.GIF else (duration(motion.duration_ms) or "")
            left = self._pill(painter, left, top, label, play=motion.kind is MediaKind.VIDEO) + 6
        if len(media) > 1:
            self._pill(painter, left, top, f"1/{len(media)}")

    def _pill(
        self, painter: QPainter, left: float, top: float, label: str, play: bool = False
    ) -> float:
        metrics = QFontMetrics(self._badge_font)
        icon_width = 14 if play else 0
        width = metrics.horizontalAdvance(label) + 14 + icon_width
        pill = QRectF(left, top, width, 20)
        path = QPainterPath()
        path.addRoundedRect(pill, 10, 10)
        painter.fillPath(path, QColor(13, 11, 16, 190))
        if play:
            painter.drawPixmap(
                round(pill.left() + 6), round(pill.top() + 4), icons.pixmap("play", TOKENS.text, 12)
            )
        painter.setFont(self._badge_font)
        painter.setPen(QColor(TOKENS.text))
        painter.drawText(
            pill.adjusted(icon_width + 1, 0, 0, 0), Qt.AlignmentFlag.AlignCenter, label
        )
        return pill.right()

    def _paint_caption(
        self, painter: QPainter, entry: LibraryEntry, tile: QRectF, ratio: float
    ) -> None:
        post = entry.archived.post
        strip = QRectF(tile.left(), tile.bottom() - CAPTION, tile.width(), CAPTION)
        left = strip.left() + 12
        avatar = self._images.avatar(
            self._store.file(post.key, post.author.avatar_file), post.author.name, _AVATAR, ratio
        )
        painter.drawPixmap(QPointF(left, strip.center().y() - _AVATAR / 2), avatar)
        text_left = left + _AVATAR + 9
        right = strip.right() - 12

        if entry.favorite:
            pop = self._motion.value("pop", post.key, 1.0) if self._motion else 1.0
            size = 15 * max(pop, 0.05)
            star = QRectF(right - 15 + (15 - size) / 2, strip.center().y() - size / 2, size, size)
            glyph = icons.pixmap("star_filled", TOKENS.favorite, 15)
            # The glyph is rendered at 2x: draw all of it, not its top-left 15 device pixels.
            painter.drawPixmap(star, glyph, QRectF(glyph.rect()))
            right -= 21

        painter.setFont(self._meta_font)
        meta_metrics = QFontMetrics(self._meta_font)
        date = short_date(post.created_at)
        date_width = meta_metrics.horizontalAdvance(date)
        if right - text_left > date_width + 60:
            painter.setPen(QColor(TOKENS.faint))
            painter.drawText(
                QRectF(right - date_width, strip.top(), date_width, CAPTION / 2 + 6),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                date,
            )
            name_right = right - date_width - 8
        else:
            name_right = right

        name_metrics = QFontMetrics(self._name_font)
        painter.setFont(self._name_font)
        painter.setPen(QColor(TOKENS.text))
        name = name_metrics.elidedText(
            post.author.name, Qt.TextElideMode.ElideRight, int(max(0, name_right - text_left))
        )
        painter.drawText(
            QRectF(text_left, strip.top(), name_right - text_left, CAPTION / 2 + 6),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
            name,
        )
        painter.setFont(self._handle_font)
        painter.setPen(QColor(TOKENS.muted))
        handle = QFontMetrics(self._handle_font).elidedText(
            f"@{post.author.handle}", Qt.TextElideMode.ElideRight, int(max(0, right - text_left))
        )
        painter.drawText(
            QRectF(text_left, strip.center().y() + 4, right - text_left, CAPTION / 2 - 4),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            handle,
        )

    @staticmethod
    def _paint_spotlight(
        painter: QPainter, rect: QRectF, hover: float, view: object, overscroll: int
    ) -> None:
        """A soft light that follows the pointer across the hovered image."""
        if hover <= 0.02 or not isinstance(view, QListView):
            return
        pointer = view.property("pointer")
        if not isinstance(pointer, QPointF):
            return
        spot = QPointF(pointer.x(), pointer.y() - overscroll)
        if not rect.adjusted(-40, -40, 40, 40).contains(spot):
            return
        glow = QRadialGradient(spot, rect.width() * 0.75)
        glow.setColorAt(0.0, QColor(255, 236, 214, round(46 * hover)))
        glow.setColorAt(1.0, QColor(255, 236, 214, 0))
        painter.fillRect(rect, glow)

    @staticmethod
    def _paint_shadow(painter: QPainter, tile: QRectF, strength: float) -> None:
        if strength <= 0.01:
            return
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, alpha in ((12.0, 16), (7.0, 24), (3.0, 36)):
            painter.setBrush(QColor(0, 0, 0, round(alpha * strength)))
            painter.drawRoundedRect(
                tile.adjusted(-spread / 3, spread * 0.5, spread / 3, spread),
                _RADIUS + 2,
                _RADIUS + 2,
            )
        painter.restore()

    @staticmethod
    def _paint_glow(painter: QPainter, tile: QRectF, strength: float) -> None:
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        accent = QColor(TOKENS.accent)
        for grow, alpha in ((4.0, 45), (2.0, 100), (0.0, 230)):
            accent.setAlpha(round(alpha * strength))
            painter.setPen(QPen(accent, 1.8))
            painter.drawRoundedRect(
                tile.adjusted(-grow, -grow, grow, grow), _RADIUS + grow, _RADIUS + grow
            )
        painter.restore()


def _draw_wrapped(painter: QPainter, font: QFont, text: str, rect: QRect, lines: int) -> None:
    metrics = QFontMetrics(font)
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    spans: list[tuple[int, int]] = []
    while len(spans) < lines:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(rect.width())
        spans.append((line.textStart(), line.textLength()))
    layout.endLayout()
    for row, (start, length) in enumerate(spans):
        segment = text[start : start + length]
        if row == len(spans) - 1 and start + length < len(text):
            segment = metrics.elidedText(text[start:], Qt.TextElideMode.ElideRight, rect.width())
        y = rect.top() + row * metrics.lineSpacing() + metrics.ascent()
        painter.drawText(QPointF(rect.left(), y), segment.rstrip())
