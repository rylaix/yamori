# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import json
import threading
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import InProcessParser
from yamori.domain.links import PostLink
from yamori.domain.models import MediaKind
from yamori.net.http import HttpStatusError
from yamori.providers.base import PostUnavailableError, ProviderError
from yamori.providers.timeline import ProfileLister, TimelineEntry, TimelinePage
from yamori.services.profile_scan import ProfileFilter, scan_profile
from yamori.storage.repository import LinkState, Repository

PARSER = InProcessParser()
HANDLE = "example_user"
_PROFILE = {"code": 200, "user": {"screen_name": HANDLE, "name": "Example", "tweets": 5}}


class ScriptedHttp:
    """Answers each URL prefix with the next scripted response (bytes or an HTTP status)."""

    def __init__(self, script: dict[str, list[Any]]) -> None:
        self.script = script
        self.calls: list[tuple[str, dict[str, str] | None]] = []

    def get_bytes(self, url: str, *, params: dict[str, str] | None = None, **_: Any) -> bytes:
        self.calls.append((url, params))
        key = next(prefix for prefix in self.script if url.startswith(prefix))
        answer = self.script[key].pop(0) if len(self.script[key]) > 1 else self.script[key][0]
        if isinstance(answer, int):
            raise HttpStatusError(answer, "api.fxtwitter.com")
        return answer if isinstance(answer, bytes) else json.dumps(answer).encode()


def _lister(script: dict[str, list[Any]]) -> tuple[ProfileLister, ScriptedHttp]:
    http = ScriptedHttp(script)
    return ProfileLister(http, PARSER, sleep=lambda _: None), http  # type: ignore[arg-type]


