# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The portable form of a library: what an export holds besides the media files.

A library export is a zip file (`.yamori`) with `yamori-library.json` (this manifest) and
`posts/<key>/<file>` for every media file the posts refer to. The same manifest can also be
read straight from another copy of Yamori's `library.sqlite3`.

Both come from outside, so they are read in a parser worker (see yamori.isolation) and checked
against these models again in the app.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Final, Literal, NamedTuple

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from yamori.domain.models import ArchivedPost, Handle, MediaKind, Post, RemoteUrl
from yamori.storage.repository import MAX_FOLDER_NAME, SCHEMA_VERSION, LinkState

log = logging.getLogger(__name__)

FORMAT: Final = "yamori-library"
VERSION: Final = 1
MANIFEST_NAME: Final = "yamori-library.json"
SUFFIX: Final = ".yamori"

PostKey = Annotated[str, StringConstraints(pattern=r"^p?[0-9]{1,20}$")]
LinkKey = Annotated[str, StringConstraints(pattern=r"^(?:p?[0-9]{1,20}|s[A-Za-z0-9]{4,16})$")]
FolderName = Annotated[str, StringConstraints(min_length=1, max_length=MAX_FOLDER_NAME)]
Note = Annotated[str, StringConstraints(max_length=2_000)]


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ExportedPost(_Strict):
    archived: ArchivedPost
    favorite: bool = False


class ExportedLink(_Strict):
    post_id: LinkKey
    handle: Handle | None = None
    source: Annotated[str, StringConstraints(pattern=r"^[a-z_]{1,20}$")]
    state: LinkState
    error: Note | None = None
    attempts: int = Field(default=0, ge=0)
    discovered_at: AwareDatetime
    updated_at: AwareDatetime


class ExportedFolder(_Strict):
    name: FolderName
    posts: tuple[PostKey, ...] = ()


class ExportedBoardPin(_Strict):
    post_id: PostKey
    seen_at: AwareDatetime
    removed_at: AwareDatetime | None = None


class ExportedBoard(_Strict):
    url: RemoteUrl
    name: FolderName
    folder: FolderName | None = None
    followed_at: AwareDatetime
    checked_at: AwareDatetime | None = None
    error: Note | None = None
    pins: tuple[ExportedBoardPin, ...] = ()


class LibraryManifest(_Strict):
    format: Literal["yamori-library"] = FORMAT
    version: Literal[1] = VERSION
    exported_at: AwareDatetime
    posts: tuple[ExportedPost, ...] = ()
    links: tuple[ExportedLink, ...] = ()
    folders: tuple[ExportedFolder, ...] = ()
    boards: tuple[ExportedBoard, ...] = ()

    @model_validator(mode="after")
    def _unique_posts(self) -> LibraryManifest:
        keys = [p.archived.id for p in self.posts]
        if len(keys) != len(set(keys)):
            raise ValueError("a post is listed twice")
        return self


class FileRole(StrEnum):
    PROFILE = "profile"
    """Avatar and banner."""
    PHOTO = "photo"
    GIF = "gif"
    VIDEO = "video"
    POSTER = "poster"
    """The still frame shown for a video or GIF before it plays."""


class FileRef(NamedTuple):
    name: str
    allowed: frozenset[str]
    """The kinds of content the file may hold: "image", "video"."""
    role: FileRole


def referenced_files(post: Post) -> list[FileRef]:
    """Every local file a post refers to, each once, the quoted post's included."""
    found: dict[str, FileRef] = {}
    for ref in _references(post):
        found.setdefault(ref.name, ref)
    return list(found.values())


def _references(post: Post) -> Iterator[FileRef]:
    image, video = frozenset({"image"}), frozenset({"video"})
    for name in (post.author.avatar_file, post.author.banner_file):
        if name:
            yield FileRef(name, image, FileRole.PROFILE)
    for item in post.media:
        if item.file:
            if item.kind is MediaKind.PHOTO:
                yield FileRef(item.file, image, FileRole.PHOTO)
            elif item.kind is MediaKind.VIDEO:
                yield FileRef(item.file, video, FileRole.VIDEO)
            else:  # a GIF is an animated WebP, or the MP4 when it couldn't be converted
                yield FileRef(item.file, image | video, FileRole.GIF)
        if item.preview_file:
            yield FileRef(item.preview_file, image, FileRole.POSTER)
    if post.quoted is not None:
        yield from _references(post.quoted)


# -- reading a library database --------------------------------------------------------------


def manifest_from_connection(db: sqlite3.Connection, exported_at: datetime) -> LibraryManifest:
    """Everything in a Yamori library database. Rows that don't validate are left out."""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    has_favorite = "posts" in tables and any(
        row[1] == "favorite" for row in db.execute("PRAGMA table_info(posts)")
    )
    posts = list(_rows(db, tables, "posts", _post_query(has_favorite), _post))
    folders = list(_folders(db, tables))
    boards = list(_rows(db, tables, "boards", "SELECT * FROM boards ORDER BY id", _board(db)))
    links = list(_rows(db, tables, "links", "SELECT * FROM links ORDER BY discovered_at", _link))
    return LibraryManifest(
        exported_at=exported_at,
        posts=tuple(posts),
        links=tuple(links),
        folders=tuple(folders),
        boards=tuple(b for b in boards if b is not None),
    )


