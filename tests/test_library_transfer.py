# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import json
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import InProcessParser
from yamori.domain.links import PostLink
from yamori.domain.models import ArchivedPost, Author, MediaItem, MediaKind, Post, Source
from yamori.services.library_transfer import (
    DateField,
    ExportOptions,
    LibraryTransferError,
    catalog_library,
    export_library,
    import_library,
    open_source,
    plan_export,
    plan_import,
)
from yamori.storage.library_format import MANIFEST_NAME
from yamori.storage.media_store import MediaStore
from yamori.storage.repository import LinkState, Repository

PARSER = InProcessParser()
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 60
LIMIT = 1 << 20


class Library:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.repository = Repository(root / "library.sqlite3")
        self.store = MediaStore(root / "posts", None)  # type: ignore[arg-type]

    def add(self, key: str, *, text: str = "hello", video: bool = False) -> ArchivedPost:
        media = [
            MediaItem(kind=MediaKind.PHOTO, url="https://pbs.twimg.com/a.jpg", file="media_01.jpg")
        ]
        if video:
            media.append(
                MediaItem(
                    kind=MediaKind.VIDEO, url="https://video.twimg.com/v.mp4", file="media_02.mp4"
                )
            )
        post = Post(
            id=key,
            author=Author(id="1", handle="example_user", name="Example", avatar_file="avatar.jpg"),
            text=text,
            created_at=datetime(2026, 11, 1, tzinfo=UTC),
            media=tuple(media),
        )
        archived = ArchivedPost(post=post, archived_at=datetime.now(UTC), provider="x-embed")
        with self.store.staging(key, LIMIT) as area:
            (area.path / "media_01.jpg").write_bytes(JPEG)
            (area.path / "avatar.jpg").write_bytes(JPEG)
            if video:
                (area.path / "media_02.mp4").write_bytes(MP4)
            area.write_sidecar({"schema": 1, "archive": archived.model_dump(mode="json")})
        self.repository.enqueue([PostLink(key, "example_user")], "manual")
        self.repository.mark(key, LinkState.ARCHIVED)
        self.repository.save_post(archived)
        return archived

    def close(self) -> None:
        self.repository.close()


@pytest.fixture
def mine(tmp_path: Path) -> Any:
    library = Library(tmp_path / "mine")
    yield library
    library.close()


@pytest.fixture
def theirs(tmp_path: Path) -> Any:
    library = Library(tmp_path / "theirs")
    library.add("100", video=True)
    library.add("200")
    library.repository.set_favorite(["200"], True)
    folder = library.repository.create_folder("Cats")
    library.repository.add_to_folder(folder.id, ["100", "200"])
    library.repository.enqueue([PostLink("300")], "manual")
    library.repository.mark("300", LinkState.FAILED, "HTTP 503")
    board = library.repository.follow_board("https://www.pinterest.com/example/cats/", "Cats")
    library.repository.record_board_check(board.id, ["p5"], complete=True, name="Cats")
    yield library
    library.close()


def _export(library: Library, tmp_path: Path, **options: Any) -> Path:
    plan = plan_export(catalog_library(library.repository, library.store), ExportOptions(**options))
    return export_library(plan, library.store, tmp_path / "out.yamori").paths[0]


def _import(target: Library, path: Path, **options: Any) -> Any:
    source = open_source(path)
    try:
        manifest = source.read_manifest(PARSER)
        return import_library(
            source, manifest, target.repository, target.store, max_file_bytes=LIMIT, **options
        )
    finally:
        source.close()


def test_round_trip_into_an_empty_library(theirs: Library, mine: Library, tmp_path: Path) -> None:
    path = _export(theirs, tmp_path)
    with zipfile.ZipFile(path) as archive:
        assert sorted(archive.namelist()) == [
            "posts/100/avatar.jpg",
            "posts/100/media_01.jpg",
            "posts/100/media_02.mp4",
            "posts/200/avatar.jpg",
            "posts/200/media_01.jpg",
            MANIFEST_NAME,
        ]

    summary = _import(mine, path)

    assert (summary.added, summary.files, summary.missing_files) == (2, 5, 0)
    entries = {e.id: e for e in mine.repository.entries()}
    assert set(entries) == {"100", "200"}
    assert entries["200"].favorite and not entries["100"].favorite
    assert mine.store.file("100", "media_02.mp4") is not None
    assert (mine.store.folder("100") / "media_02.mp4").read_bytes() == MP4
    assert [f.name for f in mine.repository.folders()] == ["Cats"]
    assert all(e.folders for e in entries.values())
    states = mine.repository.states(["100", "300"])
    assert states == {"100": LinkState.ARCHIVED, "300": LinkState.FAILED}
    [board] = mine.repository.boards()
    assert (board.name, board.pins) == ("Cats", 1)


