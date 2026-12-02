# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import pytest

from yamori.domain.links import PostLink, extract_post_links, parse_post_link, pin_link
from yamori.domain.models import Source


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


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://www.pinterest.com/pin/424605071146468183/", pin_link("424605071146468183")),
        ("pinterest.com/pin/424605071146468183", pin_link("424605071146468183")),
        (
            "https://de.pinterest.com/pin/424605071146468183/?mt=login",
            pin_link("424605071146468183"),
        ),
        ("https://www.pinterest.co.uk/pin/20/", pin_link("20")),
        ("https://pinterest.com.au/pin/20/", pin_link("20")),
        ("https://www.pinterest.fr/pin/woven-boxer-briefs--20/", pin_link("20")),
        ("https://pin.it/4Kx0AbCd", PostLink("s4Kx0AbCd")),
    ],
)
def test_parses_pin_links(raw: str, expected: PostLink) -> None:
    link = parse_post_link(raw)
    assert link == expected
    assert link.source is Source.PINTEREST


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.pinterest.com/pinterest/",
        "https://www.pinterest.com/pinterest/gifts-for-him/",
        "https://www.pinterest.com/pin/e1_AfqPShxsWDDq6bKp0COH/",
        "https://pinterest.evil.com/pin/20/",
        "https://evilpinterest.com/pin/20/",
        "https://user@www.pinterest.com/pin/20/",
        "https://pin.it/",
        "https://pin.it/a/b",
    ],
)
def test_rejects_other_pinterest_pages(raw: str) -> None:
    assert parse_post_link(raw) is None


def test_pin_keys_and_urls() -> None:
    link = pin_link("20")
    assert link.post_id == "p20"
    assert link.canonical_url == "https://www.pinterest.com/pin/20/"
    assert PostLink("s4Kx0AbCd").canonical_url == "https://pin.it/4Kx0AbCd"
    assert PostLink("20").source is Source.X


def test_extracts_posts_and_pins_in_order() -> None:
    text = (
        "pin https://pin.it/AbCd12 then x.com/a/status/1, "
        "www.pinterest.de/pin/30/ and again pinterest.com/pin/30/"
    )
    assert extract_post_links(text) == [PostLink("sAbCd12"), PostLink("1", "a"), pin_link("30")]
