# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Bounded, cached image decoding for local (already validated) files."""

from __future__ import annotations

import math
from collections import OrderedDict
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject, QRectF, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QImageIOHandler,
    QImageReader,
    QPainter,
    QPainterPath,
    QPixmap,
)

from yamori.ui.theme import TOKENS

_DECODE_LIMIT_MB: Final = 256
_AVATAR_COLORS: Final = (
    "#c9895a",
    "#9b7fd1",
    "#d4729b",
    "#5fae94",
    "#c9a246",
    "#5b9bb5",
    "#c86b6b",
)


def configure_image_decoding() -> None:
    """Cap the memory a single image may claim, so a decompression bomb fails instead."""
    QImageReader.setAllocationLimit(_DECODE_LIMIT_MB)


def decode(path: Path, max_side: int) -> QImage | None:
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and max(size.width(), size.height()) > max_side:
        reader.setScaledSize(size.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    return None if image.isNull() else image


def decode_covering(path: Path, target: QSize) -> QImage | None:
    """Decode `path` at (about) the smallest size that still covers `target`.

    The reader scales while decoding (JPEG decodes straight to a fraction of its size), so a
    4000 px photo shown as a 240 px tile never exists in memory at full size.
    """
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and not size.isEmpty() and not target.isEmpty():
        if reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90:
            size.transpose()
        scale = max(target.width() / size.width(), target.height() / size.height())
        if scale < 1.0:
            scaled = QSize(
                max(1, math.ceil(size.width() * scale)), max(1, math.ceil(size.height() * scale))
            )
            if reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90:
                scaled.transpose()
            reader.setScaledSize(scaled)
    image = reader.read()
    return None if image.isNull() else image


def stepped(size: QSize, step: int = 16) -> QSize:
    """Round `size` up to a multiple of `step`, so resizing reuses cached pixmaps."""
    return QSize(
        max(step, -(-size.width() // step) * step), max(step, -(-size.height() // step) * step)
    )


def _cover_key(path: Path, size: QSize, ratio: float, radius: float) -> tuple[object, ...]:
    return ("cover", str(path), size.width(), size.height(), ratio, radius)


def render_cover(path: Path, size: QSize, ratio: float, radius: float = 0) -> QImage | None:
    """Decode and crop `path` to fill `size`. Uses only QImage, so it is thread-safe."""
    if size.isEmpty():
        return None
    target = QSize(round(size.width() * ratio), round(size.height() * ratio))
    source = decode_covering(path, target)
    if source is None:
        return None
    scaled = source.scaled(
        target,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    canvas = QImage(target, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHints(
        QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
    )
    if radius:
        clip = QPainterPath()
        clip.addRoundedRect(
            QRectF(0, 0, target.width(), target.height()), radius * ratio, radius * ratio
        )
        painter.setClipPath(clip)
    painter.drawImage(
        (target.width() - scaled.width()) // 2, (target.height() - scaled.height()) // 2, scaled
    )
    painter.end()
    canvas.setDevicePixelRatio(ratio)
    return canvas


class _DecodeSignals(QObject):
    done = Signal(object, object)  # key, QImage | None


class _DecodeJob(QRunnable):
    def __init__(
        self,
        key: tuple[object, ...],
        path: Path,
        size: QSize,
        ratio: float,
        radius: float,
        signals: _DecodeSignals,
    ) -> None:
        super().__init__()
        self._args = (path, size, ratio, radius)
        self._key = key
        self._signals = signals

    def run(self) -> None:
        try:
            image = render_cover(*self._args)
        except Exception:  # a broken file must not take the worker down
            image = None
        self._signals.done.emit(self._key, image)


class ThumbnailLoader(QObject):
    """Decodes thumbnails on worker threads so scrolling never waits for disk or JPEG.

    Tiles on screen are urgent and jump the queue; prefetches for the next screen go
    behind them. Each image is decoded once, however often it is asked for.
    """

    ready = Signal()

    _MAX_PENDING: Final = 96

    def __init__(self, cache: ImageCache) -> None:
        super().__init__()
        self._cache = cache
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._pending: set[tuple[object, ...]] = set()
        self._signals = _DecodeSignals(self)
        self._signals.done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)

    def request(
        self,
        key: tuple[object, ...],
        path: Path,
        size: QSize,
        ratio: float,
        radius: float,
        *,
        urgent: bool,
    ) -> None:
        if key in self._pending or (not urgent and len(self._pending) >= self._MAX_PENDING):
            return
        self._pending.add(key)
        job = _DecodeJob(key, path, size, ratio, radius, self._signals)
        self._pool.start(job, 10 if urgent else 0)

    def _on_done(self, key: tuple[object, ...], image: QImage | None) -> None:
        self._pending.discard(key)
        if image is not None:
            self._cache._adopt(key, image)
            self.ready.emit()

    def shutdown(self) -> None:
        self._pool.clear()
        self._pool.waitForDone(2000)


class ImageCache:
    """LRU cache of display-ready pixmaps (thumbnails, avatars). GUI thread only.

    Only finished, display-sized pixmaps are kept, never full-size originals: those were
    most of the app's memory use.
    """

    def __init__(self, budget_bytes: int = 64 << 20) -> None:
        self.loader = ThumbnailLoader(self)
        self._budget = budget_bytes
        self._used = 0
        self._entries: OrderedDict[tuple[object, ...], QPixmap] = OrderedDict()

    def _get(self, key: tuple[object, ...]) -> QPixmap | None:
        found = self._entries.get(key)
        if found is not None:
            self._entries.move_to_end(key)
        return found

    def _put(self, key: tuple[object, ...], value: QPixmap) -> QPixmap:
        cost = value.width() * value.height() * 4
        self._entries[key] = value
        self._used += cost
        while self._used > self._budget and len(self._entries) > 1:
            _, evicted = self._entries.popitem(last=False)
            self._used -= evicted.width() * evicted.height() * 4
        return value

    def cover(self, path: Path, size: QSize, ratio: float, radius: float = 0) -> QPixmap | None:
        """Image scaled to fill `size` (center-cropped), decoded now if not cached.

        Fine for a handful of images (the post view). Grids should use `peek` + `request`
        so decoding never blocks a frame.
        """
        key = _cover_key(path, size, ratio, radius)
        if (hit := self._get(key)) is not None:
            return hit
        image = render_cover(path, size, ratio, radius)
        return self._put(key, QPixmap.fromImage(image)) if image is not None else None

    def peek(self, path: Path, size: QSize, ratio: float, radius: float = 0) -> QPixmap | None:
        """The cached cover, or None without decoding anything."""
        return self._get(_cover_key(path, size, ratio, radius))

    def request(
        self, path: Path, size: QSize, ratio: float, radius: float = 0, *, urgent: bool = True
    ) -> None:
        """Decode a cover on a worker thread; `ready` fires once it is in the cache."""
        key = _cover_key(path, size, ratio, radius)
        if self._get(key) is None:
            self.loader.request(key, path, size, ratio, radius, urgent=urgent)

    def _adopt(self, key: tuple[object, ...], image: QImage) -> None:
        # Back on the GUI thread: only here may a QPixmap be made.
        self._put(key, QPixmap.fromImage(image))

    def clear(self) -> None:
        self._entries.clear()
        self._used = 0

    def avatar(self, path: Path | None, name: str, diameter: int, ratio: float) -> QPixmap:
        key = ("avatar", str(path), name, diameter, ratio)
        if (hit := self._get(key)) is not None:
            return hit
        edge = round(diameter * ratio)
        canvas = QPixmap(edge, edge)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        clip = QPainterPath()
        clip.addEllipse(QRectF(0, 0, edge, edge))
        painter.setClipPath(clip)
        source = decode_covering(path, QSize(edge, edge)) if path else None
        if source is not None:
            scaled = source.scaled(
                edge,
                edge,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawImage((edge - scaled.width()) // 2, (edge - scaled.height()) // 2, scaled)
        else:
            _paint_initials(painter, edge, name)
        painter.end()
        canvas.setDevicePixelRatio(ratio)
        return self._put(key, canvas)


def _paint_initials(painter: QPainter, edge: int, name: str) -> None:
    color = _AVATAR_COLORS[sum(map(ord, name)) % len(_AVATAR_COLORS)]
    painter.fillRect(0, 0, edge, edge, QColor(color).darker(160))
    font = QFont()
    font.setPixelSize(max(8, edge * 2 // 5))
    font.setWeight(QFont.Weight.Bold)
    painter.setFont(font)
    painter.setPen(QColor(TOKENS.text))
    initials = "".join(part[:1] for part in name.split()[:2]).upper() or "?"
    painter.drawText(QRectF(0, 0, edge, edge), Qt.AlignmentFlag.AlignCenter, initials)
