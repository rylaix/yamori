# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.conftest import InProcessParser
from yamori.domain.links import PostLink, pin_link
from yamori.providers.pinterest import PinterestProvider
from yamori.services.archiver import Archiver
from yamori.storage.media_store import MediaStore
from yamori.storage.repository import LinkState, Repository

_JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64
_MP4 = b"\0\0\0\x20ftypisom" + b"\0" * 64


class StubHttp:
    """Serves one pin page and fake media; records which hosts each request allowed."""

    def __init__(self, page: bytes) -> None:
        self.page = page
        self.downloads: list[str] = []

    def get_bytes(self, url: str, **_: Any) -> bytes:
        return self.page

    def download(self, url: str, target: Path, *, allowed_hosts: frozenset[str], **_: Any) -> None:
        assert url.split("/")[2] in allowed_hosts
        self.downloads.append(url)
        target.write_bytes(_MP4 if url.endswith(".mp4") else _JPEG)


class _NoX:
    name = "none"

    def fetch(self, post_id: str, handle: str | None = None) -> Any:
        raise AssertionError("pins must not go to the X providers")


def _archiver(tmp_path: Path, page: bytes) -> tuple[Archiver, Repository, MediaStore, StubHttp]:
    http = StubHttp(page)
    repository = Repository(tmp_path / "db.sqlite3")
    store = MediaStore(tmp_path / "posts", http)  # type: ignore[arg-type]
    archiver = Archiver(
        provider=_NoX(),
        store=store,
        repository=repository,
        max_media_bytes=1 << 20,
        pinterest=PinterestProvider(http, InProcessParser()),  # type: ignore[arg-type]
    )
    return archiver, repository, store, http


def test_archives_a_video_pin(tmp_path: Path, fixtures: Path) -> None:
    page = (fixtures / "pinterest_video_pin.html").read_bytes()
    archiver, repository, store, http = _archiver(tmp_path, page)
    link = pin_link("435230751514742748")
    repository.enqueue([link], "test")

    outcome = archiver.archive(link)

    assert outcome.state is LinkState.ARCHIVED
    assert outcome.archived is not None
    assert outcome.archived.id == "p435230751514742748"
    (video,) = outcome.archived.post.media
    assert video.file is not None
    assert video.preview_file is not None
    assert store.file("p435230751514742748", video.file) is not None
    assert any(url.endswith("_720w.mp4") for url in http.downloads)
    assert repository.post("p435230751514742748") is not None


def test_short_link_is_stored_under_the_pin(tmp_path: Path, fixtures: Path) -> None:
    archiver, repository, _, _ = _archiver(tmp_path, (fixtures / "pinterest_pin.html").read_bytes())
    short = PostLink("sAbCd12")
    repository.enqueue([short], "test")

    outcome = archiver.archive(short)

    assert outcome.state is LinkState.ARCHIVED
    assert outcome.archived is not None
    assert outcome.archived.id == "p424605071146468183"
    assert repository.post("p424605071146468183") is not None
    states = {record.post_id: record.state for record in repository.links()}
    assert states == {"sAbCd12": LinkState.ARCHIVED, "p424605071146468183": LinkState.ARCHIVED}


def test_short_link_does_not_bring_back_a_deleted_pin(tmp_path: Path, fixtures: Path) -> None:
    archiver, repository, _, _ = _archiver(tmp_path, (fixtures / "pinterest_pin.html").read_bytes())
    pin = pin_link("424605071146468183")
    repository.enqueue([pin], "test")
    assert archiver.archive(pin).state is LinkState.ARCHIVED
    repository.delete_post(pin.post_id)

    short = PostLink("sAbCd12")
    repository.enqueue([short], "test")
    outcome = archiver.archive(short)

    assert outcome.state is LinkState.DISMISSED
    assert repository.post(pin.post_id) is None


def test_page_from_the_window_is_used_once(tmp_path: Path, fixtures: Path) -> None:
    archiver, repository, _, _ = _archiver(tmp_path, b"<html>signed out</html>")
    link = pin_link("424605071146468183")
    repository.enqueue([link], "test")
    archiver.supply_page(link.post_id, (fixtures / "pinterest_pin.html").read_bytes())

    outcome = archiver.archive(link)

    assert outcome.state is LinkState.ARCHIVED
    assert outcome.archived is not None
    assert outcome.archived.provider == "pinterest (signed in)"
    # Used up: the next attempt goes to the public page, which here has no pin.
    assert archiver.archive(link).state is LinkState.FAILED


def test_page_with_another_pin_is_not_trusted(tmp_path: Path, fixtures: Path) -> None:
    archiver, repository, _, _ = _archiver(
        tmp_path, (fixtures / "pinterest_video_pin.html").read_bytes()
    )
    link = pin_link("435230751514742748")
    repository.enqueue([link], "test")
    archiver.supply_page(link.post_id, (fixtures / "pinterest_pin.html").read_bytes())

    outcome = archiver.archive(link)

    assert outcome.archived is not None
    assert outcome.archived.id == "p435230751514742748"
    assert outcome.archived.provider == "pinterest"
