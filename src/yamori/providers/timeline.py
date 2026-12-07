# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Lists the posts of a public X profile through FxTwitter's profile timeline.

X shows profile timelines only to signed-in visitors, so the list comes from FxTwitter
(https://github.com/FxEmbed/FxEmbed). It sees which profile you look up. The posts it lists are
archived afterwards like any other link, through the providers chosen in Settings.

FxTwitter answers a timeline request with a 404 now and then even for a profile that exists,
so pages are retried a few times before giving up.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, ValidationError

from yamori.domain.models import Handle, MediaKind, PostId
from yamori.isolation.contract import Parser, load_json
from yamori.net.http import HttpStatusError, NetworkError, SafeHttpClient
from yamori.providers.base import PostUnavailableError, ProviderError, kind_from_wire, run_parser

_PROFILE_ENDPOINT: Final = "https://api.fxtwitter.com/{handle}"
_TIMELINE_ENDPOINT: Final = "https://api.fxtwitter.com/2/profile/{handle}/{tab}"
_API_HOSTS: Final = frozenset({"api.fxtwitter.com"})
_HANDLE: Final = re.compile(r"[A-Za-z0-9_]{1,15}")
_PAGE_ATTEMPTS: Final = 5
_RETRY_DELAY_S: Final = 1.5
_RETRY_STATUSES: Final = frozenset({404, 429, 500, 502, 503, 504})

Cursor = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_=+/-]{1,1024}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Profile(_Strict):
    handle: Handle
    name: Annotated[str, StringConstraints(max_length=1_000)]
    posts: int | None = None
    media: int | None = None


class TimelineEntry(_Strict):
    """What the filter needs to know about one post on a profile's timeline."""

    id: PostId
    author: Handle
    """The post's own author; for a repost, the account that was reposted."""
    created_at: AwareDatetime
    media: tuple[MediaKind, ...] = ()
    repost: bool = False
    reply_to: Handle | None = None
    has_text: bool = False


class TimelinePage(_Strict):
    entries: tuple[TimelineEntry, ...] = ()
    cursor: Cursor | None = None


def valid_handle(handle: str) -> bool:
    return bool(_HANDLE.fullmatch(handle))


