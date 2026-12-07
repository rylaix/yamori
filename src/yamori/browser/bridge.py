# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Messages between the Pinterest or X window and Yamori.

The window writes one message per line to its standard output; everything else it prints is
ignored. Yamori treats the window as untrusted: each message is size-checked and validated
here. What can get through is pin IDs, X post IDs, a pin page, the pins found on a board, a
board to follow, a link to open and a "signed out" notice.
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

from yamori.browser.policy import board_url

PREFIX: Final = b"yamori-bridge "
ANIMATIONS_VARIABLE: Final = "YAMORI_ANIMATIONS"
"""Set by Yamori when it starts the window: "0" when animations are turned off."""
MAX_LINE: Final = 12 << 20
MAX_PAGE: Final = 8 << 20
MAX_PINS: Final = 10_000
_MAX_URL: Final = 4_096
_MAX_NAME: Final = 60
_PIN_ID: Final = re.compile(r"^[1-9][0-9]{0,18}$")


@dataclass(frozen=True, slots=True)
class PinsFound:
    """Pins the window collected from a feed, board or profile."""

    ids: tuple[str, ...]
    hidden: int
    """Pins the page showed without a link (Pinterest does that when signed out)."""


@dataclass(frozen=True, slots=True)
class PostsFound:
    """X posts the user saved from the X window."""

    ids: tuple[str, ...]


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
class FollowBoard:
    """The user wants Yamori to keep this board in sync."""

    url: str
    name: str


@dataclass(frozen=True, slots=True)
class BoardScanned:
    """The pins of a board, as the window found them when it scrolled through it."""

    url: str
    name: str
    ids: tuple[str, ...]
    hidden: int
    complete: bool
    """True if the window reached the end of the board, so pins not listed are gone."""
    error: str = ""


@dataclass(frozen=True, slots=True)
class OpenLink:
    """A link to another site, which the window never opens itself."""

    url: str


@dataclass(frozen=True, slots=True)
class SignedOut:
    """Cookies and cache were wiped; the window's folder can be deleted once it exits."""


Message = (
    PinsFound
    | PostsFound
    | PinPage
    | PinsMissing
    | FollowBoard
    | BoardScanned
    | OpenLink
    | SignedOut
)


def encode(message: Message) -> bytes:
    match message:
        case PinsFound(ids, hidden):
            body: dict[str, object] = {"type": "pins", "ids": list(ids), "hidden": hidden}
        case PostsFound(ids):
            body = {"type": "posts", "ids": list(ids)}
        case PinPage(pin_id, page):
            body = {"type": "page", "pin": pin_id, "html": base64.b64encode(page).decode()}
        case PinsMissing(ids):
            body = {"type": "missing", "ids": list(ids)}
        case FollowBoard(url, name):
            body = {"type": "follow", "url": url, "name": name}
        case BoardScanned(url, name, ids, hidden, complete, error):
            body = {
                "type": "board",
                "url": url,
                "name": name,
                "ids": list(ids),
                "hidden": hidden,
                "complete": complete,
                "error": error,
            }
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
        case "posts":
            return _posts(body.get("ids"))
        case "page":
            return _page(body.get("pin"), body.get("html"))
        case "missing":
            found = _pins(body.get("ids"), 0)
            return PinsMissing(found.ids) if found else None
        case "follow":
            url, name = _board(body.get("url")), _name(body.get("name"))
            return FollowBoard(url, name) if url and name else None
        case "board":
            return _scanned(body)
        case "open":
            return _link(body.get("url"))
        case "signed-out":
            return SignedOut()
    return None


# -- commands from Yamori to the window ------------------------------------------------------


def scan_command(url: str) -> bytes:
    """Ask the window to scroll through a board and report its pins."""
    return b"scan " + url.encode() + b"\n"


def fetch_command(ids: tuple[str, ...] | list[str]) -> bytes:
    """Ask the window to fetch these pins' pages with its session."""
    return b"fetch " + " ".join(ids).encode() + b"\n"


def parse_command(line: bytes) -> tuple[str, tuple[str, ...]] | None:
    """A command line read by the window: show, quit, fetch with pin IDs, or scan a board."""
    words = line.decode("ascii", errors="replace").split()
    if not words:
        return None
    if words[0] in {"show", "quit"} and len(words) == 1:
        return words[0], ()
    if words[0] == "scan" and len(words) == 2 and _board(words[1]):
        return "scan", (words[1],)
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


def _posts(ids: object) -> PostsFound | None:
    if not isinstance(ids, list) or len(ids) > MAX_PINS:
        return None
    valid = [
        post
        for post in ids
        if isinstance(post, str) and _PIN_ID.fullmatch(post) and int(post) < 2**63
    ]
    return PostsFound(tuple(dict.fromkeys(valid))) if valid else None


def _board(url: object) -> str | None:
    if not isinstance(url, str) or len(url) > _MAX_URL:
        return None
    canonical = board_url(url)
    return canonical if canonical == url else None


def _name(name: object) -> str | None:
    if not isinstance(name, str):
        return None
    clean = " ".join(name.split())[:_MAX_NAME]
    return clean or None


def _scanned(body: dict[str, object]) -> BoardScanned | None:
    url = _board(body.get("url"))
    found = _pins(body.get("ids"), body.get("hidden"))
    error = body.get("error", "")
    if url is None or found is None or not isinstance(error, str):
        return None
    return BoardScanned(
        url=url,
        name=_name(body.get("name")) or "",
        ids=found.ids,
        hidden=found.hidden,
        complete=body.get("complete") is True,
        error=" ".join(error.split())[:200],
    )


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
