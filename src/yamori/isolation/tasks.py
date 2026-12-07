# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The jobs a parser worker can be given, by name. Imported only inside the worker."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Final

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage, QImageWriter

from yamori.isolation import imaging
from yamori.isolation.contract import TaskFailedError, failure, success
from yamori.providers import fxtwitter, pinterest, syndication, timeline, wayback
from yamori.providers.base import PostUnavailableError, ProviderError
from yamori.services.updates import read_release
from yamori.sources.telegram_export import ExportFormatError, read_html_page, read_json_export
from yamori.storage import library_format

Task = Callable[[Mapping[str, Any], bytes], tuple[dict[str, Any], bytes]]


def _provider(read: Callable[[bytes], dict[str, Any]]) -> Task:
    def task(_: Mapping[str, Any], payload: bytes) -> tuple[dict[str, Any], bytes]:
        try:
            return read(payload), b""
        except PostUnavailableError as exc:
            raise TaskFailedError("unavailable", str(exc)) from exc
        except ProviderError as exc:
            raise TaskFailedError("provider", str(exc)) from exc

    return task


def _wayback_page(args: Mapping[str, Any], payload: bytes) -> tuple[dict[str, Any], bytes]:
    snapshot = wayback.Snapshot(
        _text_arg(args, "timestamp", r"[0-9]{14}"), _text_arg(args, "original", r"https?://\S+")
    )
    post_id = _text_arg(args, "post_id", r"[0-9]{1,20}")
    return _provider(lambda body: wayback.read_page(body, post_id, snapshot))(args, payload)


def _library_manifest(_: Mapping[str, Any], payload: bytes) -> tuple[dict[str, Any], bytes]:
    try:
        return library_format.read_manifest(payload)
    except library_format.ManifestError as exc:
        raise TaskFailedError("library", str(exc)) from exc


def _library_database(args: Mapping[str, Any], payload: bytes) -> tuple[dict[str, Any], bytes]:
    stamp = _text_arg(args, "exported_at", r"[0-9T:.+-]{19,40}")
    try:
        return library_format.read_database(payload, datetime.fromisoformat(stamp))
    except (library_format.ManifestError, ValueError) as exc:
        raise TaskFailedError("library", str(exc)) from exc


def _telegram(read: Callable[[bytes], dict[str, Any]]) -> Task:
    def task(_: Mapping[str, Any], payload: bytes) -> tuple[dict[str, Any], bytes]:
        try:
            return read(payload), b""
        except ExportFormatError as exc:
            raise TaskFailedError("format", str(exc)) from exc

    return task