class ProfileLister:
    def __init__(
        self,
        http: SafeHttpClient,
        parser: Parser,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = http
        self._parser = parser
        self._sleep = sleep

    @property
    def name(self) -> str:
        return "fxtwitter"

    def profile(self, handle: str) -> Profile:
        """The profile, or PostUnavailableError if it does not exist or is protected."""
        url = _PROFILE_ENDPOINT.format(handle=_checked(handle))
        body = self._get(url, attempts=2)
        try:
            return Profile.model_validate(
                run_parser(self._parser, "fxtwitter.profile", body).get("profile")
            )
        except ValidationError as exc:
            raise ProviderError("FxTwitter sent an unexpected profile") from exc

    def page(self, handle: str, cursor: str | None = None, *, media_only: bool) -> TimelinePage:
        """One page of the timeline, newest posts first. The last page has no cursor."""
        tab = "media" if media_only else "statuses"
        url = _TIMELINE_ENDPOINT.format(handle=_checked(handle), tab=tab)
        params = {"cursor": cursor} if cursor else None
        body = self._get(url, attempts=_PAGE_ATTEMPTS, params=params)
        try:
            return TimelinePage.model_validate(
                run_parser(self._parser, "fxtwitter.timeline", body).get("page")
            )
        except ValidationError as exc:
            raise ProviderError("FxTwitter sent an unexpected timeline page") from exc

    def _get(self, url: str, *, attempts: int, params: dict[str, str] | None = None) -> bytes:
        for attempt in range(1, attempts + 1):
            try:
                return self._http.get_bytes(url, allowed_hosts=_API_HOSTS, params=params)
            except HttpStatusError as exc:
                if exc.status not in _RETRY_STATUSES or attempt == attempts:
                    if exc.status in {401, 403, 404}:
                        raise PostUnavailableError(
                            "FxTwitter could not show this profile's posts"
                        ) from exc
                    raise ProviderError(str(exc)) from exc
            except NetworkError as exc:
                if attempt == attempts:
                    raise ProviderError(str(exc)) from exc
            self._sleep(_RETRY_DELAY_S * attempt)
        raise ProviderError("no attempts made")  # unreachable: attempts is at least 1


def _checked(handle: str) -> str:
    if not valid_handle(handle):
        raise PostUnavailableError(f"@{handle[:20]} is not an X username")
    return handle


# -- parser worker side --------------------------------------------------------------------


class _Wire(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _WireUser(_Wire):
    screen_name: str
    name: str = ""
    protected: bool = False
    tweets: int | None = None
    statuses: int | None = None
    media_count: int | None = None


class _WireMedia(_Wire):
    type: str


class _WireMediaGroup(_Wire):
    all: list[_WireMedia] = []


class _WireAuthor(_Wire):
    screen_name: str


class _WireStatus(_Wire):
    id: str
    text: str = ""
    author: _WireAuthor
    created_timestamp: int
    replying_to: str | None = None
    reposted_by: dict[str, Any] | None = None
    media: _WireMediaGroup | None = None


class _WireCursor(_Wire):
    bottom: str | None = None


def read_profile(body: bytes) -> dict[str, Any]:
    """Parse FxTwitter's user response. Runs in a parser worker."""
    raw = load_json(body)
    user = raw.get("user") if isinstance(raw, dict) else None
    if not isinstance(raw, dict) or raw.get("code") != 200 or not isinstance(user, dict):
        raise PostUnavailableError("This profile does not exist or was suspended")
    try:
        wire = _WireUser.model_validate(user)
    except ValidationError as exc:
        raise ProviderError("Unexpected profile shape") from exc
    if wire.protected:
        raise PostUnavailableError("This profile's posts are protected")
    profile = Profile(
        handle=wire.screen_name,
        name=wire.name[:1_000],
        posts=wire.tweets if wire.tweets is not None else wire.statuses,
        media=wire.media_count,
    )
    return {"profile": profile.model_dump(mode="json")}


def read_timeline(body: bytes) -> dict[str, Any]:
    """Parse one page of FxTwitter's profile timeline. Runs in a parser worker."""
    raw = load_json(body)
    if not isinstance(raw, dict) or raw.get("code") != 200:
        raise ProviderError("FxTwitter did not return the timeline")
    results = raw.get("results")
    entries = [
        entry
        for item in (results if isinstance(results, list) else [])
        if isinstance(item, Mapping) and (entry := _entry(item)) is not None
    ]
    cursor = None
    try:
        bottom = _WireCursor.model_validate(raw.get("cursor") or {}).bottom
    except ValidationError:
        bottom = None
    if bottom and entries:  # a page without posts is the end, whatever the cursor says
        cursor = bottom
    try:
        page = TimelinePage(entries=tuple(entries), cursor=cursor)
    except ValidationError:
        page = TimelinePage(entries=tuple(entries))
    return {"page": page.model_dump(mode="json")}


def _entry(item: Mapping[str, Any]) -> TimelineEntry | None:
    """A timeline item as an entry; anything unexpected is skipped rather than fatal."""
    try:
        wire = _WireStatus.model_validate(item)
        return TimelineEntry(
            id=wire.id,
            author=wire.author.screen_name,
            created_at=datetime.fromtimestamp(wire.created_timestamp, tz=UTC),
            media=tuple(
                kind
                for m in (wire.media.all if wire.media else [])
                if (kind := kind_from_wire(m.type)) is not None
            ),
            repost=wire.reposted_by is not None,
            reply_to=wire.replying_to or None,
            has_text=bool(wire.text.strip()),
        )
    except (ValidationError, ValueError, OverflowError, OSError):
        return None
