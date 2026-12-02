# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The Internet Archive's Wayback Machine, a last resort for posts X no longer serves.

When a post was deleted, its account suspended, or it can no longer be seen without an X
account, the only copy left may be a page the Wayback Machine saved while the post was still
public. This provider looks up such saved copies and reads the post out of the page's
OpenGraph metadata: author name and handle, text and photos. No account is involved.

What it cannot recover: videos (X never put them in page metadata), replies, quotes and
engagement counts. Photos are downloaded from the Wayback Machine's own copy of X's CDN.
The Internet Archive is a third party: it sees which posts you look up.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any, Final
from urllib.parse import urlencode, urlsplit

from yamori.domain.models import Author, MediaItem, MediaKind, Post
from yamori.isolation.contract import IsolationError, Parser, TaskFailedError, load_json
from yamori.net.http import (
    TWITTER_MEDIA_HOSTS,
    WAYBACK_HOST,
    HttpStatusError,
    NetworkError,
    SafeHttpClient,
)
from yamori.providers.base import (
    PARSE_TIMEOUT_S,
    FetchedPost,
    PostUnavailableError,
    ProviderError,
    build_post,
    checked_post,
    run_parser,
)

_CDX_ENDPOINT: Final = f"https://{WAYBACK_HOST}/cdx/search/cdx"
_HOSTS: Final = frozenset({WAYBACK_HOST})
_MAX_SNAPSHOTS: Final = 4
_MAX_META_KEYS: Final = 200
_PAGE_LIMIT: Final = 4 << 20
_RETRY_DELAYS_S: Final = (2.0, 6.0)  # the CDX API is often briefly "temporarily offline"
_SNOWFLAKE_EPOCH_MS: Final = 1_288_834_974_657
_FIRST_SNOWFLAKE: Final = 29_000_000_000_000_000  # IDs below this predate Nov 2010
_STATUS_IN_URL: Final = re.compile(r"/status(?:es)?/(\d{1,20})(?:[/?#]|$)")
_ID_PARAM: Final = re.compile(r"id=(\d{1,20})\b")
_HANDLE_IN_URL: Final = re.compile(r"^/([A-Za-z0-9_]{1,15})/status")
_TITLE: Final = re.compile(r"^(?P<name>.*?)(?:\s*\(@[A-Za-z0-9_]{1,15}\))?\s+on\s+(?:Twitter|X)\b")
# Quote marks X wraps the text in: curly double quotes, straight quotes, CJK corner brackets.
_QUOTES: Final = "".join(map(chr, (0x201C, 0x201D, 0x22, 0x300C, 0x300D)))
_PHOTO_PATHS: Final = ("/media/", "/ext_tw_video_thumb/", "/tweet_video_thumb/")


@dataclass(frozen=True, slots=True)
class Snapshot:
    timestamp: str
    original: str

    @property
    def taken_at(self) -> datetime:
        return datetime.strptime(self.timestamp[:14], "%Y%m%d%H%M%S").replace(tzinfo=UTC)

    def replay_url(self, mode: str = "id_") -> str:
        # id_ = the page exactly as archived (no Wayback toolbar, no rewritten links).
        return f"https://{WAYBACK_HOST}/web/{self.timestamp}{mode}/{self.original}"