def _timeline(fixtures: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((fixtures / "fxtwitter_timeline.json").read_text())
    return data


def _entry(post_id: str, day: int, **extra: Any) -> TimelineEntry:
    return TimelineEntry(
        id=post_id,
        author=extra.pop("author", HANDLE),
        created_at=datetime(2026, 11, day, 12, tzinfo=UTC),
        **{"media": (MediaKind.PHOTO,), **extra},
    )


class PagedLister:
    """A lister over ready-made pages, for the scan logic."""

    def __init__(self, pages: list[TimelinePage], fail_at: int | None = None) -> None:
        self.pages = pages
        self.fail_at = fail_at
        self.requests: list[str | None] = []

    def profile(self, handle: str) -> Any:
        from yamori.providers.timeline import Profile

        return Profile(handle=handle, name="Example")

    def page(self, handle: str, cursor: str | None = None, *, media_only: bool) -> TimelinePage:
        self.requests.append(cursor)
        index = len(self.requests) - 1
        if index == self.fail_at:
            raise ProviderError("HTTP 503 from api.fxtwitter.com")
        return self.pages[index]


def _scan(lister: PagedLister, wanted: ProfileFilter) -> Any:
    return scan_profile(lister, HANDLE, wanted, cancel=threading.Event(), pause=0)  # type: ignore[arg-type]


# -- reading FxTwitter ---------------------------------------------------------------------


def test_timeline_page_is_read_and_junk_skipped(fixtures: Path) -> None:
    lister, http = _lister(
        {
            "https://api.fxtwitter.com/2/profile/": [_timeline(fixtures)],
            "https://api.fxtwitter.com/": [_PROFILE],
        }
    )
    page = lister.page(HANDLE, "abc", media_only=False)

    assert [e.id for e in page.entries] == [
        "1900000000000000005",
        "1900000000000000004",
        "1900000000000000003",
        "1900000000000000002",
        "1900000000000000001",
    ]
    assert page.entries[1].media == (MediaKind.VIDEO, MediaKind.PHOTO)
    assert not page.entries[1].has_text
    assert page.entries[2].repost and page.entries[2].author == "other_user"
    assert page.entries[3].reply_to == "other_user"
    assert page.cursor is not None
    assert http.calls[0] == (
        "https://api.fxtwitter.com/2/profile/example_user/statuses",
        {"cursor": "abc"},
    )


def test_media_only_uses_the_media_tab(fixtures: Path) -> None:
    lister, http = _lister({"https://api.fxtwitter.com/2/profile/": [_timeline(fixtures)]})
    lister.page(HANDLE, media_only=True)
    assert http.calls[0] == ("https://api.fxtwitter.com/2/profile/example_user/media", None)


def test_flaky_404_is_retried(fixtures: Path) -> None:
    lister, http = _lister(
        {"https://api.fxtwitter.com/2/profile/": [404, 404, _timeline(fixtures)]}
    )
    assert len(lister.page(HANDLE, media_only=False).entries) == 5
    assert len(http.calls) == 3


def test_persistent_404_reads_as_unavailable() -> None:
    lister, _ = _lister({"https://api.fxtwitter.com/2/profile/": [404]})
    with pytest.raises(PostUnavailableError):
        lister.page(HANDLE, media_only=False)


def test_empty_page_has_no_cursor() -> None:
    body = {"code": 200, "results": [], "cursor": {"bottom": "DAAB"}}
    lister, _ = _lister({"https://api.fxtwitter.com/2/profile/": [body]})
    page = lister.page(HANDLE, media_only=False)
    assert page.entries == () and page.cursor is None


def test_hostile_cursor_is_dropped(fixtures: Path) -> None:
    body = _timeline(fixtures)
    body["cursor"]["bottom"] = "../../x?y=1&z"
    lister, _ = _lister({"https://api.fxtwitter.com/2/profile/": [body]})
    assert lister.page(HANDLE, media_only=False).cursor is None


def test_profile_lookup() -> None:
    lister, http = _lister({"https://api.fxtwitter.com/": [_PROFILE]})
    profile = lister.profile(HANDLE)
    assert (profile.handle, profile.posts) == (HANDLE, 5)
    assert http.calls[0][0] == "https://api.fxtwitter.com/example_user"


def test_protected_profile_is_unavailable() -> None:
    protected = {"code": 200, "user": {"screen_name": HANDLE, "protected": True}}
    lister, _ = _lister({"https://api.fxtwitter.com/": [protected]})
    with pytest.raises(PostUnavailableError):
        lister.profile(HANDLE)


@pytest.mark.parametrize("handle", ["", "a/b", "../etc", "x" * 16, "name?q=1"])
def test_bad_handles_never_reach_the_network(handle: str) -> None:
    lister, http = _lister({"https://": [_PROFILE]})
    with pytest.raises(PostUnavailableError):
        lister.profile(handle)
    assert http.calls == []


# -- filtering -----------------------------------------------------------------------------


def test_default_filter_keeps_own_media_posts() -> None:
    wanted = ProfileFilter()
    assert wanted.media_only
    assert wanted.matches(_entry("1", 1), HANDLE)
    assert not wanted.matches(_entry("2", 1, media=()), HANDLE)
    assert not wanted.matches(_entry("3", 1, repost=True, author="other_user"), HANDLE)
    assert not wanted.matches(_entry("4", 1, reply_to="other_user"), HANDLE)
    assert wanted.matches(_entry("5", 1, reply_to=HANDLE.upper()), HANDLE)  # own thread


def test_kind_and_extra_switches() -> None:
    videos = ProfileFilter(photos=False, gifs=False)
    assert not videos.matches(_entry("1", 1), HANDLE)
    assert videos.matches(_entry("2", 1, media=(MediaKind.PHOTO, MediaKind.VIDEO)), HANDLE)
    everything = ProfileFilter(text_only=True, reposts=True, replies=True)
    assert not everything.media_only
    assert everything.matches(_entry("3", 1, media=()), HANDLE)
    assert everything.matches(_entry("4", 1, author="other_user"), HANDLE)
    assert everything.matches(_entry("5", 1, reply_to="other_user"), HANDLE)
    assert not ProfileFilter(photos=False, videos=False, gifs=False).wants_anything


def test_date_range_is_inclusive() -> None:
    wanted = ProfileFilter(since=date(2026, 11, 10), until=date(2026, 11, 20))
    assert wanted.matches(_entry("3", 15), HANDLE)
    assert not wanted.matches(_entry("4", 5), HANDLE)
    assert not wanted.matches(_entry("5", 25), HANDLE)


# -- scanning ------------------------------------------------------------------------------


def test_scan_follows_cursors_to_the_end() -> None:
    lister = PagedLister(
        [
            TimelinePage(entries=(_entry("9", 29), _entry("8", 28)), cursor="c1"),
            TimelinePage(entries=(_entry("8", 28), _entry("7", 27, media=())), cursor="c2"),
            TimelinePage(entries=(_entry("6", 26),)),
        ]
    )
    result = _scan(lister, ProfileFilter())
    assert [e.id for e in result.matched] == ["9", "8", "6"]
    assert result.seen == 4  # the repeated post counts once
    assert result.complete and result.error is None
    assert lister.requests == [None, "c1", "c2"]
    assert result.links() == [PostLink("9", HANDLE), PostLink("8", HANDLE), PostLink("6", HANDLE)]


def test_scan_stops_at_the_limit() -> None:
    lister = PagedLister(
        [
            TimelinePage(entries=(_entry("9", 29), _entry("8", 28)), cursor="c1"),
            TimelinePage(entries=(_entry("7", 27),), cursor="c2"),
        ]
    )
    result = _scan(lister, ProfileFilter(limit=2))
    assert [e.id for e in result.matched] == ["9", "8"]
    assert lister.requests == [None] and not result.complete


def test_scan_stops_once_a_page_is_older_than_the_range() -> None:
    lister = PagedLister(
        [
            TimelinePage(entries=(_entry("9", 29), _entry("8", 20)), cursor="c1"),
            TimelinePage(entries=(_entry("7", 9), _entry("6", 8)), cursor="c2"),
            TimelinePage(entries=(_entry("5", 1),)),
        ]
    )
    result = _scan(lister, ProfileFilter(since=date(2026, 11, 15)))
    assert [e.id for e in result.matched] == ["9", "8"]
    assert lister.requests == [None, "c1"]


def test_failed_page_keeps_what_was_found() -> None:
    lister = PagedLister([TimelinePage(entries=(_entry("9", 29),), cursor="c1")], fail_at=1)
    result = _scan(lister, ProfileFilter())
    assert [e.id for e in result.matched] == ["9"]
    assert result.error and not result.complete


def test_repeated_cursor_ends_the_scan() -> None:
    page = TimelinePage(entries=(_entry("9", 29),), cursor="same")
    lister = PagedLister([page, TimelinePage(entries=(_entry("8", 28),), cursor="same")])
    result = _scan(lister, ProfileFilter())
    assert lister.requests == [None, "same"] and result.complete


def test_cancelled_scan_stops() -> None:
    lister = PagedLister([TimelinePage(entries=(_entry("9", 29),), cursor="c1")])
    cancel = threading.Event()
    cancel.set()
    result = scan_profile(lister, HANDLE, ProfileFilter(), cancel=cancel, pause=0)  # type: ignore[arg-type]
    assert result.stopped and result.matched == [] and lister.requests == []


# -- library lookup ------------------------------------------------------------------------


def test_repository_states(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "library.db")
    repository.enqueue([PostLink("1"), PostLink("2"), PostLink("3")], "profile")
    repository.mark("2", LinkState.ARCHIVED)
    repository.mark("3", LinkState.DISMISSED)
    states = repository.states(["1", "2", "3", "4", "2"])
    assert states == {"1": LinkState.PENDING, "2": LinkState.ARCHIVED, "3": LinkState.DISMISSED}
    repository.close()
