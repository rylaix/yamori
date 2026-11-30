# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Read X links out of a Telegram Desktop export of "Saved Messages".

Telegram's local database is encrypted and owned by the Telegram client; reading it would need
the account's keys. Instead we read the export Telegram Desktop itself produces
(Settings > Advanced > Export Telegram data, or "Export chat history" in Saved Messages).
That works with every packaging (native, Flatpak, AppImage, Snap), needs no credentials, and
never talks to Telegram's servers.

Both export formats are supported: machine-readable JSON (result.json, preferred) and HTML
(messages*.html). The parser only reads text; nothing in the export is executed or followed.
The app finds and reads the files; a parser worker reads their contents, and every link it
reports is checked again here before it is used.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Final

from yamori.domain.links import PostLink, extract_post_links, parse_post_link
from yamori.isolation.contract import IsolationError, Parser, TaskFailedError

MAX_EXPORT_BYTES: Final = 1 << 30  # 1 GiB, far above any realistic text-only export
_PARSE_TIMEOUT_S: Final = 300.0
_LATEST_UNIXTIME: Final = 1 << 34
_SAVED_MESSAGES_TYPE: Final = "saved_messages"
_HTML_PAGE: Final = re.compile(r"^messages(\d*)\.html?$", re.IGNORECASE)


class ExportFormatError(ValueError):
    """The file is not a Telegram export we understand."""


@dataclass(frozen=True, slots=True)
class DiscoveredLink:
    link: PostLink
    message_id: int | None = None
    sent_at: datetime | None = None


def load_saved_messages(path: Path, parser: Parser) -> list[DiscoveredLink]:
    """Extract distinct X post links from a Telegram export file or export folder."""
    if path.is_dir():
        result_json = path / "result.json"
        if result_json.is_file():
            return _checked_links(_parse(parser, "telegram.json", result_json))
        pages = _html_pages(path)
        if not pages:
            raise ExportFormatError("This folder contains neither result.json nor messages.html.")
        return _from_pages(pages, parser)

    suffix = path.suffix.lower()
    if suffix == ".json":
        return _checked_links(_parse(parser, "telegram.json", path))
    if suffix in {".html", ".htm"}:
        # Telegram splits long chats into messages.html, messages2.html, ...; picking any one
        # page imports the whole set, never just a slice of it.
        siblings = _html_pages(path.parent) if _HTML_PAGE.match(path.name) else []
        return _from_pages(siblings or [path], parser)
    raise ExportFormatError("Choose result.json (JSON export) or messages.html (HTML export).")


def _from_pages(pages: Iterable[Path], parser: Parser) -> list[DiscoveredLink]:
    discovered: dict[str, DiscoveredLink] = {}
    for page in pages:
        for found in _checked_links(_parse(parser, "telegram.html", page)):
            discovered.setdefault(found.link.post_id, found)
    return list(discovered.values())


def _parse(parser: Parser, task: str, path: Path) -> object:
    try:
        reply = parser.run(task, _read_bounded(path), timeout=_PARSE_TIMEOUT_S)
    except TaskFailedError as exc:
        if exc.kind == "format":
            raise ExportFormatError(exc.message) from exc
        raise ExportFormatError(f"{path.name} could not be read: {exc.message}") from exc
    except IsolationError as exc:
        raise ExportFormatError(f"{path.name} could not be read: {exc}") from exc
    return reply.meta.get("links")


def _checked_links(rows: object) -> list[DiscoveredLink]:
    """Links reported by a parser worker, each one validated again before it is used."""
    if not isinstance(rows, list):
        raise ExportFormatError("The parser process returned no links.")
    links: list[DiscoveredLink] = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 4:
            raise ExportFormatError("The parser process returned an invalid link.")
        post_id, handle, message_id, sent = row
        link = PostLink(post_id, handle) if isinstance(post_id, str) else None
        if (
            link is None
            or not (handle is None or isinstance(handle, str))
            or parse_post_link(link.canonical_url) != link
            or not (message_id is None or _is_int(message_id))
            or not (sent is None or (_is_int(sent) and 0 <= sent < _LATEST_UNIXTIME))
        ):
            raise ExportFormatError("The parser process returned an invalid link.")
        sent_at = datetime.fromtimestamp(sent, tz=UTC) if sent is not None else None
        links.append(DiscoveredLink(link, message_id, sent_at))
    return links


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


