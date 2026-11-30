# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import json
from typing import Any

import pytest

from tests.conftest import InProcessParser
from yamori.net.http import HttpStatusError
from yamori.services.updates import (
    RELEASES_PAGE,
    UpdateChecker,
    newer_release,
    parse_version,
    summarize_notes,
)


def _release(tag: str, **extra: Any) -> dict[str, Any]:
    return {"tag_name": tag, "html_url": f"{RELEASES_PAGE}tag/{tag}", "body": "", **extra}


class StubHttp:
    def __init__(self, payload: Any = None, error: Exception | None = None) -> None:
        self.payload, self.error = payload, error
        self.hosts: set[str] = set()

    def get_bytes(self, url: str, *, allowed_hosts: set[str], max_bytes: int) -> bytes:
        self.hosts = allowed_hosts
        if self.error is not None:
            raise self.error
        return json.dumps(self.payload).encode()


@pytest.mark.parametrize(
    ("text", "expected"),
    [("v1.2.3", (1, 2, 3)), ("1.0.0", (1, 0, 0)), (" v10.0.12 ", (10, 0, 12)),
     ("v1.2", None), ("v1.2.3-beta", None), ("latest", None)],
)  # fmt: skip
def test_parse_version(text: str, expected: tuple[int, int, int] | None) -> None:
    assert parse_version(text) == expected


def test_only_newer_releases_count() -> None:
    assert newer_release(_release("v1.0.0"), "1.0.0") is None
    assert newer_release(_release("v0.9.9"), "1.0.0") is None
    newer = newer_release(_release("v1.0.10"), "1.0.9")
    assert newer is not None
    assert newer.version == "1.0.10"
    assert newer.url == f"{RELEASES_PAGE}tag/v1.0.10"


def test_drafts_prereleases_and_junk_are_ignored() -> None:
    assert newer_release(_release("v2.0.0", prerelease=True), "1.0.0") is None
    assert newer_release(_release("v2.0.0", draft=True), "1.0.0") is None
    assert newer_release({"tag_name": 2}, "1.0.0") is None
    assert newer_release(["v2.0.0"], "1.0.0") is None


def test_a_foreign_link_is_replaced_by_our_releases_page() -> None:
    release = newer_release(_release("v2.0.0", html_url="https://evil.example/x"), "1.0.0")
    assert release is not None
    assert release.url == f"{RELEASES_PAGE}latest"


def test_notes_keep_the_first_paragraph_as_plain_text() -> None:
    body = "## Pinterest arrives\n\n**Pins** and boards, archived.\nNo login.\n\nMore below."
    assert summarize_notes(body) == "Pinterest arrives"
    assert summarize_notes("- **Pins** and `boards`\n- fixes") == "Pins and boards fixes"
    assert len(summarize_notes("word " * 200)) <= 280


def test_checker_asks_only_github_and_treats_404_as_no_release() -> None:
    http = StubHttp(_release("v1.1.0"))
    release = UpdateChecker(http, InProcessParser(), "1.0.0").check()
    assert release is not None
    assert http.hosts == {"api.github.com"}
    assert (
        UpdateChecker(
            StubHttp(error=HttpStatusError(404, "api.github.com")), InProcessParser()
        ).check()
        is None
    )
    with pytest.raises(HttpStatusError):
        UpdateChecker(
            StubHttp(error=HttpStatusError(500, "api.github.com")), InProcessParser()
        ).check()
