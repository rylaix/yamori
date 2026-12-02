# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Pinterest pins, read from the pin's public page.

A pin page carries the pin as structured data for the site's own scripts: title, description,
pinner, board, the original image or the video, and the website the pin was saved from. No
account, cookies or API key are needed for public pins. The page is only ever parsed by a
parser worker; its scripts are never run.

Pin pages are reached by ID (pinterest.com/pin/<id>/) or through a pin.it short link, which
redirects to the pin page. Board and profile pages list their pins by opaque tokens that
only work for signed-in visitors, so boards cannot be read this way.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any, Final
from urllib.parse import urljoin

from pydantic import BaseModel, ConfigDict

from yamori.domain.links import PIN_SHORT_HOST, SHORT_KEY_PREFIX
from yamori.domain.models import (
    PIN_KEY_PREFIX,
    PINTEREST_ORIGIN,
    Author,
    Board,
    Engagement,
    MediaItem,
    MediaKind,
    Post,
    Source,
    TextLink,
)
from yamori.isolation.contract import Parser
from yamori.net.http import SafeHttpClient
from yamori.providers.base import (
    FetchedPost,
    PostUnavailableError,
    ProviderError,
    build_post,
    call_api,
    https_only,
    parse_post,
)

PAGE_HOSTS: Final = frozenset(
    {"www.pinterest.com", "pinterest.com", PIN_SHORT_HOST, "api.pinterest.com"}
)
_PAGE_LIMIT: Final = 8 << 20
_RELAY_MARKER: Final = "__PWS_RELAY_REGISTER_COMPLETED_REQUEST__("
_PIN_QUERY: Final = "v3GetPinQueryv2"
_MAX_RELAY_BLOCKS: Final = 64
_MAX_GALLERY: Final = 20
_PREFERRED_VIDEO: Final = ("v720P", "vEXP7", "vEXP6", "vEXP5", "vEXP4", "vEXP3")


