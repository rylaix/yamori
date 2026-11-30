# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""X's first-party embed endpoint (the one behind embedded posts on third-party sites).

No account, cookies or API key needed. Restricted posts (age-gated, protected) come back as
tombstones and are reported as unavailable, which lets the fallback chain take over.
"""

from __future__ import annotations

import html
import math
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from yamori.domain.models import Author, Engagement, MediaItem, MediaKind, Post, TextLink
from yamori.isolation.contract import Parser, load_json
from yamori.net.http import SafeHttpClient
from yamori.providers.base import (
    MAX_QUOTE_DEPTH,
    FetchedPost,
    PostUnavailableError,
    ProviderError,
    best_mp4,
    build_post,
    call_api,
    full_size_avatar,
    https_only,
    kind_from_wire,
    parse_post,
)

_ENDPOINT: Final = "https://cdn.syndication.twimg.com/tweet-result"
_API_HOSTS: Final = frozenset({"cdn.syndication.twimg.com"})
_LEADING_MENTIONS: Final = re.compile(r"^(?:@[A-Za-z0-9_]{1,15}\s+)+")


class _Wire(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)


class _UrlEntity(_Wire):
    url: str
    expanded_url: str | None = None
    display_url: str | None = None


class _Entities(_Wire):
    urls: list[_UrlEntity] = []
    media: list[_UrlEntity] = []


class _User(_Wire):
    id_str: str
    name: str
    screen_name: str
    profile_image_url_https: str | None = None
    verified: bool = False
    is_blue_verified: bool = False


class _Variant(_Wire):
    url: str
    content_type: str | None = None
    bitrate: int | None = None


class _VideoInfo(_Wire):
    variants: list[_Variant] = []
    duration_millis: int | None = None


class _Size(_Wire):
    width: int | None = None
    height: int | None = None


class _Media(_Wire):
    type: str
    media_url_https: str
    original_info: _Size | None = None
    video_info: _VideoInfo | None = None
    ext_alt_text: str | None = None


class _Tweet(_Wire):
    id_str: str
    text: str = ""
    created_at: datetime
    lang: str | None = None
    possibly_sensitive: bool = False
    user: _User
    entities: _Entities = _Entities()
    media_details: list[_Media] = Field(default_factory=list, alias="mediaDetails")
    favorite_count: int | None = None
    conversation_count: int | None = None
    in_reply_to_screen_name: str | None = None


def embed_token(post_id: str) -> str:
    """Token the embed widget sends along: (id / 1e15 * pi) in base 36, minus zeros and dot.

    The endpoint currently only checks that the parameter is present, but we send the value
    the official widget would, so our requests look like ordinary embed traffic.
    """
    value = int(post_id) / 1e15 * math.pi
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    whole, frac = int(value), value - int(value)
    head = ""
    while whole:
        whole, rem = divmod(whole, 36)
        head = digits[rem] + head
    tail = ""
    for _ in range(12):
        frac *= 36
        tail += digits[int(frac)]
        frac -= int(frac)
    return re.sub(r"0+|\.", "", f"{head or '0'}.{tail}") or "0"


class SyndicationProvider:
    def __init__(self, http: SafeHttpClient, parser: Parser) -> None:
        self._http = http
        self._parser = parser

    @property
    def name(self) -> str:
        return "x-embed"

    def fetch(self, post_id: str, handle: str | None = None) -> FetchedPost:
        body = call_api(
            lambda: self._http.get_bytes(
                _ENDPOINT,
                allowed_hosts=_API_HOSTS,
                params={"id": post_id, "token": embed_token(post_id), "lang": "en"},
            )
        )
        post, raw = parse_post(self._parser, "x-embed", body)
        return FetchedPost(post=post, raw=raw, provider=self.name)


def read_response(body: bytes) -> dict[str, Any]:
    """Parse an embed response into a post. Runs in a parser worker."""
    raw = load_json(body)
    if not isinstance(raw, dict) or not raw:
        raise PostUnavailableError("not found or not public")
    if raw.get("__typename") == "TweetTombstone":
        raise PostUnavailableError("restricted by X (age-gated, protected or removed)")
    post = build_post(lambda: _to_post(raw, depth=0))
    return {"post": post.model_dump(mode="json"), "raw": raw}


def _to_post(raw: Mapping[str, Any], depth: int) -> Post:
    wire = _Tweet.model_validate(raw)
    text, links = _expand_text(wire)
    return Post(
        id=wire.id_str,
        author=Author(
            id=wire.user.id_str,
            handle=wire.user.screen_name,
            name=wire.user.name,
            verified=wire.user.verified or wire.user.is_blue_verified,
            avatar_url=full_size_avatar(https_only(wire.user.profile_image_url_https)),
        ),
        text=text,
        created_at=wire.created_at,
        lang=wire.lang,
        sensitive=wire.possibly_sensitive,
        links=links,
        media=tuple(item for m in wire.media_details if (item := _to_media(m)) is not None),
        engagement=Engagement(likes=wire.favorite_count, replies=wire.conversation_count),
        reply_to=wire.in_reply_to_screen_name,
        quoted=_quoted(raw.get("quoted_tweet"), depth),
    )


def _quoted(raw: object, depth: int) -> Post | None:
    if not isinstance(raw, dict) or depth >= MAX_QUOTE_DEPTH:
        return None
    try:
        return _to_post(raw, depth + 1)
    except (ValidationError, ProviderError):
        return None  # a broken quote must not cost us the post itself


def _expand_text(wire: _Tweet) -> tuple[str, tuple[TextLink, ...]]:
    # Unescape first: expanded URLs may contain raw '&' that must not be re-interpreted.
    text = html.unescape(wire.text)
    links: list[TextLink] = []
    for entity in wire.entities.urls:
        if entity.expanded_url:
            text = text.replace(entity.url, entity.expanded_url)
            links.append(TextLink(url=entity.expanded_url, display=entity.display_url or ""))
    for entity in wire.entities.media:
        text = text.replace(entity.url, "")
    if wire.in_reply_to_screen_name:
        text = _LEADING_MENTIONS.sub("", text, count=1)
    return text.strip(), tuple(links)


def _to_media(media: _Media) -> MediaItem | None:
    kind = kind_from_wire(media.type)
    preview = https_only(media.media_url_https)
    if kind is None or preview is None:
        return None
    size = media.original_info or _Size()
    if kind is MediaKind.PHOTO:
        url: str | None = f"{preview}?name=orig"
        preview = None
    else:
        info = media.video_info or _VideoInfo()
        url = https_only(best_mp4([(v.url, v.content_type, v.bitrate) for v in info.variants]))
    if url is None:
        return None
    return MediaItem(
        kind=kind,
        url=url,
        preview_url=preview,
        width=size.width,
        height=size.height,
        duration_ms=media.video_info.duration_millis if media.video_info else None,
        alt_text=media.ext_alt_text,
    )