def test_merge_keeps_what_is_here(theirs: Library, mine: Library, tmp_path: Path) -> None:
    mine.add("200", text="my own copy")
    mine.repository.create_folder("cats")  # same folder, other spelling
    path = _export(theirs, tmp_path)

    source = open_source(path)
    manifest = source.read_manifest(PARSER)
    source.close()
    assert plan_import(manifest, mine.repository.post_keys()) == (1, 1)

    summary = _import(mine, path)
    assert (summary.added, summary.already) == (1, 1)
    kept = mine.repository.post("200")
    assert kept is not None and kept.post.text == "my own copy"
    entries = {e.id: e for e in mine.repository.entries()}
    assert entries["200"].favorite  # favorites are combined
    assert len(mine.repository.folders()) == 1
    assert all(len(e.folders) == 1 for e in entries.values())


def test_replace_moves_the_old_library_aside(
    theirs: Library, mine: Library, tmp_path: Path
) -> None:
    mine.add("999")
    mine.repository.create_folder("Old")
    backup = mine.root / "replaced-test"

    summary = _import(mine, _export(theirs, tmp_path), replace_into=backup)

    assert summary.backup == backup and summary.added == 2
    assert mine.repository.post_keys() == {"100", "200"}
    assert [f.name for f in mine.repository.folders()] == ["Cats"]
    assert mine.repository.states(["999"]) == {}
    assert (backup / "posts" / "999" / "media_01.jpg").read_bytes() == JPEG
    old = Repository(backup / "library.sqlite3")
    assert old.post_keys() == {"999"}
    old.close()


def test_import_from_another_data_folder(theirs: Library, mine: Library) -> None:
    theirs.repository.close()  # a closed library leaves no write-ahead log behind
    summary = _import(mine, theirs.root / "library.sqlite3")
    theirs.repository = Repository(theirs.root / "library.sqlite3")
    assert summary.added == 2 and summary.files == 5
    assert [f.name for f in mine.repository.folders()] == ["Cats"]


def test_open_data_folder_is_refused(theirs: Library) -> None:
    (theirs.root / "library.sqlite3-wal").write_bytes(b"x")
    with pytest.raises(LibraryTransferError):
        open_source(theirs.root / "library.sqlite3")


def test_symlinked_files_are_not_followed(theirs: Library, mine: Library, tmp_path: Path) -> None:
    secret = tmp_path / "secret.jpg"
    secret.write_bytes(JPEG + b"secret")
    target = theirs.store.folder("200") / "media_01.jpg"
    target.unlink()
    target.symlink_to(secret)
    theirs.repository.close()
    summary = _import(mine, theirs.root / "library.sqlite3")
    theirs.repository = Repository(theirs.root / "library.sqlite3")
    assert summary.missing_files == 1
    assert mine.store.file("200", "media_01.jpg") is None


def test_busy_posts_are_skipped(theirs: Library, mine: Library, tmp_path: Path) -> None:
    summary = _import(mine, _export(theirs, tmp_path), busy={"100"})
    assert (summary.added, summary.skipped) == (1, 1)
    # Its link said "archived", but the post didn't come along, so it is fetched again.
    assert mine.repository.states(["100"]) == {"100": LinkState.PENDING}
    assert "100" not in mine.repository.post_keys()


def _hostile_export(tmp_path: Path, theirs: Library, extra: dict[str, bytes]) -> Path:
    clean = _export(theirs, tmp_path)
    path = tmp_path / "hostile.yamori"
    with zipfile.ZipFile(clean) as source, zipfile.ZipFile(path, "w") as target:
        for name in source.namelist():
            if name not in extra:
                target.writestr(name, source.read(name))
        for name, data in extra.items():
            target.writestr(name, data)
    return path


def test_files_are_checked_and_paths_ignored(
    theirs: Library, mine: Library, tmp_path: Path
) -> None:
    path = _hostile_export(
        tmp_path,
        theirs,
        {
            "posts/100/media_02.mp4": JPEG,  # a picture where a video should be
            "posts/200/media_01.jpg": b"#!/bin/sh\necho hi\n",
            "../escape.jpg": JPEG,
            "posts/100/../../escape2.jpg": JPEG,
            "posts/100/extra.jpg": JPEG,
        },
    )
    summary = _import(mine, path)
    assert summary.added == 2 and summary.missing_files == 2
    assert mine.store.file("100", "media_02.mp4") is None
    assert mine.store.file("200", "media_01.jpg") is None
    assert not (mine.store.folder("100") / "extra.jpg").exists()
    assert not list(tmp_path.rglob("escape*.jpg"))


