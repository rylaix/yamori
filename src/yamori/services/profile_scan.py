# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Walk a profile's timeline and pick the posts that match a filter."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Final

from yamori.domain.links import PostLink
from yamori.domain.models import MediaKind
from yamori.providers.base import PostUnavailableError, ProviderError
from yamori.providers.timeline import Profile, ProfileLister, TimelineEntry

log = logging.getLogger(__name__)

PAGE_PAUSE_S: Final = 1.0
MAX_PAGES: Final = 1_000


@dataclass(frozen=True, slots=True)
class ProfileFilter:
    photos: bool = True
    videos: bool = True
    gifs: bool = True
    text_only: bool = False
    reposts: bool = False
    replies: bool = False
    since: date | None = None
    until: date | None = None
    limit: int | None = None
    """Stop once this many posts match; None goes as far back as the timeline does."""

    @property
    def media_only(self) -> bool:
        """Whether the profile's Media tab is enough. It has no reposts and no text posts."""
        return not self.text_only and not self.reposts

    @property
    def wants_anything(self) -> bool:
        return self.photos or self.videos or self.gifs or self.text_only

    def is_repost(self, entry: TimelineEntry, handle: str) -> bool:
        return entry.repost or entry.author.casefold() != handle.casefold()

    def is_reply(self, entry: TimelineEntry, handle: str) -> bool:
        return entry.reply_to is not None and entry.reply_to.casefold() != handle.casefold()

    def matches(self, entry: TimelineEntry, handle: str) -> bool:
        # Replies to other people are optional; a thread the author continues counts as a post.
        if self.is_repost(entry, handle):
            if not self.reposts:
                return False
        elif self.is_reply(entry, handle) and not self.replies:
            return False
        day = entry.created_at.astimezone().date()
        if self.since is not None and day < self.since:
            return False
        if self.until is not None and day > self.until:
            return False
        kinds = set(entry.media)
        if not kinds:
            return self.text_only
        return bool(
            (self.photos and MediaKind.PHOTO in kinds)
            or (self.videos and MediaKind.VIDEO in kinds)
            or (self.gifs and MediaKind.GIF in kinds)
        )


@dataclass(frozen=True, slots=True)
class ScanProgress:
    seen: int
    matched: int
    reached: date | None
    """The day of the oldest post looked at so far."""


@dataclass(slots=True)
class ScanResult:
    profile: Profile
    matched: list[TimelineEntry] = field(default_factory=list)
    seen: int = 0
    complete: bool = False
    """The timeline ran out (rather than the limit, the date range or a stop)."""
    stopped: bool = False
    error: str | None = None
    """Why the walk ended early; whatever matched before that is kept."""

    def links(self) -> list[PostLink]:
        return [PostLink(entry.id, entry.author) for entry in self.matched]


def scan_profile(
    lister: ProfileLister,
    handle: str,
    wanted: ProfileFilter,
    *,
    cancel: threading.Event,
    on_progress: Callable[[ScanProgress], None] = lambda _: None,
    pause: float = PAGE_PAUSE_S,
) -> ScanResult:
    """Page through the timeline, newest first, collecting the posts `wanted` matches.

    Raises the lister's errors only for the profile lookup; a page that fails later ends the
    walk with what was found so far.
    """
    result = ScanResult(profile=lister.profile(handle))
    found: set[str] = set()
    cursor: str | None = None
    seen_cursors: set[str] = set()
    reached: date | None = None
    for page_number in range(MAX_PAGES):
        if cancel.is_set():
            result.stopped = True
            return result
        if page_number:
            time.sleep(pause)
        try:
            page = lister.page(handle, cursor, media_only=wanted.media_only)
        except (PostUnavailableError, ProviderError) as exc:
            log.info("Timeline of @%s ended early: %s", handle, exc)
            result.error = str(exc)
            return result
        all_older = bool(page.entries)
        for entry in page.entries:
            if entry.id in found:
                continue
            found.add(entry.id)
            result.seen += 1
            day = entry.created_at.astimezone().date()
            reached = day if reached is None else min(reached, day)
            if wanted.since is None or day >= wanted.since:
                all_older = False
            if wanted.matches(entry, handle):
                result.matched.append(entry)
                if wanted.limit is not None and len(result.matched) >= wanted.limit:
                    on_progress(ScanProgress(result.seen, len(result.matched), reached))
                    return result
        on_progress(ScanProgress(result.seen, len(result.matched), reached))
        if wanted.since is not None and all_older:
            return result  # newest first: everything further back is older still
        if page.cursor is None or page.cursor in seen_cursors:
            result.complete = True
            return result
        seen_cursors.add(page.cursor)
        cursor = page.cursor
    return result