class WaybackProvider:
    def __init__(
        self, http: SafeHttpClient, parser: Parser, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self._http = http
        self._parser = parser
        self._sleep = sleep

    @property
    def name(self) -> str:
        return "wayback"

    def fetch(self, post_id: str, handle: str | None = None) -> FetchedPost:
        snapshots = self._snapshots(post_id, handle)
        if not snapshots:
            raise PostUnavailableError("no copy saved in the Wayback Machine")
        transient: list[str] = []
        for snapshot in snapshots[:_MAX_SNAPSHOTS]:
            try:
                page = self._retrying(
                    lambda s=snapshot: self._http.get_bytes(  # type: ignore[misc]
                        s.replay_url(), allowed_hosts=_HOSTS, max_bytes=_PAGE_LIMIT
                    )
                )
            except HttpStatusError as exc:
                if _is_transient(exc):
                    transient.append(str(exc))
                continue
            except NetworkError as exc:
                transient.append(str(exc))
                continue
            found = run_parser(
                self._parser,
                "wayback.page",
                page,
                {
                    "post_id": post_id,
                    "timestamp": snapshot.timestamp,
                    "original": snapshot.original,
                },
            )
            if found.get("post") is None:
                continue
            post = checked_post(found.get("post"))
            meta = checked_meta(found.get("meta"))
            raw = {"wayback": {"snapshot": snapshot.replay_url(""), "meta": meta}}
            label = f"Wayback Machine (saved {snapshot.taken_at:%Y-%m-%d})"
            return FetchedPost(post=post, raw=raw, provider=label)
        if transient:
            raise ProviderError(f"Wayback Machine: {transient[-1]}")
        raise PostUnavailableError("the Wayback Machine's copies do not contain the post")

    def _snapshots(self, post_id: str, handle: str | None) -> list[Snapshot]:
        # Saved copies are indexed by address, so the author's handle is needed to find them;
        # without one only the handle-less /i/web/ form can be looked up.
        path = f"{handle}/status/{post_id}" if handle else f"i/web/status/{post_id}"
        found: dict[str, Snapshot] = {}
        failures: list[ProviderError] = []
        for host in ("twitter.com", "x.com"):
            try:
                for snapshot in self._lookup(f"{host}/{path}"):
                    found.setdefault(snapshot.timestamp + snapshot.original, snapshot)
            except ProviderError as exc:
                failures.append(exc)  # one failed lookup must not hide the other's results
        if not found and failures:
            raise failures[-1]
        # Oldest first: the earliest copy is the one most likely taken while the post was up.
        return sorted(found.values(), key=lambda s: s.timestamp)

    def _lookup(self, url_prefix: str) -> list[Snapshot]:
        query = urlencode(
            [
                ("url", url_prefix),
                ("matchType", "prefix"),
                ("output", "json"),
                ("fl", "timestamp,original"),
                ("filter", "statuscode:200"),
                ("filter", "mimetype:text/html"),
                ("collapse", "digest"),
                ("limit", "10"),
            ]
        )
        try:
            return self._retrying(
                lambda: self._read_cdx(
                    self._http.get_bytes(f"{_CDX_ENDPOINT}?{query}", allowed_hosts=_HOSTS)
                )
            )
        except NetworkError as exc:
            raise ProviderError(f"Wayback Machine lookup failed: {exc}") from exc

    def _read_cdx(self, body: bytes) -> list[Snapshot]:
        try:
            reply = self._parser.run("wayback.cdx", body, timeout=PARSE_TIMEOUT_S)
        except TaskFailedError as exc:
            if exc.kind == "json":  # the HTML "Temporarily Offline" page served in place of JSON
                raise NetworkError(exc.message) from exc
            raise ProviderError(exc.message) from exc
        except IsolationError as exc:
            raise ProviderError(str(exc)) from exc
        rows = reply.meta.get("snapshots")
        return valid_snapshots(rows if isinstance(rows, list) else [])

    def _retrying[T](self, request: Callable[[], T]) -> T:
        for delay in (*_RETRY_DELAYS_S, None):
            try:
                return request()
            except HttpStatusError as exc:
                if delay is None or not _is_transient(exc):
                    raise
            except NetworkError:
                # Includes the HTML "Temporarily Offline" page served in place of JSON.
                if delay is None:
                    raise
            self._sleep(delay)
        raise AssertionError("unreachable")


def _is_transient(error: HttpStatusError) -> bool:
    return error.status >= 500 or error.status == 429


def parse_cdx(rows: object) -> list[Snapshot]:
    if not isinstance(rows, list) or len(rows) < 2:
        return []
    return valid_snapshots(rows[1:])  # the first row is the header


def valid_snapshots(rows: Iterable[object]) -> list[Snapshot]:
    snapshots = []
    for row in rows:
        if (
            isinstance(row, list)
            and len(row) == 2
            and all(isinstance(v, str) for v in row)
            and re.fullmatch(r"\d{14}", row[0])
            and row[1].startswith(("http://", "https://"))
        ):
            snapshots.append(Snapshot(row[0], row[1]))
    return snapshots


def read_cdx(body: bytes) -> dict[str, Any]:
    """The saved copies listed in a CDX response. Runs in a parser worker."""
    return {"snapshots": [[s.timestamp, s.original] for s in parse_cdx(load_json(body))]}


def read_page(body: bytes, post_id: str, snapshot: Snapshot) -> dict[str, Any]:
    """The post recovered from a saved page, if the page is about it. Runs in a parser worker."""
    meta = read_page_meta(body.decode("utf-8", errors="replace"))
    if not describes_post(meta, post_id):
        return {"post": None}
    post = build_post(lambda: post_from_meta(meta, post_id, snapshot))
    return {"post": post.model_dump(mode="json"), "meta": meta}


def checked_meta(value: object) -> dict[str, list[str]]:
    """Page metadata from a parser worker: string keys to lists of strings, nothing else."""
    if not isinstance(value, dict) or len(value) > _MAX_META_KEYS + 1:
        raise ProviderError("The parser process returned invalid page metadata")
    meta: dict[str, list[str]] = {}
    for key, values in value.items():
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ProviderError("The parser process returned invalid page metadata")
        meta[key] = values
    return meta


class _MetaCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, list[str]] = {}
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        if tag != "meta":
            return
        values = dict(attrs)
        key = values.get("property") or values.get("name")
        content = values.get("content")
        if key and content is not None and len(self.meta) < _MAX_META_KEYS:
            self.meta.setdefault(key.lower(), []).append(content)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title and len(self.title) < 2000:
            self.title += data