@pytest.mark.parametrize(
    "manifest",
    [
        b"not json",
        b'{"format": "something-else", "version": 1}',
        b'{"format": "yamori-library", "version": 99}',
    ],
)
def test_bad_manifests_are_refused(theirs: Library, tmp_path: Path, manifest: bytes) -> None:
    path = _hostile_export(tmp_path, theirs, {MANIFEST_NAME: manifest})
    with pytest.raises(LibraryTransferError):
        open_source(path).read_manifest(PARSER)


def test_manifest_naming_a_path_is_refused(theirs: Library, tmp_path: Path) -> None:
    clean = _export(theirs, tmp_path)
    with zipfile.ZipFile(clean) as archive:
        manifest = json.loads(archive.read(MANIFEST_NAME))
    manifest["posts"][0]["archived"]["post"]["media"][0]["file"] = "../../.bashrc"
    path = _hostile_export(tmp_path, theirs, {MANIFEST_NAME: json.dumps(manifest).encode()})
    with pytest.raises(LibraryTransferError):
        open_source(path).read_manifest(PARSER)


def test_not_a_zip(tmp_path: Path) -> None:
    path = tmp_path / "x.yamori"
    path.write_bytes(b"hello")
    with pytest.raises(LibraryTransferError):
        open_source(path)


# -- export options --------------------------------------------------------------------------


def _names(path: Path) -> set[str]:
    with zipfile.ZipFile(path) as archive:
        return set(archive.namelist())


def _manifest(path: Path) -> dict[str, Any]:
    with zipfile.ZipFile(path) as archive:
        data: dict[str, Any] = json.loads(archive.read(MANIFEST_NAME))
    return data


def test_favorites_without_videos(theirs: Library, tmp_path: Path) -> None:
    path = _export(theirs, tmp_path, favorites_only=True, videos=False, queue=False)
    assert _names(path) == {MANIFEST_NAME, "posts/200/avatar.jpg", "posts/200/media_01.jpg"}
    manifest = _manifest(path)
    assert [p["archived"]["post"]["id"] for p in manifest["posts"]] == ["200"]
    assert [link["post_id"] for link in manifest["links"]] == ["200"]


def test_videos_left_out_but_post_kept(theirs: Library, mine: Library, tmp_path: Path) -> None:
    summary = _import(mine, _export(theirs, tmp_path, videos=False))
    assert summary.added == 2 and summary.missing_files == 1
    assert mine.store.file("100", "media_02.mp4") is None


def test_folder_and_date_filters(theirs: Library, tmp_path: Path) -> None:
    catalog = catalog_library(theirs.repository, theirs.store)
    assert plan_export(catalog, ExportOptions(folder="cats")).posts == 2
    assert plan_export(catalog, ExportOptions(folder="Dogs")).posts == 0
    november = ExportOptions(
        dated_by=DateField.POSTED, since=date(2026, 11, 1), until=date(2026, 11, 1)
    )
    assert plan_export(catalog, november).posts == 2
    assert plan_export(catalog, ExportOptions(since=date(2030, 1, 1))).posts == 0
    assert plan_export(catalog, ExportOptions(sources=frozenset({Source.PINTEREST}))).posts == 0


def test_split_parts_import_one_by_one(theirs: Library, mine: Library, tmp_path: Path) -> None:
    catalog = catalog_library(theirs.repository, theirs.store)
    plan = plan_export(catalog, ExportOptions(part_bytes=150))
    summary = export_library(plan, theirs.store, tmp_path / "split.yamori")
    assert [p.name for p in summary.paths] == ["split-1-of-2.yamori", "split-2-of-2.yamori"]
    first, second = (_manifest(p) for p in summary.paths)
    assert first["boards"] and not second["boards"]
    assert {link["post_id"] for link in second["links"]} == {"200"}

    _import(mine, summary.paths[0])
    # The second part's post is not in the library yet, and nothing marked it for download.
    assert mine.repository.post_keys() == {"100"}
    assert "200" not in mine.repository.states(["200"])
    _import(mine, summary.paths[1])
    assert mine.repository.post_keys() == {"100", "200"}
    entries = {e.id: e for e in mine.repository.entries()}
    assert entries["200"].favorite and entries["200"].folders


def test_nothing_to_export(theirs: Library) -> None:
    catalog = catalog_library(theirs.repository, theirs.store)
    plan = plan_export(catalog, ExportOptions(favorites_only=True, folder="Nope", queue=False,
                                              boards=False))  # fmt: skip
    assert plan.posts == 0 and plan.empty
