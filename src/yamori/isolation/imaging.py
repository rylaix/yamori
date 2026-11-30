# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Image decoding, as done inside a parser worker.

Only the four formats Yamori stores are decoded (JPEG, PNG, GIF, WebP), each by its own
decoder, picked from the file's magic bytes: Qt's other image plugins (TIFF, SVG, PDF, ...)
never see the data. Results go back as raw premultiplied ARGB32 pixels.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
from PySide6.QtGui import QImage, QImageIOHandler, QImageReader

from yamori.isolation.contract import TaskFailedError
from yamori.storage.media_store import sniff_format

ALLOCATION_LIMIT_MB: Final = 256
MAX_SIDE: Final = 16384
MAX_FRAMES: Final = 2000
PIXEL_FORMAT: Final = QImage.Format.Format_ARGB32_Premultiplied
_DECODERS: Final = {"jpg": b"jpeg", "png": b"png", "gif": b"gif", "webp": b"webp"}

Pixels = tuple[dict[str, Any], bytes]


def configure() -> None:
    QImageReader.setAllocationLimit(ALLOCATION_LIMIT_MB)


def decode(args: Mapping[str, Any], data: bytes) -> Pixels:
    """The image, scaled down so its longer side is at most `max_side`."""
    max_side = _int_arg(args, "max_side", MAX_SIDE)
    reader, _buffer = _reader(data)
    size = reader.size()
    if size.isValid() and max(size.width(), size.height()) > max_side:
        reader.setScaledSize(size.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio))
    return _pixels(_read(reader))


def cover(args: Mapping[str, Any], data: bytes) -> Pixels:
    """The image at (about) the smallest size that still covers `width` x `height`.

    The reader scales while decoding (JPEG decodes straight to a fraction of its size), so a
    4000 px photo shown as a 240 px tile never exists in memory at full size.
    """
    target = QSize(_int_arg(args, "width", MAX_SIDE), _int_arg(args, "height", MAX_SIDE))
    reader, _buffer = _reader(data)
    size = reader.size()
    rotated = bool(reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90)
    if size.isValid() and not size.isEmpty():
        if rotated:
            size.transpose()
        scale = max(target.width() / size.width(), target.height() / size.height())
        if scale < 1.0:
            scaled = QSize(
                max(1, math.ceil(size.width() * scale)), max(1, math.ceil(size.height() * scale))
            )
            if rotated:
                scaled.transpose()
            reader.setScaledSize(scaled)
    return _pixels(_read(reader))


def frames(args: Mapping[str, Any], data: bytes) -> Pixels:
    """Every frame of an animation, all of one size, within `budget` bytes in total."""
    max_side = _int_arg(args, "max_side", MAX_SIDE)
    budget = _int_arg(args, "budget", 1 << 30)
    reader, _buffer = _reader(data)
    size = reader.size()
    if size.isValid() and not size.isEmpty():
        target = size
        if max(size.width(), size.height()) > max_side:
            target = size.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio)
        count = reader.imageCount()
        if count > 0:  # shrink further if every frame at this size would not fit the budget
            fit = math.sqrt(budget / (count * 4 * target.width() * target.height()))
            if fit < 1.0:
                target = QSize(
                    max(1, math.floor(target.width() * fit)),
                    max(1, math.floor(target.height() * fit)),
                )
        if target != size:
            reader.setScaledSize(target)

    chunks: list[bytes] = []
    delays: list[int] = []
    first: QSize | None = None
    used = 0
    while len(chunks) < MAX_FRAMES:
        image = reader.read()
        if image.isNull():
            break
        if first is None:
            first = image.size()
        elif image.size() != first:
            image = image.scaled(first)
        _, chunk = _pixels(image)
        if used + len(chunk) > budget:
            break
        used += len(chunk)
        chunks.append(chunk)
        delays.append(reader.nextImageDelay())
    if first is None:
        raise TaskFailedError("image", reader.errorString() or "not a readable animation")
    return {"width": first.width(), "height": first.height(), "delays": delays}, b"".join(chunks)


def _reader(data: bytes) -> tuple[QImageReader, QBuffer]:
    sniffed = sniff_format(data[:16])
    if sniffed is None or sniffed.extension not in _DECODERS:
        raise TaskFailedError("image", "not a JPEG, PNG, GIF or WebP image")
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer, QByteArray(_DECODERS[sniffed.extension]))
    reader.setDecideFormatFromContent(False)
    reader.setAutoTransform(True)
    return reader, buffer  # the reader does not own the buffer: keep both alive


def _read(reader: QImageReader) -> QImage:
    image = reader.read()
    if image.isNull():
        raise TaskFailedError("image", reader.errorString() or "the image could not be decoded")
    return image


def _pixels(image: QImage) -> Pixels:
    converted = image.convertToFormat(PIXEL_FORMAT)
    width, height = converted.width(), converted.height()
    if converted.bytesPerLine() != width * 4:
        raise TaskFailedError("image", "unexpected row layout")
    data = bytes(converted.constBits())[: width * height * 4]
    return {"width": width, "height": height}, data


def _int_arg(args: Mapping[str, Any], name: str, limit: int) -> int:
    value = args.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= limit:
        raise TaskFailedError("arguments", f"{name} must be an integer from 1 to {limit}")
    return value