def read_page_meta(page: str) -> dict[str, list[str]]:
    collector = _MetaCollector()
    try:
        collector.feed(page)
    except AssertionError:  # HTMLParser's way of giving up on hopeless markup
        return {}
    meta = collector.meta
    if collector.title.strip():
        meta["title"] = [collector.title.strip()]
    return meta


def _first(meta: Mapping[str, list[str]], key: str) -> str | None:
    values = meta.get(key)
    return values[0] if values else None


def describes_post(meta: Mapping[str, list[str]], post_id: str) -> bool:
    """The page must be about this very post, and actually carry its content."""
    if not (_first(meta, "og:description") or _post_photos(meta)):
        return False
    for key in ("og:url", "al:ios:url", "al:android:url", "twitter:url"):
        for value in meta.get(key, []):
            match = _STATUS_IN_URL.search(value) or _ID_PARAM.search(value)
            if match and match.group(1) == post_id:
                return True
    return False


def _twitter_cdn(url: str, prefixes: tuple[str, ...]) -> bool:
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.hostname in TWITTER_MEDIA_HOSTS
        and parts.path.startswith(prefixes)
    )


def _post_photos(meta: Mapping[str, list[str]]) -> list[str]:
    candidates = meta.get("og:image", []) + meta.get("twitter:image", [])
    return list(dict.fromkeys(url for url in candidates if _twitter_cdn(url, _PHOTO_PATHS)))


def _avatar(meta: Mapping[str, list[str]]) -> str | None:
    return next(
        (url for url in meta.get("og:image", []) if _twitter_cdn(url, ("/profile_images/",))),
        None,
    )


def _wayback_copy(url: str, snapshot: Snapshot) -> str:
    # im_ = the raw image bytes, from the capture closest to the page's own timestamp.
    return f"https://{WAYBACK_HOST}/web/{snapshot.timestamp}im_/{url}"


def post_created_at(post_id: str, fallback: datetime) -> datetime:
    """X post IDs are snowflakes: the creation time is encoded in their upper bits."""
    value = int(post_id)
    if value < _FIRST_SNOWFLAKE:
        return fallback
    return datetime.fromtimestamp(((value >> 22) + _SNOWFLAKE_EPOCH_MS) / 1000, tz=UTC)


def post_from_meta(meta: Mapping[str, list[str]], post_id: str, snapshot: Snapshot) -> Post:
    page_url = _first(meta, "og:url") or snapshot.original
    handle_match = _HANDLE_IN_URL.match(urlsplit(page_url).path) or _HANDLE_IN_URL.match(
        urlsplit(snapshot.original).path
    )
    if handle_match is None or handle_match.group(1).lower() == "i":
        raise ProviderError("archived page does not name the author")
    handle = handle_match.group(1)

    title = _first(meta, "og:title") or _first(meta, "title") or ""
    name_match = _TITLE.match(title)
    name = (name_match.group("name").strip() if name_match else "") or handle

    text = (_first(meta, "og:description") or "").strip()
    if len(text) >= 2 and text[0] in _QUOTES and text[-1] in _QUOTES:
        text = text[1:-1].strip()

    media = tuple(
        MediaItem(
            kind=MediaKind.PHOTO,
            url=_wayback_copy(url, snapshot),
            alt_text=None
            if urlsplit(url).path.startswith("/media/")
            else "Video preview: the video itself was not saved by the Wayback Machine.",
        )
        for url in _post_photos(meta)
    )
    avatar = _avatar(meta)
    return Post(
        id=post_id,
        # The page does not reveal the numeric account ID; "0" marks it as unknown.
        author=Author(
            id="0",
            handle=handle,
            name=name[:1000],
            avatar_url=_wayback_copy(avatar, snapshot) if avatar else None,
        ),
        text=text,
        created_at=post_created_at(post_id, snapshot.taken_at),
        media=media,
    )
