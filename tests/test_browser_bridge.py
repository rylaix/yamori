# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import base64
import json

import pytest

from yamori.browser import bridge
from yamori.browser.policy import Purpose, board_url, classify, classify_x, pin_on_page


@pytest.mark.parametrize(
    ("url", "purpose"),
    [
        ("https://www.pinterest.com/", Purpose.PINTEREST),
        ("https://de.pinterest.com/pin/1/", Purpose.PINTEREST),
        ("https://www.pinterest.co.uk/ideas/", Purpose.PINTEREST),
        ("wss://www.pinterest.com/socket", Purpose.PINTEREST),
        ("https://i.pinimg.com/originals/a.jpg", Purpose.PICTURES),
        ("https://s2.pinimg.com/webapp/app.js", Purpose.PICTURES),
        ("https://accounts.google.com/gsi/client", Purpose.GOOGLE),
        ("https://www.recaptcha.net/recaptcha/api.js", Purpose.GOOGLE),
        ("https://appleid.apple.com/auth/authorize", Purpose.APPLE),
    ],
)
def test_allows_pinterest_and_sign_in(url: str, purpose: Purpose) -> None:
    assert classify(url) is purpose


@pytest.mark.parametrize(
    "url",
    [
        "http://www.pinterest.com/",
        "https://ct.pinterest.com/v3/",
        "https://www.pinterest.com:8443/",
        "https://user@www.pinterest.com/",
        "https://pinterest.com.evil.example/",
        "https://evil.pinimg.com.example/",
        "https://www.google.com/search?q=x",
        "https://play.google.com/log",
        "https://example.com/",
        "file:///etc/passwd",
        "javascript:alert(1)",
    ],
)
def test_blocks_everything_else(url: str) -> None:
    assert classify(url) is None


def test_finds_the_pin_of_a_pin_page() -> None:
    assert pin_on_page("https://www.pinterest.com/pin/424605071146468183/") == "424605071146468183"
    assert pin_on_page("https://www.pinterest.com/pin/e1_Afq/") is None
    assert pin_on_page("https://www.pinterest.com/pinterest/") is None
    assert pin_on_page("https://example.com/pin/20/") is None


@pytest.mark.parametrize(
    "message",
    [
        bridge.PinsFound(("1", "20"), 3),
        bridge.PostsFound(("2129651839171780983", "20")),
        bridge.PinPage("20", b"<html>pin</html>"),
        bridge.PinsMissing(("20", "21")),
        bridge.FollowBoard("https://www.pinterest.com/someone/art-refs/", "Art refs"),
        bridge.BoardScanned("https://www.pinterest.com/someone/art-refs/", "Art", ("1",), 0, True),
        bridge.OpenLink("https://example.com/a?b=c"),
        bridge.SignedOut(),
    ],
)
def test_messages_round_trip(message: bridge.Message) -> None:
    line = bridge.encode(message)
    assert line.endswith(b"\n")
    assert bridge.decode(line.rstrip(b"\n")) == message


def _line(body: object) -> bytes:
    return bridge.PREFIX + json.dumps(body).encode()


def test_ignores_other_output() -> None:
    assert bridge.decode(b"[1202/093614.123:ERROR:gpu_init.cc] something") is None
    assert bridge.decode(bridge.PREFIX + b"{not json") is None
    assert bridge.decode(_line(["pins"])) is None
    assert bridge.decode(_line({"type": "cookies", "value": "secret"})) is None


def test_keeps_only_valid_pin_ids() -> None:
    message = bridge.decode(
        _line({"type": "pins", "ids": ["20", "20", "../x", "0", 5, "1" * 25, "7"], "hidden": -4})
    )
    assert message == bridge.PinsFound(("20", "7"), 0)
    assert bridge.decode(_line({"type": "pins", "ids": ["1"] * (bridge.MAX_PINS + 1)})) is None


def test_rejects_bad_pages_and_links() -> None:
    page = base64.b64encode(b"x").decode()
    assert bridge.decode(_line({"type": "page", "pin": "e1_x", "html": page})) is None
    assert bridge.decode(_line({"type": "page", "pin": "1", "html": "not base64!"})) is None
    assert bridge.decode(_line({"type": "page", "pin": "1", "html": ""})) is None
    assert bridge.decode(_line({"type": "open", "url": "javascript:alert(1)"})) is None
    assert bridge.decode(_line({"type": "open", "url": "file:///etc/passwd"})) is None
    assert bridge.decode(b"yamori-bridge " + b"x" * bridge.MAX_LINE) is None