class _Wire(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _Image(_Wire):
    url: str
    width: int | None = None
    height: int | None = None


class _Identity(_Wire):
    verified: bool | None = None


class _User(_Wire):
    entityId: str  # noqa: N815 - Pinterest's field names
    username: str
    fullName: str = ""  # noqa: N815
    imageLargeUrl: str | None = None  # noqa: N815
    imageMediumUrl: str | None = None  # noqa: N815
    verifiedIdentity: _Identity | None = None  # noqa: N815


class _Board(_Wire):
    name: str
    url: str


class _Stats(_Wire):
    saves: int | None = None


class _Aggregated(_Wire):
    aggregatedStats: _Stats | None = None  # noqa: N815


class _Pin(_Wire):
    entityId: str  # noqa: N815
    title: str | None = None
    closeupUnifiedTitle: str | None = None  # noqa: N815
    gridTitle: str | None = None  # noqa: N815
    description: str | None = None
    closeupUnifiedDescription: str | None = None  # noqa: N815
    unauthOnPageDescription: str | None = None  # noqa: N815
    createdAt: str  # noqa: N815
    pinner: _User
    board: _Board | None = None
    link: str | None = None
    images_orig: _Image | None = None
    images_736x: _Image | None = None
    isUnsafe: bool = False  # noqa: N815
    repinCount: int | None = None  # noqa: N815
    aggregatedPinData: _Aggregated | None = None  # noqa: N815


class PinterestProvider:
    """Fetches one pin's public page. `fetch` takes the queue key: "p<id>" or "s<code>"."""

    def __init__(self, http: SafeHttpClient, parser: Parser) -> None:
        self._http = http
        self._parser = parser

    @property
    def name(self) -> str:
        return "pinterest"

    def fetch(self, post_id: str, handle: str | None = None) -> FetchedPost:
        body = call_api(
            lambda: self._http.get_bytes(
                page_url(post_id), allowed_hosts=PAGE_HOSTS, max_bytes=_PAGE_LIMIT
            )
        )
        return self.read(body)

    def read(self, page: bytes, provider: str | None = None) -> FetchedPost:
        """A pin from page bytes fetched elsewhere, such as by the Pinterest window."""
        post, raw = parse_post(self._parser, "pinterest.pin", page)
        return FetchedPost(post=post, raw=raw, provider=provider or self.name)


def page_url(key: str) -> str:
    if key.startswith(PIN_KEY_PREFIX) and key[1:].isdigit():
        return f"{PINTEREST_ORIGIN}/pin/{key[1:]}/"
    if key.startswith(SHORT_KEY_PREFIX) and key[1:].isalnum():
        return f"https://{PIN_SHORT_HOST}/{key[1:]}"
    raise ProviderError(f"Not a Pinterest key: {key!r}")


# -- inside a parser worker ----------------------------------------------------------------


def read_page(body: bytes) -> dict[str, Any]:
    """Parse a pin page into a post. Runs in a parser worker."""
    text = body.decode("utf-8", errors="replace")
    pin: dict[str, Any] = {}
    missing = False
    for response in _pin_responses(text):
        if response.get("__typename") != "PinResponse":
            missing = True
            continue
        data = response.get("data")
        if isinstance(data, dict):
            _merge(pin, data)
    if not pin:
        if missing:
            raise PostUnavailableError("Pinterest says this pin does not exist or is private")
        raise ProviderError("Pinterest's page did not include the pin")
    post = build_post(lambda: _to_post(pin))
    return {"post": post.model_dump(mode="json"), "raw": pin}


def _pin_responses(text: str) -> Iterator[Mapping[str, Any]]:
    """The pin query results the page registers for its scripts, decoded as plain JSON."""
    decoder = json.JSONDecoder()
    start = 0
    for _ in range(_MAX_RELAY_BLOCKS):
        found = text.find(_RELAY_MARKER, start)
        if found < 0:
            return
        start = found + len(_RELAY_MARKER)
        try:
            _, after_key = decoder.raw_decode(text, start)
            comma = text.index(",", after_key) + 1
            payload, start = decoder.raw_decode(text, comma + _leading_space(text, comma))
        except (ValueError, json.JSONDecodeError):
            continue
        data = payload.get("data") if isinstance(payload, dict) else None
        response = data.get(_PIN_QUERY) if isinstance(data, dict) else None
        if isinstance(response, dict):
            yield response


def _merge(into: dict[str, Any], extra: Mapping[str, Any]) -> None:
    """Combine the page's pin queries: each asks for other fields of the same pin."""
    for key, value in extra.items():
        current = into.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            _merge(current, value)
        elif value is not None or key not in into:
            into[key] = dict(value) if isinstance(value, dict) else value


def _leading_space(text: str, at: int) -> int:
    end = at
    while end < len(text) and text[end].isspace():
        end += 1
    return end - at


def _to_post(raw: Mapping[str, Any]) -> Post:
    wire = _Pin.model_validate(raw)
    user = wire.pinner
    title = _first_text(wire.title, wire.closeupUnifiedTitle, wire.gridTitle)
    text = _first_text(
        wire.description, wire.closeupUnifiedDescription, wire.unauthOnPageDescription
    )
    stats = wire.aggregatedPinData.aggregatedStats if wire.aggregatedPinData else None
    return Post(
        source=Source.PINTEREST,
        id=wire.entityId,
        author=Author(
            source=Source.PINTEREST,
            id=user.entityId,
            handle=user.username,
            name=user.fullName.strip() or user.username,
            verified=bool(user.verifiedIdentity and user.verifiedIdentity.verified),
            avatar_url=_avatar(user),
        ),
        title=title[:1_000] or None,
        text=text,
        created_at=_created(wire.createdAt),
        sensitive=wire.isUnsafe,
        media=_media(raw, wire),
        engagement=Engagement(saves=stats.saves if stats else None),
        board=_board(wire.board),
        website=_website(wire.link),
    )


def _first_text(*values: str | None) -> str:
    return next((v.strip() for v in values if v and v.strip()), "")


def _created(value: str) -> datetime:
    try:
        created = parsedate_to_datetime(value)
    except (TypeError, ValueError) as exc:
        raise ProviderError(f"Unexpected pin date {value!r}") from exc
    if created.tzinfo is None:
        raise ProviderError(f"Pin date without a time zone: {value!r}")
    return created


def _avatar(user: _User) -> str | None:
    url = https_only(user.imageLargeUrl or user.imageMediumUrl)
    if url is None or "/images/user/default_" in url:
        return None  # Pinterest's grey placeholder is not worth keeping
    return url


def _board(board: _Board | None) -> Board | None:
    if board is None or not board.url.startswith("/") or board.url.startswith("//"):
        return None
    return Board(name=board.name[:1_000], url=urljoin(PINTEREST_ORIGIN, board.url))


def _website(link: str | None) -> TextLink | None:
    if not link or not link.startswith(("https://", "http://")) or len(link) > 4_096:
        return None
    display = link.split("://", 1)[1].removeprefix("www.")
    return TextLink(url=link, display=display[:60] + ("…" if len(display) > 60 else ""))


def _media(raw: Mapping[str, Any], wire: _Pin) -> tuple[MediaItem, ...]:
    video = _video(raw.get("videos"), wire)
    if video is not None:
        return (video,)
    gallery = _gallery(raw.get("carouselData")) or _gallery(raw.get("storyPinData"))
    if gallery:
        return gallery
    image = wire.images_orig or wire.images_736x
    url = https_only(image.url) if image else None
    if image is None or url is None:
        raise ProviderError("The pin has no picture or video")
    return (MediaItem(kind=MediaKind.PHOTO, url=url, width=image.width, height=image.height),)


def _video(videos: object, wire: _Pin) -> MediaItem | None:
    if not isinstance(videos, dict):
        return None
    variants = videos.get("videoList")
    chosen: Mapping[str, Any] | None = None
    if isinstance(variants, dict):
        chosen = next(
            (
                v
                for name in _PREFERRED_VIDEO
                if isinstance(v := variants.get(name), dict) and _is_mp4(v.get("url"))
            ),
            None,
        )
    if chosen is None:
        return None
    poster = https_only(_string(chosen.get("thumbnail")))
    if poster is None and wire.images_orig is not None:
        poster = https_only(wire.images_orig.url)
    return MediaItem(
        kind=MediaKind.VIDEO,
        url=str(chosen["url"]),
        preview_url=poster,
        width=_count(chosen.get("width")),
        height=_count(chosen.get("height")),
        duration_ms=_count(chosen.get("duration")) or _count(videos.get("duration")),
    )


def _gallery(data: object) -> tuple[MediaItem, ...]:
    """Pictures and videos of a carousel or a multi-page pin, in order, found by their URLs.

    These pins come in several layouts that Pinterest keeps changing, so the pages are
    searched for original-size pictures and MP4 videos rather than read field by field.
    """
    if not isinstance(data, dict):
        return ()
    urls = list(dict.fromkeys(_urls(data)))
    # Originals are sometimes HEIC or AVIF, which the library cannot show. For those, take
    # the largest resized copy of the same picture, which Pinterest serves as JPEG.
    copies: dict[str, list[tuple[int, str]]] = {}
    for url in urls:
        found = _PICTURE.match(url)
        if found is not None and found.group(1) in _SIZES and _shown(found.group(3)):
            copies.setdefault(found.group(2), []).append((_SIZES.index(found.group(1)), url))
    items: list[MediaItem] = []
    for url in urls:
        if len(items) >= _MAX_GALLERY:
            break
        if _is_mp4(url):
            if "/expMp4/" in url:
                items.append(MediaItem(kind=MediaKind.VIDEO, url=url))
            continue
        found = _PICTURE.match(url)
        if found is None or found.group(1) != "originals":
            continue
        if _shown(found.group(3)):
            items.append(MediaItem(kind=MediaKind.PHOTO, url=url))
        elif copies.get(found.group(2)):
            items.append(MediaItem(kind=MediaKind.PHOTO, url=min(copies[found.group(2)])[1]))
    return tuple(items)


_PICTURE: Final = re.compile(
    r"^https://i\.pinimg\.com/([a-z0-9]{2,12})/((?:[0-9a-f]{2}/){3}[0-9a-f]{16,64})\.([A-Za-z]{3,4})$"
)
_SIZES: Final = ("originals", "1200x", "736x", "564x", "474x", "236x")


def _shown(extension: str) -> bool:
    return extension.lower() in {"jpg", "jpeg", "png", "gif", "webp"}


def _urls(value: object, depth: int = 0) -> Iterator[str]:
    if depth > 12:
        return
    if isinstance(value, str):
        if value.startswith("https://"):
            yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _urls(item, depth + 1)
    elif isinstance(value, list):
        for item in value[:200]:
            yield from _urls(item, depth + 1)


def _is_mp4(url: object) -> bool:
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    return url.split("?")[0].endswith(".mp4")


def _string(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
