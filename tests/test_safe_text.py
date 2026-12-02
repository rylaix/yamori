# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

from yamori.domain.models import Source, TextLink
from yamori.ui.safe_text import render_post_text


def test_markup_in_posts_is_inert() -> None:
    rich = render_post_text('<img src="https://evil/x.png"><a href="file:///etc">x</a>', (), "#fff")
    assert "<img" not in rich.html
    assert "&lt;img" in rich.html
    assert 'href="file' not in rich.html


def test_links_are_indirect_and_resolved_from_side_table() -> None:
    rich = render_post_text(
        "read https://example.com/a?b=1&c=2. hi @jack #python",
        (TextLink(url="https://example.com/a?b=1&c=2", display="example.com/a"),),
        "#4f8cff",
    )
    assert rich.targets == (
        "https://example.com/a?b=1&c=2",
        "https://x.com/jack",
        "https://x.com/hashtag/python",
    )
    assert 'href="#0"' in rich.html
    assert "https://example.com" not in rich.html.split(">example.com/a<")[0].split('href="')[1]
    assert rich.target("#0") == "https://example.com/a?b=1&c=2"
    assert rich.target("#9") is None
    assert rich.target("javascript:alert(1)") is None


def test_quote_characters_cannot_break_out_of_attributes() -> None:
    rich = render_post_text('https://a.example/"onmouseover="x', (), "#fff")
    assert '"onmouseover' not in rich.html


def test_pin_hashtags_search_pinterest_and_mentions_stay_text() -> None:
    rich = render_post_text("cozy #autumn look by @someone", (), "#fff", Source.PINTEREST)
    assert rich.targets == ("https://www.pinterest.com/search/pins/?q=%23autumn",)
    assert "@someone" in rich.html
