# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Turn untrusted post text into inert, linkified rich text.

The input is always escaped in full. The only markup in the output is what we generate
ourselves: `<span>` and `<a>`. Anchors never carry the real URL. Their href is an opaque
index (`#3`) into a side table, so Qt cannot follow a link by itself, and every click goes
back to the application, which runs the safety check and asks for confirmation.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from typing import Final
from urllib.parse import quote

from yamori.domain.models import PINTEREST_ORIGIN, Source, TextLink

_TOKENS: Final = re.compile(
    r"(?P<url>https?://[^\s<>\"'`]+)"
    r"|(?<![\w@/])@(?P<mention>[A-Za-z0-9_]{1,15})\b"
    r"|(?<![\w#&/])#(?P<tag>\w{1,100})"
)
_TRAILING: Final = ".,;:!?)]}>\"'…"
_MAX_LABEL: Final = 48


@dataclass(frozen=True, slots=True)
class RichText:
    html: str
    targets: tuple[str, ...]

    def target(self, href: str) -> str | None:
        if href.startswith("#") and href[1:].isdigit():
            index = int(href[1:])
            if index < len(self.targets):
                return self.targets[index]
        return None


def render_post_text(
    text: str, links: Sequence[TextLink], accent: str, source: Source = Source.X
) -> RichText:
    labels = {link.url: link.display for link in links if link.display}
    parts: list[str] = []
    targets: list[str] = []
    cursor = 0

    def anchor(label: str, target: str) -> str:
        targets.append(target)
        return (
            f'<a href="#{len(targets) - 1}" style="color:{accent};text-decoration:none">'
            f"{escape(label)}</a>"
        )

    for match in _TOKENS.finditer(text):
        start, end = match.span()
        if url := match["url"]:
            url = url.rstrip(_TRAILING)
            end = start + len(url)
            if not url.split("://", 1)[1]:
                continue
            rendered = anchor(labels.get(url) or _short_label(url), url)
        elif mention := match["mention"]:
            if source is Source.PINTEREST:
                continue  # an @name in a pin description is not a Pinterest profile
            rendered = anchor(f"@{mention}", f"https://x.com/{mention}")
        else:
            tag = match["tag"]
            if tag.isdigit():
                continue
            rendered = anchor(f"#{tag}", _hashtag_url(tag, source))
        parts.append(escape(text[cursor:start]))
        parts.append(rendered)
        cursor = end

    parts.append(escape(text[cursor:]))
    html = f'<span style="white-space:pre-wrap">{"".join(parts)}</span>'
    return RichText(html=html, targets=tuple(targets))


def _hashtag_url(tag: str, source: Source) -> str:
    if source is Source.PINTEREST:
        return f"{PINTEREST_ORIGIN}/search/pins/?q={quote('#' + tag)}"
    return f"https://x.com/hashtag/{quote(tag)}"


def _short_label(url: str) -> str:
    label = url.split("://", 1)[-1].removeprefix("www.")
    return label if len(label) <= _MAX_LABEL else f"{label[: _MAX_LABEL - 1]}…"
