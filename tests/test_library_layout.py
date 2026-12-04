# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The library page: its layout settles after a resize, and pasting links works from it."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from yamori.domain.models import ArchivedPost, Author, Post
from yamori.storage.media_store import MediaStore
from yamori.storage.repository import LibraryEntry
from yamori.ui.images import ImageCache
from yamori.ui.pages.library import LibraryPage


@pytest.fixture(scope="module")
def app() -> QApplication:
    instance = QApplication.instance() or QApplication([])
    assert isinstance(instance, QApplication)
    return instance


class _ResizeCounter(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.count = 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize:
            self.count += 1
        return False


def _entries(count: int) -> list[LibraryEntry]:
    author = Author(id="1", handle="someone", name="Someone")
    return [
        LibraryEntry(
            ArchivedPost(
                post=Post(
                    id=str(1000 + i),
                    author=author,
                    text="A post",
                    created_at=datetime(2025, 1, 1, tzinfo=UTC),
                ),
                archived_at=datetime(2025, 1, 2, tzinfo=UTC),
                provider="test",
            )
        )
        for i in range(count)
    ]


def _pump(app: QApplication, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)


@pytest.fixture
def page(app: QApplication, tmp_path: Path) -> Iterator[LibraryPage]:
    widget = LibraryPage(MediaStore(tmp_path / "posts", cast(Any, None)), ImageCache())
    widget.show()
    yield widget
    widget.close()
    widget.deleteLater()
    _pump(app, 0.01)


@pytest.mark.parametrize("posts", [4, 12])
def test_grid_settles_after_a_resize(app: QApplication, page: LibraryPage, posts: int) -> None:
    page.set_entries(_entries(posts))
    counter = _ResizeCounter()
    page._list.viewport().installEventFilter(counter)
    page._detail.installEventFilter(counter)
    unsettled = []
    for width in range(1320, 860, -20):
        page.resize(width, 960)
        _pump(app, 0.02)
        counter.count = 0
        _pump(app, 0.08)
        if counter.count:
            unsettled.append(width)
    assert unsettled == []


def test_minimum_width_does_not_follow_the_layout(app: QApplication, page: LibraryPage) -> None:
    page.set_entries(_entries(4))
    widths = set()
    for width in (1400, 1200, 900, 600):
        page.resize(width, 900)
        _pump(app, 0.03)
        widths.add(page.minimumWidth())
    assert widths == {LibraryPage.MINIMUM_WIDTH}


def test_layout_switch_needs_extra_room_to_switch_back(
    app: QApplication, page: LibraryPage
) -> None:
    page.resize(LibraryPage.NARROW - 10, 900)
    _pump(app, 0.03)
    assert page._layout_mode == "narrow"
    page.resize(LibraryPage.NARROW + 10, 900)
    _pump(app, 0.03)
    assert page._layout_mode == "narrow"
    page.resize(LibraryPage.NARROW + LibraryPage.HYSTERESIS, 900)
    _pump(app, 0.03)
    assert page._layout_mode == "medium"
    page.resize(LibraryPage.NARROW + 10, 900)
    _pump(app, 0.03)
    assert page._layout_mode == "medium"


def test_pasting_links_into_search_adds_them(app: QApplication, page: LibraryPage) -> None:

    pasted: list[None] = []
    page.paste_requested.connect(lambda: pasted.append(None))
    page._search.setFocus()
    QApplication.clipboard().setText("look https://x.com/someone/status/1234567890 here")
    QTest.keyClick(page._search, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert pasted == [None]
    assert page._search.text() == ""


def test_pasting_plain_text_into_search_still_searches(
    app: QApplication, page: LibraryPage
) -> None:

    pasted: list[None] = []
    page.paste_requested.connect(lambda: pasted.append(None))
    page._search.setFocus()
    QApplication.clipboard().setText("sunset")
    QTest.keyClick(page._search, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert pasted == []
    assert page._search.text() == "sunset"