def _post_query(has_favorite: bool) -> str:
    favorite = "favorite" if has_favorite else "0 AS favorite"
    return f"SELECT post_id, document, {favorite} FROM posts ORDER BY archived_at"  # noqa: S608


def _rows(db: sqlite3.Connection, tables: set[str], table: str, query: str, build: Any) -> Any:
    if table not in tables:
        return
    for row in db.execute(query):
        try:
            item = build(row)
        except (ValidationError, ValueError, TypeError, KeyError, IndexError) as exc:
            log.info("Skipping a %s row that doesn't validate: %s", table, type(exc).__name__)
            continue
        if item is not None:
            yield item


def _post(row: sqlite3.Row) -> ExportedPost | None:
    archived = ArchivedPost.model_validate_json(row["document"])
    if archived.id != row["post_id"]:
        return None
    return ExportedPost(archived=archived, favorite=bool(row["favorite"]))


def _link(row: sqlite3.Row) -> ExportedLink:
    return ExportedLink(
        post_id=row["post_id"],
        handle=row["handle"],
        source=row["source"],
        state=row["state"],
        error=str(row["error"])[:2_000] if row["error"] else None,
        attempts=row["attempts"],
        discovered_at=row["discovered_at"],
        updated_at=row["updated_at"],
    )


def _folders(db: sqlite3.Connection, tables: set[str]) -> Iterator[ExportedFolder]:
    if "folders" not in tables:
        return
    members: dict[int, list[str]] = {}
    if "folder_posts" in tables:
        for row in db.execute("SELECT folder_id, post_id FROM folder_posts ORDER BY added_at"):
            members.setdefault(row["folder_id"], []).append(row["post_id"])
    for row in db.execute("SELECT id, name FROM folders ORDER BY name"):
        try:
            yield ExportedFolder(name=row["name"], posts=tuple(members.get(row["id"], ())))
        except ValidationError:
            log.info("Skipping a folder that doesn't validate")


def _board(db: sqlite3.Connection) -> Any:
    folders = {row["id"]: row["name"] for row in db.execute("SELECT id, name FROM folders")}

    def build(row: sqlite3.Row) -> ExportedBoard:
        pins = [
            ExportedBoardPin(
                post_id=pin["post_id"], seen_at=pin["seen_at"], removed_at=pin["removed_at"]
            )
            for pin in db.execute(
                "SELECT post_id, seen_at, removed_at FROM board_pins WHERE board_id = ?",
                (row["id"],),
            )
        ]
        return ExportedBoard(
            url=row["url"],
            name=row["name"],
            folder=folders.get(row["folder_id"]),
            followed_at=row["followed_at"],
            checked_at=row["checked_at"],
            error=row["error"],
            pins=tuple(pins),
        )

    return build


# -- parser worker tasks ---------------------------------------------------------------------


class ManifestError(ValueError):
    """The file is not a Yamori library, or one this version can't read."""


def read_manifest(body: bytes) -> tuple[dict[str, Any], bytes]:
    """Check an export's manifest. Runs in a parser worker; returns it in canonical form."""
    try:
        raw = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError("The library file is damaged") from exc
    if not isinstance(raw, dict) or raw.get("format") != FORMAT:
        raise ManifestError("This is not a Yamori library export")
    if raw.get("version") != VERSION:
        raise ManifestError("This library was exported by a newer Yamori")
    try:
        manifest = LibraryManifest.model_validate(raw)
    except ValidationError as exc:
        raise ManifestError(f"The library file has {exc.error_count()} invalid entries") from exc
    return _summary(manifest), manifest.model_dump_json().encode()


def read_database(body: bytes, exported_at: datetime) -> tuple[dict[str, Any], bytes]:
    """Read another Yamori's library database. Runs in a parser worker."""
    db = sqlite3.connect(":memory:")
    try:
        try:
            db.deserialize(_without_wal(body))
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA query_only = ON")
            (version,) = db.execute("PRAGMA user_version").fetchone()
            if version > SCHEMA_VERSION:
                raise ManifestError("This library belongs to a newer Yamori")
            manifest = manifest_from_connection(db, exported_at)
        except sqlite3.Error as exc:
            raise ManifestError("This is not a Yamori library database") from exc
    finally:
        db.close()
    return _summary(manifest), manifest.model_dump_json().encode()


def _without_wal(body: bytes) -> bytes:
    """The same database marked as using a rollback journal: a copy in memory can't use WAL.

    Bytes 18 and 19 of the header are the file format's write and read versions; 2 means WAL.
    """
    if len(body) >= 100 and body[:16] == b"SQLite format 3\x00" and body[18:20] == b"\x02\x02":
        return body[:18] + b"\x01\x01" + body[20:]
    return body


def _summary(manifest: LibraryManifest) -> dict[str, Any]:
    return {"posts": len(manifest.posts), "links": len(manifest.links)}
