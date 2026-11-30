# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Ask GitHub whether a newer Yamori release is out.

Read-only: the check fetches one small JSON document from api.github.com and never downloads
or runs anything. A parser worker reads the response. Release notes are shown as plain text,
and the only link the app will offer is a release page of this repository, whatever the
response says.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

from yamori import __version__
from yamori.isolation.contract import Parser, load_json
from yamori.net.http import HttpStatusError

REPOSITORY: Final = "rylaix/yamori"
API_HOST: Final = "api.github.com"
LATEST_URL: Final = f"https://{API_HOST}/repos/{REPOSITORY}/releases/latest"
RELEASES_PAGE: Final = f"https://github.com/{REPOSITORY}/releases/"
_RESPONSE_LIMIT: Final = 256 << 10
_PARSE_TIMEOUT_S: Final = 20.0
_NOTES_LIMIT: Final = 280
_VERSION: Final = re.compile(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})")
_MARKDOWN_NOISE: Final = re.compile(r"^[#>*\-\s]+|[*_`]")


class BytesClient(Protocol):
    def get_bytes(self, url: str, *, allowed_hosts: set[str], max_bytes: int) -> bytes: ...


@dataclass(frozen=True, slots=True)
class Release:
    version: str
    url: str
    notes: str


def parse_version(text: str) -> tuple[int, int, int] | None:
    match = _VERSION.fullmatch(text.strip())
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def newer_release(payload: object, current: str) -> Release | None:
    """The release described by `payload` if it is newer than `current`, else None."""
    if not isinstance(payload, dict) or payload.get("draft") or payload.get("prerelease"):
        return None
    tag, url, body = payload.get("tag_name"), payload.get("html_url"), payload.get("body")
    if not isinstance(tag, str):
        return None
    latest, installed = parse_version(tag), parse_version(current)
    if latest is None or installed is None or latest <= installed:
        return None
    if not isinstance(url, str) or not url.startswith(RELEASES_PAGE):
        url = RELEASES_PAGE + "latest"
    notes = summarize_notes(body) if isinstance(body, str) else ""
    return Release(".".join(str(part) for part in latest), url, notes)


def summarize_notes(body: str) -> str:
    """The first paragraph of the release notes, without Markdown symbols, kept short."""
    paragraph: list[str] = []
    for raw in body.replace("\r\n", "\n").split("\n"):
        line = _MARKDOWN_NOISE.sub("", raw).strip()
        if line:
            paragraph.append(line)
        elif paragraph:
            break
    text = " ".join(paragraph)
    if len(text) > _NOTES_LIMIT:
        text = text[: _NOTES_LIMIT - 1].rsplit(" ", 1)[0] + "…"
    return text


def read_release(body: bytes, current: str) -> dict[str, Any]:
    """The newer release a GitHub response describes, if any. Runs in a parser worker."""
    release = newer_release(load_json(body), current)
    if release is None:
        return {"release": None}
    return {"release": {"version": release.version, "url": release.url, "notes": release.notes}}


def checked_release(value: object, current: str) -> Release | None:
    """A release reported by a parser worker, held to the same rules as above."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("The parser process returned an invalid release")
    version, url, notes = value.get("version"), value.get("url"), value.get("notes")
    if not (isinstance(version, str) and isinstance(url, str) and isinstance(notes, str)):
        raise ValueError("The parser process returned an invalid release")
    latest, installed = parse_version(version), parse_version(current)
    if latest is None or installed is None or latest <= installed:
        raise ValueError("The parser process returned an invalid release")
    if not url.startswith(RELEASES_PAGE) or len(url) > 300 or not url.isprintable():
        url = RELEASES_PAGE + "latest"
    return Release(".".join(str(part) for part in latest), url, notes[:_NOTES_LIMIT])


class UpdateChecker:
    def __init__(self, http: BytesClient, parser: Parser, current: str = __version__) -> None:
        self._http = http
        self._parser = parser
        self.current = current

    def check(self) -> Release | None:
        try:
            body = self._http.get_bytes(
                LATEST_URL, allowed_hosts={API_HOST}, max_bytes=_RESPONSE_LIMIT
            )
        except HttpStatusError as exc:
            if exc.status == 404:  # nothing has been released yet
                return None
            raise
        reply = self._parser.run(
            "release", body, args={"current": self.current}, timeout=_PARSE_TIMEOUT_S
        )
        return checked_release(reply.meta.get("release"), self.current)
