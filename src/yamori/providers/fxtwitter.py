# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""FxTwitter's public JSON API (https://github.com/FxEmbed/FxEmbed), an optional fallback.

It is a third party: it sees which post IDs you archive. It serves posts that X's embed
endpoint refuses (age-restricted media, for example). Media URLs still point at X's own CDN
and go through the same host allowlist as every other download.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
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

_ENDPOINT: Final = "https://api.fxtwitter.com/status/{post_id}"
_API_HOSTS: Final = frozenset({"api.fxtwitter.com"})


class _Wire(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)


class _Verification(_Wire):
    verified: bool = False


class _Author(_Wire):
    id: str
    name: str
    screen_name: str
    description: str | None = None
    avatar_url: str | None = None
    banner_url: str | None = None
    verification: _Verification | None = None


class _Variant(_Wire):
    url: str
    content_type: str | None = None
    bitrate: int | None = None


class _Media(_Wire):
    type: str
    url: str
    thumbnail_url: str | None = None
    width: int | None = None
    height: int | None = None
    duration: float | None = None
    alt_text: str | None = Field(default=None, alias="altText")
    variants: list[_Variant] = []


class _MediaGroup(_Wire):
    all: list[_Media] = []


class _Facet(_Wire):
    type: str
    replacement: str | None = None
    display: str | None = None


class _RawText(_Wire):
    facets: list[_Facet] = []


class _Tweet(_Wire):
    id: str
    text: str = ""
    raw_text: _RawText | None = None
    author: _Author
    created_timestamp: int
    lang: str | None = None
    possibly_sensitive: bool | None = None
    replies: int | None = None
    retweets: int | None = None
    likes: int | None = None
    quotes: int | None = None
    bookmarks: int | None = None
    views: int | None = None
    replying_to: str | None = None
    media: _MediaGroup | None = None


class FxTwitterProvider:
    def __init__(self, http: SafeHttpClient, parser: Parser) -> None:
        self._http = http
        self._parser = parser

    @property
    def name(self) -> str:
        return "fxtwitter"

    def fetch(self, post_id: str, handle: str | None = None) -> FetchedPost:
        url = _ENDPOINT.format(post_id=post_id)
        body = call_api(lambda: self._http.get_bytes(url, allowed_hosts=_API_HOSTS))
        post, raw = parse_post(self._parser, "fxtwitter", body)
        return FetchedPost(post=post, raw=raw, provider=self.name)


def read_response(body: bytes) -> dict[str, Any]:
    """Parse an API response into a post. Runs in a parser worker."""
    raw = load_json(body)
    if not isinstance(raw, dict):
        raise ProviderError("empty response")
    tweet = raw.get("tweet")
    if raw.get("code") != 200 or not isinstance(tweet, dict):
        raise PostUnavailableError(str(raw.get("message") or "not available"))
    post = build_post(lambda: _to_post(tweet, depth=0))
    return {"post": post.model_dump(mode="json"), "raw": raw}


def _to_post(raw: Mapping[str, Any], depth: int) -> Post:
    wire = _Tweet.model_validate(raw)
    facets = wire.raw_text.facets if wire.raw_text else []
    return Post(
        id=wire.id,
        author=Author(
            id=wire.author.id,
            handle=wire.author.screen_name,
            name=wire.author.name,
            description=wire.author.description or "",
            verified=bool(wire.author.verification and wire.author.verification.verified),
            avatar_url=full_size_avatar(https_only(wire.author.avatar_url)),
            banner_url=https_only(wire.author.banner_url),
        ),
        text=wire.text.strip(),
        created_at=datetime.fromtimestamp(wire.created_timestamp, tz=UTC),
        lang=wire.lang,
        sensitive=bool(wire.possibly_sensitive),
        links=tuple(
            TextLink(url=f.replacement, display=f.display or f.replacement)
            for f in facets
            if f.type == "url" and f.replacement
        ),
        media=tuple(item for m in (wire.media.all if wire.media else []) if (item := _to_media(m))),
        engagement=Engagement(
            replies=wire.replies,
            reposts=wire.retweets,
            likes=wire.likes,
            quotes=wire.quotes,
            bookmarks=wire.bookmarks,
            views=wire.views,
        ),
        reply_to=wire.replying_to,
        quoted=_quoted(raw.get("quote"), depth),
    )


def _quoted(raw: object, depth: int) -> Post | None:
    if not isinstance(raw, dict) or depth >= MAX_QUOTE_DEPTH:
        return None
    try:
        return _to_post(raw, depth + 1)
    except (ValidationError, ProviderError):
        return None


def _to_media(media: _Media) -> MediaItem | None:
    kind = kind_from_wire(media.type)
    if kind is None:
        return None
    if kind is MediaKind.PHOTO:
        url, preview = https_only(media.url), None
    else:
        candidates = [(v.url, v.content_type, v.bitrate) for v in media.variants]
        fallback = media.url if media.url.split("?", 1)[0].endswith(".mp4") else None
        url = https_only(best_mp4(candidates) or fallback)
        preview = https_only(media.thumbnail_url)
    if url is None:
        return None
    return MediaItem(
        kind=kind,
        url=url,
        preview_url=preview,
        width=media.width,
        height=media.height,
        duration_ms=round(media.duration * 1000) if media.duration else None,
        alt_text=media.alt_text,
    )