def _release(args: Mapping[str, Any], payload: bytes) -> tuple[dict[str, Any], bytes]:
    return read_release(payload, _text_arg(args, "current", r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}")), b""


def _text_arg(args: Mapping[str, Any], name: str, pattern: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or len(value) > 4096 or not re.fullmatch(pattern, value):
        raise TaskFailedError("arguments", f"invalid {name}")
    return value


TASKS: Final[Mapping[str, Task]] = {
    "x-embed": _provider(syndication.read_response),
    "fxtwitter": _provider(fxtwitter.read_response),
    "fxtwitter.profile": _provider(timeline.read_profile),
    "fxtwitter.timeline": _provider(timeline.read_timeline),
    "wayback.cdx": _provider(wayback.read_cdx),
    "pinterest.pin": _provider(pinterest.read_page),
    "wayback.page": _wayback_page,
    "library.manifest": _library_manifest,
    "library.database": _library_database,
    "telegram.json": _telegram(read_json_export),
    "telegram.html": _telegram(read_html_page),
    "release": _release,
    "image.decode": imaging.decode,
    "image.cover": imaging.cover,
    "image.frames": imaging.frames,
}


def execute(task: object, args: object, payload: bytes) -> tuple[dict[str, Any], bytes]:
    """Run one task. Never raises: every outcome is a reply for the app."""
    handler = TASKS.get(task) if isinstance(task, str) else None
    if handler is None or not isinstance(args, dict):
        return failure("arguments", "unknown task or malformed arguments"), b""
    try:
        meta, data = handler(args, payload)
    except TaskFailedError as exc:
        return failure(exc.kind, exc.message), b""
    except (RecursionError, MemoryError):
        return failure("limits", "the input is too large or too deeply nested"), b""
    except Exception as exc:  # a parser bug must not take the worker down
        return failure("internal", f"{type(exc).__name__}: {exc}"), b""
    return success(meta), data


# -- warm-up -------------------------------------------------------------------------------

# A minimal GIF: Qt can read GIFs but not write them.
_GIF: Final = bytes.fromhex(
    "47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b"
)
_EMBED: Final = (
    b'{"id_str": "2", "text": "a &amp; b https://t.co/x", "created_at": "2020-01-01T00:00:00.000Z",'
    b' "user": {"id_str": "1", "name": "N", "screen_name": "n"}, "entities": {"urls": [{"url":'
    b' "https://t.co/x", "expanded_url": "https://example.com/", "display_url": "example.com"}]},'
    b' "mediaDetails": [{"type": "video", "media_url_https": "https://pbs.twimg.com/p.jpg",'
    b' "video_info": {"variants": [{"url": "https://video.twimg.com/v.mp4", "content_type":'
    b' "video/mp4", "bitrate": 1}]}}], "quoted_tweet": {"id_str": "x"}}'
)
_FXTWITTER: Final = (
    b'{"code": 200, "tweet": {"id": "2", "text": "t", "created_timestamp": 1, "author": {"id": "1",'
    b' "name": "N", "screen_name": "n"}, "media": {"all": [{"type": "photo", "url":'
    b' "https://pbs.twimg.com/media/a.jpg"}]}}}'
)
_PROFILE: Final = b'{"code": 200, "user": {"screen_name": "n", "name": "N", "tweets": 1}}'
_TIMELINE: Final = (
    b'{"code": 200, "results": [{"id": "2", "text": "t", "created_timestamp": 1, "author":'
    b' {"screen_name": "n"}, "reposted_by": null, "media": {"all": [{"type": "photo"}]}}],'
    b' "cursor": {"bottom": "DAAB-c_x="}}'
)
_PAGE: Final = (
    b"<html><head><title>N (@n) on X</title>"
    b'<meta property="og:url" content="https://x.com/n/status/1494607684670263297">'
    b'<meta property="og:description" content="&#x201C;t&amp;t&#x201D;">'
    b'<meta property="og:image" content="https://pbs.twimg.com/media/a.jpg"></head></html>'
)
_PIN_PAGE: Final = (
    b'<script>window.__PWS_RELAY_REGISTER_COMPLETED_REQUEST__("%7B%7D", {"data": {'
    b'"v3GetPinQueryv2": {"__typename": "PinResponse", "data": {"entityId": "1", "title": "t",'
    b' "createdAt": "Wed, 02 Dec 2026 03:16:20 +0000", "pinner": {"entityId": "2",'
    b' "username": "n"}, "board": {"name": "b", "url": "/n/b/"}, "link": "https://example.com/",'
    b' "images_orig": {"url": "https://i.pinimg.com/originals/a.jpg"}, "videos": {"videoList":'
    b' {"v720P": {"url": "https://v1.pinimg.com/videos/a_720w.mp4", "thumbnail":'
    b' "https://i.pinimg.com/videos/a.jpg"}}}, "carouselData": {"slots": []}}}}});</script>'
)
_TELEGRAM: Final = (
    b'{"messages": [{"id": 1, "type": "message", "date_unixtime": "1", "text": ["see ",'
    b' {"type": "link", "text": "https://x.com/n/status/2"}]}]}'
)
_RELEASE: Final = b'{"tag_name": "v9.9.9", "html_url": "https://example.com/", "body": "# A\\n*b*"}'


_LIBRARY: Final = (
    b'{"format": "yamori-library", "version": 1, "exported_at": "2026-01-01T00:00:00Z"}'
)


def _library_db() -> bytes:
    """A tiny library database, so reading one works after confinement."""
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE posts (post_id TEXT, archived_at TEXT, document TEXT)")
    db.execute("INSERT INTO posts VALUES ('1', '', '{}')")
    data = db.serialize()
    db.close()
    return bytes(data)


def warm_up() -> None:
    """Run every task once on a small sample, so it is fully loaded before confinement."""
    imaging.configure()
    datetime.strptime("2022", "%Y")  # loads the _strptime module, which happens on first use
    samples: list[tuple[str, dict[str, Any], bytes]] = [
        ("x-embed", {}, _EMBED),
        ("x-embed", {}, b'{"__typename": "TweetTombstone"}'),
        ("x-embed", {}, b"<html>not json</html>"),
        ("fxtwitter", {}, _FXTWITTER),
        ("fxtwitter.profile", {}, _PROFILE),
        ("fxtwitter.timeline", {}, _TIMELINE),
        ("pinterest.pin", {}, _PIN_PAGE),
        ("pinterest.pin", {}, b"<html>no pin</html>"),
        ("wayback.cdx", {}, b'[["timestamp", "original"], ["20220218094044", "https://x.com/"]]'),
        (
            "wayback.page",
            {"post_id": "1494607684670263297", "timestamp": "20220218094044",
             "original": "https://twitter.com/n/status/1494607684670263297"},
            _PAGE,
        ),
        ("library.manifest", {}, _LIBRARY),
        ("library.database", {"exported_at": "2026-01-01T00:00:00+00:00"}, _library_db()),
        ("telegram.json", {}, _TELEGRAM),
        ("telegram.html", {}, b"<p><a href='https://x.com/n/status/2'>x</a><script>s</script>"),
        ("release", {"current": "1.0.0"}, _RELEASE),
    ]  # fmt: skip
    for image in _sample_images():
        samples += [
            ("image.decode", {"max_side": 4}, image),
            ("image.cover", {"width": 2, "height": 2}, image),
            ("image.frames", {"max_side": 4, "budget": 1 << 20}, image),
        ]
    for task, args, payload in samples:
        execute(task, args, payload)


def _sample_images() -> list[bytes]:
    images = [_GIF]
    source = QImage(8, 8, QImage.Format.Format_ARGB32)
    source.fill(QColor("#336699"))
    for encoder in (b"png", b"jpeg", b"webp"):
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        QImageWriter(buffer, QByteArray(encoder)).write(source)
        buffer.close()
        images.append(bytes(buffer.data().data()))
    return images
