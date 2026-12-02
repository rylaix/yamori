# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.conftest import InProcessParser
from yamori.domain.models import MediaKind
from yamori.net.http import NetworkError
from yamori.providers.base import FallbackProvider, FetchedPost, PostUnavailableError, ProviderError
from yamori.providers.fxtwitter import FxTwitterProvider
from yamori.providers.syndication import SyndicationProvider, embed_token
from yamori.providers.wayback import WaybackProvider, parse_cdx

PARSER = InProcessParser()


class StubHttp:
    def __init__(self, payload: Any) -> None:
        self.body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def get_bytes(self, url: str, **_: Any) -> bytes:
        return self.body


def _load(fixtures: Path, name: str) -> Any:
    return json.loads((fixtures / name).read_text(encoding="utf-8"))


def test_syndication_maps_photo_video_and_quote(fixtures: Path) -> None:
    provider = SyndicationProvider(StubHttp(_load(fixtures, "syndication_post.json")), PARSER)  # type: ignore[arg-type]
    post = provider.fetch("1700000000000000001").post

    assert post.author.handle == "example_user"
    assert post.author.avatar_url is not None
    assert post.author.avatar_url.endswith("_400x400.jpg")
    assert post.text == "Look at this & that https://example.com/article #tag"
    assert [m.kind for m in post.media] == [MediaKind.PHOTO, MediaKind.VIDEO]
    assert post.media[0].url.endswith("?name=orig")
    assert post.media[1].url.endswith("high.mp4")
    assert post.quoted is not None
    assert post.quoted.author.handle == "quoted_user"


def test_syndication_tombstone_is_unavailable() -> None:
    provider = SyndicationProvider(StubHttp({"__typename": "TweetTombstone"}), PARSER)  # type: ignore[arg-type]
    with pytest.raises(PostUnavailableError):
        provider.fetch("1")


def test_syndication_drops_non_https_media(fixtures: Path) -> None:
    payload = _load(fixtures, "syndication_post.json")
    payload["mediaDetails"][0]["media_url_https"] = "http://evil.example/x.jpg"
    post = SyndicationProvider(StubHttp(payload), PARSER).fetch("1").post  # type: ignore[arg-type]
    assert [m.kind for m in post.media] == [MediaKind.VIDEO]


def test_fxtwitter_maps_media(fixtures: Path) -> None:
    provider = FxTwitterProvider(StubHttp(_load(fixtures, "fxtwitter_post.json")), PARSER)  # type: ignore[arg-type]
    post = provider.fetch("1700000000000000002").post

    assert post.author.banner_url is not None
    assert post.engagement.likes == 42
    assert [m.kind for m in post.media] == [MediaKind.GIF]
    assert post.media[0].url.endswith(".mp4")
    assert post.links[0].url == "https://example.org/"


def test_embed_token_is_stable() -> None:
    assert embed_token("20") == embed_token("20")
    assert "0" not in embed_token("1585841080431321088")


class _Failing:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.name = type(error).__name__

    def fetch(self, post_id: str, handle: str | None = None) -> FetchedPost:
        raise self.error


def test_fallback_reports_transient_over_unavailable() -> None:
    chain = FallbackProvider(
        [_Failing(PostUnavailableError("gone")), _Failing(ProviderError("503"))]
    )
    with pytest.raises(ProviderError):
        chain.fetch("1")


def test_fallback_all_unavailable() -> None:
    chain = FallbackProvider([_Failing(PostUnavailableError("gone"))])
    with pytest.raises(PostUnavailableError):
        chain.fetch("1")


# -- Wayback Machine ------------------------------------------------------------------------

_ARCHIVED_PAGE = """<!DOCTYPE html><html><head>
<title>Example Name on Twitter: &quot;hello world&quot;</title>
<meta property="og:url" content="https://twitter.com/Example_User/status/1494607684670263297">
<meta property="og:title" content="Example Name on Twitter">
<meta property="og:image" content="https://pbs.twimg.com/media/AAAA.jpg:large">
<meta property="og:image" content="https://evil.example/tracker.jpg">
<meta property="og:description" content="&#x201C;hello &amp; world&#10;second line&#x201D;">
<script>document.write("<meta property='og:description' content='injected'>")</script>
</head><body></body></html>"""


