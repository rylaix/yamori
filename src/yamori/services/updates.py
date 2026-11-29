# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Ask GitHub whether a newer Yamori release is out.

Read-only: the check fetches one small JSON document from api.github.com and never downloads
or runs anything. Release notes are shown as plain text, and the only link the app will offer
is a release page of this repository, whatever the response says.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Protocol

from yamori import __version__
from yamori.net.http import HttpStatusError

REPOSITORY: Final = "rylaix/yamori"
API_HOST: Final = "api.github.com"
LATEST_URL: Final = f"https://{API_HOST}/repos/{REPOSITORY}/releases/latest"
RELEASES_PAGE: Final = f"https://github.com/{REPOSITORY}/releases/"
_RESPONSE_LIMIT: Final = 256 << 10
_NOTES_LIMIT: Final = 280
_VERSION: Final = re.compile(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})")
_MARKDOWN_NOISE: Final = re.compile(r"^[#>*\-\s]+|[*_`]")


class JsonClient(Protocol):
    def get_json(self, url: str, *, allowed_hosts: set[str], max_bytes: int) -> object: ...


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


class UpdateChecker:
    def __init__(self, http: JsonClient, current: str = __version__) -> None:
        self._http = http
        self.current = current

    def check(self) -> Release | None:
        try:
            payload = self._http.get_json(
                LATEST_URL, allowed_hosts={API_HOST}, max_bytes=_RESPONSE_LIMIT
            )
        except HttpStatusError as exc:
            if exc.status == 404:  # nothing has been released yet
                return None
            raise
        return newer_release(payload, self.current)
