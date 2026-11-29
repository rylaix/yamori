# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import pytest

from yamori.services.link_safety import assess_url


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///etc/passwd",
        "data:text/html,<script>",
        "https://x.com@evil.example/",
        "https://example.com/\u202egpj.exe",
        "",
        "https://" + "a" * 3000 + ".com",
    ],
)
def test_blocks_dangerous_links(url: str) -> None:
    assert assess_url(url).blocked


def test_plain_x_link_is_safe() -> None:
    result = assess_url("https://x.com/jack")
    assert not result.blocked
    assert not result.risky
    assert result.is_x
    assert result.url == "https://x.com/jack"


@pytest.mark.parametrize(
    "url",
    ["http://example.com", "https://127.0.0.1/", "https://bit.ly/abc", "https://example.com:8080/"],
)
def test_flags_risky_links(url: str) -> None:
    result = assess_url(url)
    assert result.risky
    assert not result.blocked


def test_homograph_is_revealed_and_opened_as_punycode() -> None:
    result = assess_url("https://\u0430pple.com/login")  # Cyrillic 'a'
    assert result.risky
    assert result.host.startswith("xn--")
    assert result.url.startswith("https://xn--")
