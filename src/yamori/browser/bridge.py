# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Messages between the Pinterest window and Yamori.

The window writes one message per line to its standard output; everything else it prints is
ignored. Yamori treats the window as untrusted: each message is size-checked and validated
here, and only pin IDs, a pin page, a link to open or a "signed out" notice can get through.
Cookies, passwords and anything else from the browser have no message type at all.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlsplit

PREFIX: Final = b"yamori-bridge "
MAX_LINE: Final = 12 << 20
MAX_PAGE: Final = 8 << 20
MAX_PINS: Final = 10_000
_MAX_URL: Final = 4_096
_PIN_ID: Final = re.compile(r"^[1-9][0-9]{0,18}$")


@dataclass(frozen=True, slots=True)
class PinsFound:
    """Pins the window collected from a feed, board or profile."""

    ids: tuple[str, ...]
    hidden: int
    """Pins the page showed without a link (Pinterest does that when signed out)."""


@dataclass(frozen=True, slots=True)
class PinPage:
    """One pin's page, fetched by the window with its own session."""

    pin_id: str
    page: bytes


@dataclass(frozen=True, slots=True)
class PinsMissing:
    """Pins Yamori asked for whose page the window could not get."""

    ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OpenLink:
    """A link to another site, which the window never opens itself."""

    url: str


@dataclass(frozen=True, slots=True)
class SignedOut:
    """Cookies and cache were wiped; the window's folder can be deleted once it exits."""


Message = PinsFound | PinPage | PinsMissing | OpenLink | SignedOut


def encode(message: Message) -> bytes:
    match message:
        case PinsFound(ids, hidden):
            body: dict[str, object] = {"type": "pins", "ids": list(ids), "hidden": hidden}
        case PinPage(pin_id, page):
            body = {"type": "page", "pin": pin_id, "html": base64.b64encode(page).decode()}
        case PinsMissing(ids):
            body = {"type": "missing", "ids": list(ids)}
        case OpenLink(url):
            body = {"type": "open", "url": url}
        case SignedOut():
            body = {"type": "signed-out"}
    return PREFIX + json.dumps(body, separators=(",", ":")).encode() + b"\n"


def decode(line: bytes) -> Message | None:
    """The message on one output line, or None for anything that is not a valid message."""
    if not line.startswith(PREFIX) or len(line) > MAX_LINE:
        return None
    try:
        body = json.loads(line[len(PREFIX) :])
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(body, dict):
        return None
    match body.get("type"):
        case "pins":
            return _pins(body.get("ids"), body.get("hidden"))
        case "page":
            return _page(body.get("pin"), body.get("html"))
        case "missing":
            found = _pins(body.get("ids"), 0)
            return PinsMissing(found.ids) if found else None
        case "open":
            return _link(body.get("url"))
        case "signed-out":
            return SignedOut()
    return None


# -- commands from Yamori to the window ------------------------------------------------------


def fetch_command(ids: tuple[str, ...] | list[str]) -> bytes:
    """Ask the window to fetch these pins' pages with its session."""
    return b"fetch " + " ".join(ids).encode() + b"\n"


def parse_command(line: bytes) -> tuple[str, tuple[str, ...]] | None:
    """A command line read by the window: show, quit, or fetch with pin IDs."""
    words = line.decode("ascii", errors="replace").split()
    if not words:
        return None
    if words[0] in {"show", "quit"} and len(words) == 1:
        return words[0], ()
    if words[0] == "fetch":
        ids = tuple(dict.fromkeys(w for w in words[1 : MAX_PINS + 1] if _PIN_ID.fullmatch(w)))
        return ("fetch", ids) if ids else None
    return None


def _pins(ids: object, hidden: object) -> PinsFound | None:
    if not isinstance(ids, list) or len(ids) > MAX_PINS:
        return None
    valid = [pin for pin in ids if isinstance(pin, str) and _PIN_ID.fullmatch(pin)]
    count = hidden if isinstance(hidden, int) and not isinstance(hidden, bool) else 0
    return PinsFound(tuple(dict.fromkeys(valid)), max(0, min(count, MAX_PINS)))


def _page(pin_id: object, html: object) -> PinPage | None:
    if not isinstance(pin_id, str) or not _PIN_ID.fullmatch(pin_id) or not isinstance(html, str):
        return None
    if len(html) > MAX_PAGE * 4 // 3 + 4:
        return None
    try:
        page = base64.b64decode(html, validate=True)
    except (binascii.Error, ValueError):
        return None
    return PinPage(pin_id, page) if 0 < len(page) <= MAX_PAGE else None


def _link(url: object) -> OpenLink | None:
    if not isinstance(url, str) or len(url) > _MAX_URL:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in {"https", "http"} or not parts.hostname:
        return None
    return OpenLink(url)
