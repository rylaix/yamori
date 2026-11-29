# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import pytest

from yamori.domain.links import PostLink, extract_post_links, parse_post_link


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "https://x.com/d1gitalizd_d0ll/status/2126032346998886789?a=AQzd&s=52",
            PostLink("2126032346998886789", "d1gitalizd_d0ll"),
        ),
        ("https://twitter.com/jack/status/20", PostLink("20", "jack")),
        ("http://mobile.twitter.com/jack/statuses/20/photo/1", PostLink("20", "jack")),
        ("x.com/jack/status/20", PostLink("20", "jack")),
        ("https://x.com/i/web/status/20", PostLink("20", None)),
        ("https://x.com/i/status/20", PostLink("20", None)),
        ("https://X.COM/Jack/status/20).", PostLink("20", "Jack")),
    ],
)
def test_parses_valid_links(raw: str, expected: PostLink) -> None:
    assert parse_post_link(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "https://x.com/jack",
        "https://evil.com/jack/status/20",
        "https://x.com.evil.com/jack/status/20",
        "https://user@x.com/jack/status/20",
        "https://x.com:8443/jack/status/20",
        "javascript://x.com/jack/status/20",
        "ftp://x.com/jack/status/20",
        "https://x.com/jack/status/99999999999999999999",
        "https://x.com/jack/status/0",
        "https://x.com/this_handle_is_way_too_long/status/20",
    ],
)
def test_rejects_everything_else(raw: str) -> None:
    assert parse_post_link(raw) is None


def test_canonical_url_drops_tracking() -> None:
    link = parse_post_link("https://x.com/jack/status/20?s=52&t=abc")
    assert link is not None
    assert link.canonical_url == "https://x.com/jack/status/20"


def test_extracts_from_free_text_without_lookalikes() -> None:
    text = (
        "see https://x.com/a/status/1 and twitter.com/b/status/2, "
        "not https://fakex.com/c/status/3 nor someone@x.com/d/status/4; dup x.com/a/status/1"
    )
    assert extract_post_links(text) == [PostLink("1", "a"), PostLink("2", "b")]
