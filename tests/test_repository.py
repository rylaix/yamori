# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from yamori.domain.links import PostLink
from yamori.domain.models import ArchivedPost, Author, Post
from yamori.storage.repository import FolderNameError, LinkState, Repository


def _archived(post_id: str) -> ArchivedPost:
    post = Post(
        id=post_id,
        author=Author(id="1", handle="someone", name="Some One"),
        text="hello",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    return ArchivedPost(post=post, archived_at=datetime.now(UTC), provider="test")


def test_enqueue_is_idempotent(tmp_path: Path) -> None:
    repo = Repository(tmp_path / "db.sqlite3")
    assert len(repo.enqueue([PostLink("1"), PostLink("2")], "test")) == 2
    assert len(repo.enqueue([PostLink("2"), PostLink("3")], "test")) == 1
    assert repo.counts()[LinkState.PENDING] == 3


def test_deleted_posts_are_not_resurrected(tmp_path: Path) -> None:
    repo = Repository(tmp_path / "db.sqlite3")
    repo.enqueue([PostLink("1")], "test")
    repo.save_post(_archived("1"))
    repo.mark("1", LinkState.ARCHIVED)

    repo.delete_post("1")

    assert repo.post("1") is None
    assert repo.enqueue([PostLink("1")], "test") == []
    assert repo.counts()[LinkState.DISMISSED] == 1
    assert repo.links_in(LinkState.PENDING) == []


def test_mark_counts_attempts(tmp_path: Path) -> None:
    repo = Repository(tmp_path / "db.sqlite3")
    repo.enqueue([PostLink("1")], "test")
    repo.mark("1", LinkState.FAILED, "boom")
    repo.mark("1", LinkState.FAILED, "boom again")
    (record,) = repo.links()
    assert record.attempts == 2
    assert record.error == "boom again"


def test_favorites_and_folders(tmp_path: Path) -> None:
    repo = Repository(tmp_path / "db.sqlite3")
    for pid in ("1", "2", "3"):
        repo.save_post(_archived(pid))
    art = repo.create_folder("  Art   refs ")
    memes = repo.create_folder("Memes")

    repo.set_favorite(["1", "3"], True)
    repo.add_to_folder(art.id, ["1", "2", "999"])  # unknown ids are ignored
    repo.add_to_folder(memes.id, ["2"])
    repo.remove_from_folder(art.id, ["2"])

    entries = {e.id: e for e in repo.entries()}
    assert art.name == "Art refs"
    assert [e.favorite for e in (entries["1"], entries["2"], entries["3"])] == [True, False, True]
    assert entries["1"].folders == {art.id}
    assert entries["2"].folders == {memes.id}
    assert [e.id for e in repo.entries(["3"])] == ["3"]


def test_folder_names_are_validated(tmp_path: Path) -> None:
    repo = Repository(tmp_path / "db.sqlite3")
    repo.create_folder("Art")
    with pytest.raises(FolderNameError):
        repo.create_folder("art")  # case-insensitive uniqueness
    with pytest.raises(FolderNameError):
        repo.create_folder("   ")
    with pytest.raises(FolderNameError):
        repo.create_folder("x" * 61)


def test_deleting_folder_keeps_posts_and_deleting_posts_clears_memberships(tmp_path: Path) -> None:
    repo = Repository(tmp_path / "db.sqlite3")
    repo.save_post(_archived("1"))
    repo.save_post(_archived("2"))
    folder = repo.create_folder("Keep")
    repo.add_to_folder(folder.id, ["1", "2"])

    repo.delete_posts(["1"])
    assert [e.folders for e in repo.entries()] == [{folder.id}]

    repo.delete_folder(folder.id)
    assert [e.id for e in repo.entries()] == ["2"]
    assert repo.entries()[0].folders == frozenset()


def test_upgrades_a_version_1_library(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite3"
    legacy = sqlite3.connect(path)
    legacy.executescript(
        "CREATE TABLE links (post_id TEXT PRIMARY KEY, handle TEXT, source TEXT NOT NULL,"
        " state TEXT NOT NULL, error TEXT, attempts INTEGER NOT NULL DEFAULT 0,"
        " discovered_at TEXT NOT NULL, updated_at TEXT NOT NULL) STRICT;"
        "CREATE TABLE posts (post_id TEXT PRIMARY KEY, archived_at TEXT NOT NULL,"
        " document TEXT NOT NULL) STRICT; PRAGMA user_version = 1;"
    )
    archived = _archived("7")
    legacy.execute(
        "INSERT INTO posts VALUES (?, ?, ?)",
        ("7", archived.archived_at.isoformat(), archived.model_dump_json()),
    )
    legacy.commit()
    legacy.close()

    repo = Repository(path)

    (entry,) = repo.entries()
    assert entry.id == "7"
    assert entry.favorite is False
    repo.set_favorite(["7"], True)
    assert repo.entries()[0].favorite is True


def test_revive_brings_back_failed_and_only_on_request_deleted(tmp_path: Path) -> None:
    repo = Repository(tmp_path / "db.sqlite3")
    repo.enqueue([PostLink("1"), PostLink("2"), PostLink("3"), PostLink("4")], "test")
    repo.mark("1", LinkState.FAILED, "boom")
    repo.mark("2", LinkState.UNAVAILABLE, "gone")
    repo.mark("3", LinkState.DISMISSED)
    repo.mark("4", LinkState.ARCHIVED)

    assert repo.revive(["1", "2", "3", "4"]) == ["1", "2"]
    assert repo.revive(["3", "4"], deleted=True) == ["3"]
    assert {link.post_id for link in repo.links_in(LinkState.PENDING)} == {"1", "2", "3"}


def test_followed_boards_track_new_and_removed_pins(tmp_path: Path) -> None:
    repo = Repository(tmp_path / "db.sqlite3")
    existing = repo.create_folder("Art refs")
    board = repo.follow_board("https://www.pinterest.com/a/art-refs/", "Art refs")
    assert board.folder_id == existing.id  # a folder with that name is reused
    assert repo.follow_board(board.url, "Art refs").id == board.id

    assert repo.record_board_check(board.id, ["p1", "p2", "p3"], complete=True) == [
        "p1",
        "p2",
        "p3",
    ]
    # A partial check finds a new pin but cannot tell that the others are gone.
    assert repo.record_board_check(board.id, ["p4"], complete=False) == ["p4"]
    assert repo.boards()[0].removed == 0
    # A complete check without p2 and p3 marks them removed; nothing is deleted.
    assert repo.record_board_check(board.id, ["p1", "p4"], complete=True) == []
    (state,) = repo.boards()
    assert (state.pins, state.removed, state.error) == (4, 2, None)
    assert repo.removed_from_boards("p2") == ["Art refs"]
    # A pin that comes back is no longer removed.
    repo.record_board_check(board.id, ["p1", "p2", "p4"], complete=True)
    assert repo.boards()[0].removed == 1
    assert repo.board_folders("p2") == [existing.id]

    repo.record_board_error(board.id, "signed out")
    assert repo.boards()[0].error == "signed out"
    repo.unfollow_board(board.id)
    assert repo.boards() == []
    assert [f.name for f in repo.folders()] == ["Art refs"]