# -- inside a parser worker ----------------------------------------------------------------


def read_json_export(data: bytes) -> dict[str, Any]:
    """Links in a JSON export (result.json). Runs in a parser worker."""
    return {"links": [_row(found) for found in _from_json(data)]}


def read_html_page(data: bytes) -> dict[str, Any]:
    """Links in one page of an HTML export. Runs in a parser worker."""
    return {"links": [_row(found) for found in _from_html(data)]}


def _row(found: DiscoveredLink) -> list[object]:
    sent = int(found.sent_at.timestamp()) if found.sent_at is not None else None
    return [found.link.post_id, found.link.handle, found.message_id, sent]


# -- JSON --------------------------------------------------------------------------------


def _from_json(data: bytes) -> list[DiscoveredLink]:
    try:
        document = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportFormatError(f"Not a valid JSON export: {exc}") from exc
    if not isinstance(document, dict):
        raise ExportFormatError("Unexpected JSON structure.")

    discovered: dict[str, DiscoveredLink] = {}
    for chat in _saved_message_chats(document):
        for message in _as_list(chat.get("messages")):
            if not isinstance(message, dict) or message.get("type") != "message":
                continue
            message_id = message.get("id") if isinstance(message.get("id"), int) else None
            sent_at = _parse_unixtime(message.get("date_unixtime"))
            for link in extract_post_links("\n".join(_message_strings(message))):
                discovered.setdefault(link.post_id, DiscoveredLink(link, message_id, sent_at))
    return list(discovered.values())


def _saved_message_chats(document: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    # Single-chat export ("Export chat history" inside Saved Messages).
    if isinstance(document.get("messages"), list):
        yield document
        return

    # Full account export: Saved Messages is one entry of chats.list.
    chats = document.get("chats")
    entries = _as_list(chats.get("list")) if isinstance(chats, dict) else []
    saved = [c for c in entries if isinstance(c, dict) and c.get("type") == _SAVED_MESSAGES_TYPE]
    if not saved:
        raise ExportFormatError(
            "No Saved Messages found in this export. Re-export with 'Personal chats' enabled."
        )
    yield from saved


def _message_strings(message: Mapping[str, Any]) -> Iterator[str]:
    yield from _fragment_strings(message.get("text_entities"))
    text = message.get("text")
    if isinstance(text, str):
        yield text
    else:
        yield from _fragment_strings(text)


def _fragment_strings(fragments: object) -> Iterator[str]:
    for fragment in _as_list(fragments):
        if isinstance(fragment, str):
            yield fragment
        elif isinstance(fragment, dict):
            for key in ("text", "href"):
                value = fragment.get(key)
                if isinstance(value, str):
                    yield value


def _parse_unixtime(value: object) -> datetime | None:
    if isinstance(value, str) and value.isdigit():
        return datetime.fromtimestamp(int(value), tz=UTC)
    return None


def _as_list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


# -- HTML --------------------------------------------------------------------------------


class _TextAndHrefCollector(HTMLParser):
    """Collects text nodes and href attributes. Scripts and styles are ignored outright."""

    _SKIPPED: Final = frozenset({"script", "style"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIPPED:
            self._skip_depth += 1
        elif tag == "a":
            self.chunks.extend(value for name, value in attrs if name == "href" and value)

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIPPED and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.chunks.append(data)


def _html_pages(folder: Path) -> list[Path]:
    pages = [p for p in folder.iterdir() if p.is_file() and _HTML_PAGE.match(p.name)]

    def page_number(page: Path) -> int:
        match = _HTML_PAGE.match(page.name)
        return int(match.group(1) or 1) if match else 0

    return sorted(pages, key=page_number)


def _from_html(data: bytes) -> list[DiscoveredLink]:
    collector = _TextAndHrefCollector()
    try:
        collector.feed(data.decode("utf-8", errors="replace"))
    except AssertionError as exc:  # HTMLParser signals hopeless markup this way
        raise ExportFormatError("Malformed HTML in the export") from exc
    return [DiscoveredLink(link) for link in extract_post_links("\n".join(collector.chunks))]


def _read_bounded(path: Path) -> bytes:
    size = path.stat().st_size
    if size > MAX_EXPORT_BYTES:
        raise ExportFormatError(f"{path.name} is {size >> 20} MiB, larger than supported.")
    return path.read_bytes()
