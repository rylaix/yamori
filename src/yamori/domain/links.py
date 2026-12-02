# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Recognition and canonicalization of saved-post links: X posts and Pinterest pins.

Parsing is strict: only http(s) URLs on the source's own hosts, with no credentials and a
standard port, whose path names a single post or pin, are accepted. Everything else is ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlsplit

from yamori.domain.models import PIN_KEY_PREFIX, PINTEREST_ORIGIN, Source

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
PIN_SHORT_HOST: Final = "pin.it"
SHORT_KEY_PREFIX: Final = "s"
"""Queue keys of pin.it short links; the pin behind one is only known once it is fetched."""

_X_CANDIDATE: Final = re.compile(
    r"(?<![\w.@-])(?:https?://)?(?:(?:www|mobile|m)\.)?(?:x|twitter)\.com/[^\s<>\"'`]+",
    re.IGNORECASE,
)
_PIN_CANDIDATE: Final = re.compile(
    r"(?<![\w.@-])(?:https?://)?(?:[a-z]{2,3}\.)?pinterest\.(?:com|co\.[a-z]{2}|com\.[a-z]{2}|[a-z]{2})"
    r"/pin/[^\s<>\"'`]+|(?<![\w.@-])(?:https?://)?pin\.it/[A-Za-z0-9]+",
    re.IGNORECASE,
)
_STATUS_PATH: Final = re.compile(
    r"^/(?:i/web|(?P<handle>[A-Za-z0-9_]{1,15}))/status(?:es)?/(?P<id>[0-9]{1,19})(?:/|$)"
)
# Pin pages are /pin/<id>/, sometimes with a readable slug in front: /pin/some-title--<id>/.
_PIN_PATH: Final = re.compile(r"^/pin/(?:[A-Za-z0-9_%-]{0,200}--)?(?P<id>[0-9]{1,19})/?$")
_SHORT_PATH: Final = re.compile(r"^/(?P<code>[A-Za-z0-9]{4,16})/?$")
# pinterest.com and its country sites: www.pinterest.de, pinterest.co.uk, uk.pinterest.com...
_PINTEREST_HOST: Final = re.compile(
    r"^(?:(?:www|[a-z]{2,3})\.)?pinterest\.(?:com|co\.[a-z]{2}|com\.[a-z]{2}|[a-z]{2})$"
)
_TRAILING_PUNCTUATION: Final = ".,;:!?)]}>»\"'"
_MAX_SNOWFLAKE: Final = 2**63 - 1


@dataclass(frozen=True, slots=True)
class PostLink:
    """A saved link, identified by its queue key.

    For X the key is the post ID. For Pinterest it is the pin ID with a "p" in front, or a
    pin.it code with an "s" in front.
    """

    post_id: str
    handle: str | None = None

    @property
    def source(self) -> Source:
        pinterest = self.post_id[:1] in {PIN_KEY_PREFIX, SHORT_KEY_PREFIX}
        return Source.PINTEREST if pinterest else Source.X

    @property
    def canonical_url(self) -> str:
        if self.post_id.startswith(PIN_KEY_PREFIX):
            return f"{PINTEREST_ORIGIN}/pin/{self.post_id[1:]}/"
        if self.post_id.startswith(SHORT_KEY_PREFIX):
            return f"https://{PIN_SHORT_HOST}/{self.post_id[1:]}"
        return f"https://x.com/{self.handle or 'i/web'}/status/{self.post_id}"


def pin_link(pin_id: str) -> PostLink:
    return PostLink(f"{PIN_KEY_PREFIX}{pin_id}")


def is_pinterest_host(host: str) -> bool:
    return bool(_PINTEREST_HOST.fullmatch(host.lower()))


def parse_post_link(candidate: str) -> PostLink | None:
    """Return the post or pin referenced by `candidate`, or None if it is not one."""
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
    host = (parts.hostname or "").lower()
    if host in X_HOSTS:
        return _x_link(parts.path)
    if host == PIN_SHORT_HOST:
        match = _SHORT_PATH.match(parts.path)
        return PostLink(f"{SHORT_KEY_PREFIX}{match['code']}") if match else None
    if is_pinterest_host(host):
        match = _PIN_PATH.match(parts.path)
        pin_id = _snowflake(match["id"]) if match else None
        return pin_link(pin_id) if pin_id else None
    return None


def _x_link(path: str) -> PostLink | None:
    match = _STATUS_PATH.match(path)
    if match is None:
        return None
    post_id = _snowflake(match["id"])
    if post_id is None:
        return None
    handle = match["handle"]
    if handle is not None and handle.lower() == "i":
        handle = None
    return PostLink(post_id=post_id, handle=handle)


def _snowflake(digits: str) -> str | None:
    value = digits.lstrip("0")
    return value if value and int(value) <= _MAX_SNOWFLAKE else None


def extract_post_links(text: str) -> list[PostLink]:
    """All distinct X post and Pinterest pin links in free text, in order of first appearance."""
    candidates = sorted(
        (match.start(), match.group(0))
        for pattern in (_X_CANDIDATE, _PIN_CANDIDATE)
        for match in pattern.finditer(text)
    )
    found: dict[str, PostLink] = {}
    for _, candidate in candidates:
        link = parse_post_link(candidate)
        if link is not None:
            found.setdefault(link.post_id, link)
    return list(found.values())
