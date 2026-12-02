# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from tests.conftest import InProcessParser
from yamori.ui.heap import HeapTrimmer
from yamori.ui.images import ImageCache, configure_image_decoding, decode_covering, stepped


@pytest.fixture(autouse=True)
def _decode_in_process() -> None:
    configure_image_decoding(InProcessParser())


@pytest.fixture(scope="module")
def app() -> QApplication:
    instance = QApplication.instance() or QApplication([])
    assert isinstance(instance, QApplication)
    return instance


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    image = QImage(2400, 1600, QImage.Format.Format_RGB32)
    image.fill(QColor("#884422"))
    path = tmp_path / "photo.jpg"
    assert image.save(str(path))  # format from the .jpg suffix
    return path


def test_decodes_just_large_enough_to_cover(photo: Path) -> None:
    image = decode_covering(photo, QSize(240, 280))
    assert image is not None
    assert image.width() >= 240
    assert image.height() >= 280
    assert image.width() < 2400  # never the full-size original


def test_cover_keeps_only_display_sized_pixmaps(app: QApplication, photo: Path) -> None:
    cache = ImageCache()
    pixmap = cache.cover(photo, QSize(200, 240), 1.0)
    assert pixmap is not None
    assert (pixmap.width(), pixmap.height()) == (200, 240)
    assert cache._used == 200 * 240 * 4  # nothing else cached alongside it


def test_stepped_rounds_up() -> None:
    assert stepped(QSize(201, 17)) == QSize(208, 32)
    assert stepped(QSize(0, 0)) == QSize(16, 16)


def test_heap_trimmer_runs(app: QApplication) -> None:
    trimmer = HeapTrimmer()
    trimmer.trim()  # must be harmless whether or not glibc is present


def test_thumbnails_decode_off_the_gui_thread(app: QApplication, photo: Path) -> None:
    import time

    from PySide6.QtCore import QCoreApplication

    cache = ImageCache()
    size = QSize(200, 240)
    ready: list[bool] = []
    cache.loader.ready.connect(lambda: ready.append(True))

    assert cache.peek(photo, size, 1.0) is None  # peeking never decodes
    cache.request(photo, size, 1.0)
    cache.request(photo, size, 1.0)  # asking twice decodes once
    deadline = time.monotonic() + 5
    while not ready and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)

    assert ready == [True]
    pixmap = cache.peek(photo, size, 1.0)
    assert pixmap is not None
    assert (pixmap.width(), pixmap.height()) == (200, 240)
    cache.loader.shutdown()
