# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.conftest import InProcessParser
from yamori.domain.models import MediaKind, Source
from yamori.providers.base import PostUnavailableError, ProviderError
from yamori.providers.pinterest import PAGE_HOSTS, PinterestProvider, _gallery, page_url

PARSER = InProcessParser()


class StubHttp:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.calls: list[tuple[str, frozenset[str]]] = []

    def get_bytes(self, url: str, *, allowed_hosts: frozenset[str], **_: Any) -> bytes:
        self.calls.append((url, allowed_hosts))
        return self.body


def _provider(body: bytes) -> tuple[PinterestProvider, StubHttp]:
    http = StubHttp(body)
    return PinterestProvider(http, PARSER), http  # type: ignore[arg-type]


def test_reads_a_picture_pin(fixtures: Path) -> None:
    provider, http = _provider((fixtures / "pinterest_pin.html").read_bytes())
    post = provider.fetch("p424605071146468183").post

    assert http.calls == [("https://www.pinterest.com/pin/424605071146468183/", PAGE_HOSTS)]
    assert post.source is Source.PINTEREST
    assert post.key == "p424605071146468183"
    assert post.url == "https://www.pinterest.com/pin/424605071146468183/"
    assert post.title == "Woven Boxer Briefs (3-Pack)"
    assert post.text.startswith("These loose woven boxer briefs")
    assert post.author.handle == "pinterest"
    assert post.author.profile_url == "https://www.pinterest.com/pinterest/"
    assert post.board is not None
    assert post.board.url == "https://www.pinterest.com/pinterest/gifts-for-him-on-sale/"
    assert post.website is not None
    assert post.website.url.startswith("https://www.levis.com/")
    assert [m.kind for m in post.media] == [MediaKind.PHOTO]
    assert post.media[0].url.startswith("https://i.pinimg.com/originals/")
    assert post.engagement.saves == 2


def test_reads_a_video_pin(fixtures: Path) -> None:
    provider, _ = _provider((fixtures / "pinterest_video_pin.html").read_bytes())
    post = provider.fetch("p435230751514742748").post

    (video,) = post.media
    assert video.kind is MediaKind.VIDEO
    assert video.url.endswith("_720w.mp4")
    assert video.preview_url is not None
    assert video.preview_url.startswith("https://i.pinimg.com/videos/thumbnails/")
    assert (video.width, video.height, video.duration_ms) == (720, 1280, 89667)
    assert post.title is None


def test_missing_pin_is_unavailable(fixtures: Path) -> None:
    provider, _ = _provider((fixtures / "pinterest_missing_pin.html").read_bytes())
    with pytest.raises(PostUnavailableError):
        provider.fetch("p1")


def test_page_without_pin_data_is_an_error() -> None:
    provider, _ = _provider(b"<html><body>Log in to see more</body></html>")
    with pytest.raises(ProviderError):
        provider.fetch("p1")


def test_read_accepts_page_bytes_from_elsewhere(fixtures: Path) -> None:
    provider, http = _provider(b"")
    fetched = provider.read((fixtures / "pinterest_pin.html").read_bytes())
    assert fetched.post.id == "424605071146468183"
    assert http.calls == []


def test_unsafe_urls_are_dropped(fixtures: Path) -> None:
    page = (fixtures / "pinterest_pin.html").read_text(encoding="utf-8")
    page = page.replace('"link": "https://www.levis.com', '"link": "javascript:alert(1)//')
    page = page.replace('"url": "/pinterest/gifts-for-him-on-sale/"', '"url": "//evil.example/"')
    post = _provider(page.encode())[0].fetch("p1").post
    assert post.website is None
    assert post.board is None


def test_short_links_resolve_through_pin_it() -> None:
    assert page_url("sAbCd12") == "https://pin.it/AbCd12"
    assert page_url("p20") == "https://www.pinterest.com/pin/20/"
    with pytest.raises(ProviderError):
        page_url("20")
    with pytest.raises(ProviderError):
        page_url("s../x")


def test_gallery_keeps_originals_and_videos_in_order() -> None:
    data = {
        "pages": [
            {
                "image": {
                    "url": "https://i.pinimg.com/originals/ab/cd/ef/0123456789abcdef0123456789abcdef.jpg"
                }
            },
            {"video": {"url": "https://v1.pinimg.com/videos/iht/expMp4/aa/bb/cc/clip_720w.mp4"}},
            {
                "other": "https://i.pinimg.com/originals/ab/cd/ef/0123456789abcdef0123456789abcdef.jpg"
            },
        ]
    }
    assert [(m.kind, m.url) for m in _gallery(data)] == [
        (
            MediaKind.PHOTO,
            "https://i.pinimg.com/originals/ab/cd/ef/0123456789abcdef0123456789abcdef.jpg",
        ),
        (MediaKind.VIDEO, "https://v1.pinimg.com/videos/iht/expMp4/aa/bb/cc/clip_720w.mp4"),
    ]


def test_gallery_swaps_unshowable_originals_for_the_largest_copy() -> None:
    data = {
        "pages": [
            {
                "image": "https://i.pinimg.com/originals/12/34/56/fedcba9876543210fedcba9876543210.heic"
            },
            {"small": "https://i.pinimg.com/236x/12/34/56/fedcba9876543210fedcba9876543210.jpg"},
            {"large": "https://i.pinimg.com/736x/12/34/56/fedcba9876543210fedcba9876543210.jpg"},
            {
                "avif": "https://i.pinimg.com/originals/ab/cd/ef/0123456789abcdef0123456789abcdef.avif"
            },
            {"stray": "https://i.pinimg.com/originals/aa/bb/cc/clip.mp4"},
        ]
    }
    assert [m.url for m in _gallery(data)] == [
        "https://i.pinimg.com/736x/12/34/56/fedcba9876543210fedcba9876543210.jpg"
    ]
