# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Cached image display. Decoding itself happens in a parser worker (yamori.isolation).

The worker sends back raw pixels; they are only used after their dimensions and byte count
check out, so the app itself never runs an image decoder on downloaded files.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, TypeGuard

from PySide6.QtCore import QObject, QRectF, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QImageReader,
    QPainter,
    QPainterPath,
    QPixmap,
)

from yamori.isolation.contract import IsolationError, Parser, TaskFailedError
from yamori.ui.theme import TOKENS

log = logging.getLogger(__name__)

_DECODE_LIMIT_MB: Final = 256
_MAX_FILE_BYTES: Final = 64 << 20
_MAX_SIDE: Final = 16384
_MAX_FRAMES: Final = 2000
_DECODE_TIMEOUT_S: Final = 15.0
_FRAMES_TIMEOUT_S: Final = 60.0
_PIXEL_FORMAT: Final = QImage.Format.Format_ARGB32_Premultiplied
_AVATAR_COLORS: Final = (
    "#c9895a",
    "#9b7fd1",
    "#d4729b",
    "#5fae94",
    "#c9a246",
    "#5b9bb5",
    "#c86b6b",
)

_decoder: Parser | None = None


@dataclass(frozen=True, slots=True)
class Frames:
    """A decoded animation: frames of one size, and how long each one shows, in ms."""

    images: tuple[QImage, ...]
    delays: tuple[int, ...]


def configure_image_decoding(decoder: Parser) -> None:
    """Send image decoding to `decoder`, and cap the memory of the app's own icons."""
    global _decoder  # set once at start-up, read from any thread
    _decoder = decoder
    QImageReader.setAllocationLimit(_DECODE_LIMIT_MB)


def decode(path: Path, max_side: int) -> QImage | None:
    """`path` scaled down so its longer side is at most `max_side`."""
    reply = _decode(path, "image.decode", {"max_side": max_side}, _DECODE_TIMEOUT_S)
    if reply is None:
        return None
    return _image(reply[0], reply[1], max_side, max_side)


def decode_covering(path: Path, target: QSize) -> QImage | None:
    """Decode `path` at (about) the smallest size that still covers `target`."""
    if target.isEmpty():
        return None
    args = {"width": target.width(), "height": target.height()}
    reply = _decode(path, "image.cover", args, _DECODE_TIMEOUT_S)
    if reply is None:
        return None
    return _image(reply[0], reply[1], _MAX_SIDE, _MAX_SIDE)


def decode_frames(path: Path, max_side: int, budget: int) -> Frames | None:
    """Every frame of an animated image, scaled to fit `max_side` and `budget` bytes."""
    args = {"max_side": max_side, "budget": budget}
    reply = _decode(path, "image.frames", args, _FRAMES_TIMEOUT_S)
    if reply is None:
        return None
    meta, data = reply
    width, height, delays = meta.get("width"), meta.get("height"), meta.get("delays")
    if (
        not _dimension(width, max_side)
        or not _dimension(height, max_side)
        or not isinstance(delays, list)
        or not 1 <= len(delays) <= _MAX_FRAMES
        or not all(_is_int(delay) for delay in delays)
        or len(data) != len(delays) * width * height * 4
        or len(data) > budget
    ):
        log.warning("Ignoring a malformed animation from the parser process")
        return None
    frame_bytes = width * height * 4
    images = tuple(
        _wrap(data[start : start + frame_bytes], width, height)
        for start in range(0, len(data), frame_bytes)
    )
    # Like browsers: a delay of 10 ms or less means "as fast as possible", shown as 100 ms.
    return Frames(images, tuple(100 if d <= 10 else min(d, 10_000) for d in delays))


def _decode(
    path: Path, task: str, args: Mapping[str, Any], timeout: float
) -> tuple[Mapping[str, Any], bytes] | None:
    if _decoder is None:
        raise RuntimeError("configure_image_decoding() was not called")
    try:
        with path.open("rb") as handle:
            data = handle.read(_MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(data) > _MAX_FILE_BYTES:
        return None
    try:
        reply = _decoder.run(task, data, args=args, timeout=timeout)
    except TaskFailedError:
        return None  # not a readable image: shown as missing
    except IsolationError as exc:
        log.warning("Could not decode %s: %s", path.name, exc)
        return None
    return reply.meta, reply.payload


def _image(meta: Mapping[str, Any], data: bytes, max_width: int, max_height: int) -> QImage | None:
    width, height = meta.get("width"), meta.get("height")
    if (
        not _dimension(width, max_width)
        or not _dimension(height, max_height)
        or len(data) != width * height * 4
        or len(data) > _DECODE_LIMIT_MB << 20
    ):
        log.warning("Ignoring a malformed image from the parser process")
        return None
    return _wrap(data, width, height)


def _wrap(data: bytes, width: int, height: int) -> QImage:
    # QImage would only borrow the buffer; copy() gives it pixels of its own.
    return QImage(data, width, height, width * 4, _PIXEL_FORMAT).copy()


def _dimension(value: object, limit: int) -> TypeGuard[int]:
    return _is_int(value) and 1 <= value <= limit


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def stepped(size: QSize, step: int = 16) -> QSize:
    """Round `size` up to a multiple of `step`, so resizing reuses cached pixmaps."""
    return QSize(
        max(step, -(-size.width() // step) * step), max(step, -(-size.height() // step) * step)
    )


def _cover_key(path: Path, size: QSize, ratio: float, radius: float) -> tuple[object, ...]:
    return ("cover", str(path), size.width(), size.height(), ratio, radius)


def _image_of(key: tuple[object, ...]) -> tuple[object, ...]:
    """A cover key without its size: ("cover", path, ratio, radius)."""
    return (key[0], key[1], key[4], key[5])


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
        self._latest: dict[tuple[object, ...], tuple[object, ...]] = {}  # newest cover per image

    def _get(self, key: tuple[object, ...]) -> QPixmap | None:
        found = self._entries.get(key)
        if found is not None:
            self._entries.move_to_end(key)
        return found

    def _put(self, key: tuple[object, ...], value: QPixmap) -> QPixmap:
        cost = value.width() * value.height() * 4
        self._entries[key] = value
        self._used += cost
        if key[0] == "cover":
            self._latest[_image_of(key)] = key
        while self._used > self._budget and len(self._entries) > 1:
            old, evicted = self._entries.popitem(last=False)
            self._used -= evicted.width() * evicted.height() * 4
            if old[0] == "cover" and self._latest.get(_image_of(old)) == old:
                del self._latest[_image_of(old)]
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

    def stand_in(self, path: Path, ratio: float, radius: float = 0) -> QPixmap | None:
        """The newest cached cover of `path` at any size, to scale while the right one decodes."""
        key = self._latest.get(("cover", str(path), ratio, radius))
        return self._entries.get(key) if key is not None else None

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
        self._latest.clear()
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
