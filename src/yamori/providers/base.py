# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Provider contract and shared helpers."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

from pydantic import ValidationError

from yamori.domain.models import MediaKind, Post
from yamori.isolation.contract import IsolationError, Parser, TaskFailedError
from yamori.net.http import HttpStatusError, NetworkError

log = logging.getLogger(__name__)

MAX_QUOTE_DEPTH: Final = 2
PARSE_TIMEOUT_S: Final = 20.0
_UNAVAILABLE_STATUSES: Final = frozenset({401, 403, 404, 410})


class ProviderError(Exception):
    """Transient or protocol failure; retrying later may help."""


class PostUnavailableError(Exception):
    """The post is gone, protected or restricted for anonymous viewers."""


@dataclass(frozen=True, slots=True)
class FetchedPost:
    post: Post
    raw: Mapping[str, Any]
    provider: str


class PostProvider(Protocol):
    @property
    def name(self) -> str: ...

    def fetch(self, post_id: str, handle: str | None = None) -> FetchedPost:
        """`handle` is a hint from the saved link; providers that look posts up by ID ignore it."""
        ...


class FallbackProvider:
    """Tries providers in order; the first one that returns the post wins."""

    def __init__(self, providers: Sequence[PostProvider]) -> None:
        if not providers:
            raise ValueError("at least one provider is required")
        self._providers = tuple(providers)

    @property
    def name(self) -> str:
        return " > ".join(p.name for p in self._providers)

    def fetch(self, post_id: str, handle: str | None = None) -> FetchedPost:
        transient: list[str] = []
        unavailable: list[str] = []
        for provider in self._providers:
            try:
                return provider.fetch(post_id, handle)
            except PostUnavailableError as exc:
                unavailable.append(f"{provider.name}: {exc}")
            except ProviderError as exc:
                transient.append(f"{provider.name}: {exc}")
            log.info("Provider %s could not deliver post %s", provider.name, post_id)
        if transient:
            raise ProviderError("; ".join(transient + unavailable))
        raise PostUnavailableError("; ".join(unavailable))


def call_api[T](request: Callable[[], T]) -> T:
    """Run an HTTP call, translating transport errors into provider semantics."""
    try:
        return request()
    except HttpStatusError as exc:
        if exc.status in _UNAVAILABLE_STATUSES:
            raise PostUnavailableError(str(exc)) from exc
        raise ProviderError(str(exc)) from exc
    except NetworkError as exc:
        raise ProviderError(str(exc)) from exc


def parse_post(
    parser: Parser, task: str, body: bytes, args: Mapping[str, Any] | None = None
) -> tuple[Post, dict[str, Any]]:
    """Have a parser worker read a provider response; check and return the post and raw data."""
    meta = run_parser(parser, task, body, args)
    raw = meta.get("raw")
    if not isinstance(raw, dict):
        raise ProviderError("The parser process returned no raw data")
    return checked_post(meta.get("post")), raw


def run_parser(
    parser: Parser, task: str, body: bytes, args: Mapping[str, Any] | None = None
) -> Mapping[str, Any]:
    """Run `task` in a parser worker, translating its failures into provider semantics."""
    try:
        return parser.run(task, body, args=args, timeout=PARSE_TIMEOUT_S).meta
    except TaskFailedError as exc:
        if exc.kind == "unavailable":
            raise PostUnavailableError(exc.message) from exc
        raise ProviderError(exc.message) from exc
    except IsolationError as exc:
        raise ProviderError(str(exc)) from exc


def checked_post(value: object) -> Post:
    """A post from a parser worker, validated again by the strict domain model."""
    try:
        return Post.model_validate(value)
    except ValidationError as exc:
        raise ProviderError("The parser process returned an invalid post") from exc


def build_post(factory: Callable[[], Post]) -> Post:
    try:
        return factory()
    except ValidationError as exc:
        raise ProviderError(
            f"Unexpected response shape: {exc.error_count()} invalid fields"
        ) from exc


def best_mp4(variants: Sequence[tuple[str, str | None, int | None]]) -> str | None:
    """Pick the highest-bitrate MP4 among (url, content_type, bitrate) triples."""
    mp4 = [(bitrate or 0, url) for url, ctype, bitrate in variants if ctype == "video/mp4"]
    return max(mp4)[1] if mp4 else None


def kind_from_wire(value: str) -> MediaKind | None:
    return {
        "photo": MediaKind.PHOTO,
        "video": MediaKind.VIDEO,
        "animated_gif": MediaKind.GIF,
        "gif": MediaKind.GIF,
    }.get(value)


_AVATAR_SIZE_SUFFIX: Final = re.compile(r"_(?:normal|bigger|mini|200x200|400x400)(\.[A-Za-z]+)$")


def full_size_avatar(url: str | None) -> str | None:
    return _AVATAR_SIZE_SUFFIX.sub(r"_400x400\1", url) if url else None


def https_only(url: str | None) -> str | None:
    return url if url and url.startswith("https://") else None
