# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Copying archived media to the clipboard, so it can be pasted into a chat or a folder."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from PySide6.QtCore import QMimeData, QUrl
from PySide6.QtGui import QGuiApplication, QImage

from yamori.domain.models import MediaKind
from yamori.ui.images import decode
from yamori.ui.post_view import ViewerItem

_IMAGE_MAX_SIDE: Final = 8192


def media_mime(items: Sequence[ViewerItem], image: QImage | None = None) -> QMimeData:
    """The files as a file manager copies them, plus the picture itself when there is one.

    Chats and browsers take the picture; file managers and most chat apps also accept the
    file list, which keeps videos and animated GIFs intact.
    """
    data = QMimeData()
    urls = [QUrl.fromLocalFile(str(item.path)) for item in items]
    data.setUrls(urls)
    listing = "\n".join(["copy", *(url.toString() for url in urls)])
    data.setData("x-special/gnome-copied-files", listing.encode())
    if image is not None and not image.isNull():
        data.setImageData(image)
    return data


def copy_media(items: Sequence[ViewerItem]) -> str:
    """Put `items` on the clipboard and return a short line saying what was copied."""
    if not items:
        return "Nothing to copy: the files are not downloaded."
    image = None
    if len(items) == 1 and items[0].kind is MediaKind.PHOTO:
        image = decode(items[0].path, _IMAGE_MAX_SIDE)
    QGuiApplication.clipboard().setMimeData(media_mime(items, image))
    if len(items) > 1:
        return f"{len(items)} files copied."
    kind = items[0].kind
    if kind is MediaKind.PHOTO:
        return "Image copied."
    return "Video copied." if kind is MediaKind.VIDEO else "GIF copied."