def test_commands_to_the_window() -> None:
    assert bridge.parse_command(bridge.fetch_command(["1", "20"])) == ("fetch", ("1", "20"))
    assert bridge.parse_command(b"show") == ("show", ())
    assert bridge.parse_command(b"quit\n") == ("quit", ())
    assert bridge.parse_command(b"fetch ../x 0 e1_abc") is None
    assert bridge.parse_command(b"fetch 7 ../x 7") == ("fetch", ("7",))
    assert bridge.parse_command(b"show now") is None
    assert bridge.parse_command(b"eval alert(1)") is None


@pytest.mark.parametrize(
    ("url", "board"),
    [
        (
            "https://www.pinterest.com/someone/art-refs/",
            "https://www.pinterest.com/someone/art-refs/",
        ),
        (
            "https://de.pinterest.com/someone/art-refs",
            "https://www.pinterest.com/someone/art-refs/",
        ),
        (
            "https://www.pinterest.com/someone/art-refs/poses/",
            "https://www.pinterest.com/someone/art-refs/poses/",
        ),
        ("https://www.pinterest.com/someone/", None),
        ("https://www.pinterest.com/someone/_saved/", None),
        ("https://www.pinterest.com/someone/art-refs/_tools/more-ideas/", None),
        ("https://www.pinterest.com/pin/20/", None),
        ("https://www.pinterest.com/search/pins/", None),
        ("https://example.com/someone/art-refs/", None),
    ],
)
def test_board_addresses(url: str, board: str | None) -> None:
    assert board_url(url) == board


def test_board_messages_need_a_canonical_board() -> None:
    def scanned(url: str) -> bytes:
        return _line({"type": "board", "url": url, "ids": ["1"], "hidden": 0, "complete": True})

    assert bridge.decode(scanned("https://www.pinterest.com/a/b/")) is not None
    assert bridge.decode(scanned("https://de.pinterest.com/a/b/")) is None
    assert bridge.decode(scanned("https://example.com/a/b/")) is None
    assert bridge.decode(_line({"type": "follow", "url": "https://www.pinterest.com/a/b/"})) is None
    assert bridge.parse_command(bridge.scan_command("https://www.pinterest.com/a/b/")) == (
        "scan",
        ("https://www.pinterest.com/a/b/",),
    )
    assert bridge.parse_command(b"scan https://example.com/a/b/") is None


@pytest.mark.parametrize(
    ("url", "purpose"),
    [
        ("https://x.com/home", Purpose.X),
        ("https://x.com/i/api/graphql/abc/HomeTimeline", Purpose.X),
        ("https://api.x.com/1.1/account/settings.json", Purpose.X),
        ("https://twitter.com/NASA", Purpose.X),
        ("https://pbs.twimg.com/media/a.jpg", Purpose.X_MEDIA),
        ("https://video.twimg.com/ext_tw_video/1/pu/vid/a.mp4", Purpose.X_MEDIA),
        ("https://abs.twimg.com/responsive-web/client-web/main.js", Purpose.X_MEDIA),
        ("https://client-api.arkoselabs.com/v2/api.js", Purpose.X_CHECK),
        ("https://accounts.google.com/gsi/client", Purpose.GOOGLE),
        ("https://appleid.apple.com/auth/authorize", Purpose.APPLE),
    ],
)
def test_x_window_allows_x_and_sign_in(url: str, purpose: Purpose) -> None:
    assert classify_x(url) is purpose


@pytest.mark.parametrize(
    "url",
    [
        "http://x.com/home",
        "https://x.com/i/api/1.1/jot/client_event.json",
        "https://analytics.x.com/",
        "https://ads-api.x.com/",
        "https://x.com.evil.example/",
        "https://evil.twimg.com.example/",
        "https://t.co/abc",
        "https://www.facebook.com/login",
        "https://www.pinterest.com/",
        "https://example.com/",
    ],
)
def test_x_window_blocks_everything_else(url: str) -> None:
    assert classify_x(url) is None


def test_pinterest_window_does_not_load_x() -> None:
    assert classify("https://x.com/home") is None


@pytest.mark.parametrize(
    "ids", [["0"], ["9223372036854775808"], ["12a"], [1], ["99999999999999999999"]]
)
def test_bad_post_ids_are_dropped(ids: list[object]) -> None:
    assert bridge.decode(_line({"type": "posts", "ids": ids})) is None
