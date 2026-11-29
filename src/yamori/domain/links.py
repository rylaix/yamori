# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Recognition and canonicalization of X post links.

Parsing is strict: only http(s) URLs on X's own hosts, with no credentials and a standard
port, whose path is a status permalink, are accepted. Everything else is ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlsplit

X_HOSTS: Final = frozenset(
    {
        "x.com",
        "www.x.com",
        "mobile.x.com",
        "twitter.com",
        "www.twitter.com",
        "mobile.twitter.com",
        "m.twitter.com",
    }
)

_CANDIDATE: Final = re.compile(
    r"(?<![\w.@-])(?:https?://)?(?:(?:www|mobile|m)\.)?(?:x|twitter)\.com/[^\s<>\"'`]+",
    re.IGNORECASE,
)
_STATUS_PATH: Final = re.compile(
    r"^/(?:i/web|(?P<handle>[A-Za-z0-9_]{1,15}))/status(?:es)?/(?P<id>[0-9]{1,19})(?:/|$)"
)
_TRAILING_PUNCTUATION: Final = ".,;:!?)]}>»\"'"
_MAX_SNOWFLAKE: Final = 2**63 - 1


@dataclass(frozen=True, slots=True)
class PostLink:
    post_id: str
    handle: str | None = None

    @property
    def canonical_url(self) -> str:
        return f"https://x.com/{self.handle or 'i/web'}/status/{self.post_id}"


def parse_post_link(candidate: str) -> PostLink | None:
    """Return the post referenced by `candidate`, or None if it is not an X post link."""
    text = candidate.strip().rstrip(_TRAILING_PUNCTUATION)
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None

    if parts.scheme.lower() not in {"http", "https"}:
        return None
    if parts.username is not None or parts.password is not None or port not in {None, 80, 443}:
        return None
    if (parts.hostname or "").lower() not in X_HOSTS:
        return None

    match = _STATUS_PATH.match(parts.path)
    if match is None:
        return None

    post_id = match["id"].lstrip("0")
    if not post_id or int(post_id) > _MAX_SNOWFLAKE:
        return None

    handle = match["handle"]
    if handle is not None and handle.lower() == "i":
        handle = None
    return PostLink(post_id=post_id, handle=handle)


def extract_post_links(text: str) -> list[PostLink]:
    """All distinct X post links found in free text, in order of first appearance."""
    found: dict[str, PostLink] = {}
    for match in _CANDIDATE.finditer(text):
        link = parse_post_link(match.group(0))
        if link is not None:
            found.setdefault(link.post_id, link)
    return list(found.values())