class _WaybackHttp:
    def __init__(self, cdx: Any, page: str = _ARCHIVED_PAGE, cdx_failures: int = 0) -> None:
        self.cdx, self.page, self.cdx_failures = cdx, page, cdx_failures
        self.requested: list[str] = []

    def get_bytes(self, url: str, **_: Any) -> bytes:
        self.requested.append(url)
        if "/cdx/" not in url:
            return self.page.encode()
        if self.cdx_failures:
            self.cdx_failures -= 1
            return b"<html>Temporarily Offline</html>"  # served in place of JSON
        return json.dumps(
            self.cdx if "Example_User" in url else [["timestamp", "original"]]
        ).encode()


_CDX_ROWS = [
    ["timestamp", "original"],
    ["20220218094044", "https://twitter.com/Example_User/status/1494607684670263297"],
]


def _wayback(http: _WaybackHttp) -> WaybackProvider:
    return WaybackProvider(http, PARSER, sleep=lambda _: None)  # type: ignore[arg-type]


def test_wayback_recovers_text_photos_and_date_from_archived_page() -> None:
    http = _WaybackHttp(_CDX_ROWS)
    fetched = _wayback(http).fetch("1494607684670263297", "Example_User")
    post = fetched.post

    assert post.author.handle == "Example_User"
    assert post.author.name == "Example Name"
    assert post.text == "hello & world\nsecond line"
    assert [m.url for m in post.media] == [
        "https://web.archive.org/web/20220218094044im_/https://pbs.twimg.com/media/AAAA.jpg:large"
    ]
    assert post.created_at.year == 2022  # decoded from the snowflake ID
    assert fetched.provider == "Wayback Machine (saved 2022-02-18)"
    assert any("20220218094044id_/" in url for url in http.requested)


def test_wayback_retries_while_archive_is_temporarily_offline() -> None:
    http = _WaybackHttp(_CDX_ROWS, cdx_failures=2)
    assert _wayback(http).fetch("1494607684670263297", "Example_User").post.text


def test_wayback_uses_copies_found_while_another_lookup_fails() -> None:
    class _HalfOffline(_WaybackHttp):
        def get_bytes(self, url: str, **kwargs: Any) -> bytes:
            parts = urlsplit(url)
            looked_up = parse_qs(parts.query).get("url", [""])[0]
            if parts.path.startswith("/cdx/") and urlsplit(f"//{looked_up}").hostname == "x.com":
                raise NetworkError("connection reset")
            return super().get_bytes(url, **kwargs)

    assert _wayback(_HalfOffline(_CDX_ROWS)).fetch("1494607684670263297", "Example_User")


def test_wayback_offline_for_good_is_transient_not_unavailable() -> None:
    http = _WaybackHttp(_CDX_ROWS, cdx_failures=99)
    with pytest.raises(ProviderError):
        _wayback(http).fetch("1494607684670263297", "Example_User")


def test_wayback_without_copies_is_unavailable() -> None:
    http = _WaybackHttp([["timestamp", "original"]])
    with pytest.raises(PostUnavailableError):
        _wayback(http).fetch("1494607684670263297", "Example_User")


def test_wayback_ignores_pages_about_another_post() -> None:
    other = _ARCHIVED_PAGE.replace("1494607684670263297", "1494607684670263298")
    http = _WaybackHttp(_CDX_ROWS, page=other)
    with pytest.raises(PostUnavailableError):
        _wayback(http).fetch("1494607684670263297", "Example_User")


def test_wayback_ignores_empty_app_shell_pages() -> None:
    shell = "<html><head><title>X</title></head><body><div id=react-root></div></body></html>"
    http = _WaybackHttp(_CDX_ROWS, page=shell)
    with pytest.raises(PostUnavailableError):
        _wayback(http).fetch("1494607684670263297", "Example_User")


def test_cdx_rows_are_validated() -> None:
    rows = [
        ["timestamp", "original"],
        ["2022", "https://twitter.com/a/status/1"],
        ["20220218094044", "javascript:alert(1)"],
        ["20220218094044", "https://twitter.com/a/status/1"],
    ]
    assert [s.original for s in parse_cdx(rows)] == ["https://twitter.com/a/status/1"]
    assert parse_cdx({"not": "a list"}) == []


def test_fallback_passes_handle_hint() -> None:
    seen: list[str | None] = []

    class _Recorder:
        name = "recorder"

        def fetch(self, post_id: str, handle: str | None = None) -> FetchedPost:
            seen.append(handle)
            raise PostUnavailableError("gone")

    with pytest.raises(PostUnavailableError):
        FallbackProvider([_Recorder()]).fetch("1", "someone")
    assert seen == ["someone"]
