# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Export the library to one file, and bring another library in, merged or in its place.

An export is a zip file: the manifest (see yamori.storage.library_format) and the media files
of every post, stored without compression since they are compressed already. Another copy of
Yamori's data folder can be imported directly too, by picking its `library.sqlite3`.

What comes in is never trusted: the manifest is read in a parser worker and checked again
here, and each media file is copied only if a post refers to it by a well-formed name and its
content is the kind of file that name promises. Paths are always built by us from checked
keys and names; nothing in the zip decides where a file lands.
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
import zipfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import IO, Final, Protocol

from pydantic import ValidationError

from yamori.domain.models import Source
from yamori.isolation.contract import IsolationError, Parser, TaskFailedError
from yamori.storage.library_format import (
    MANIFEST_NAME,
    SUFFIX,
    ExportedPost,
    FileRef,
    FileRole,
    LibraryManifest,
    referenced_files,
)
from yamori.storage.media_store import MediaStore, StagingArea
from yamori.storage.repository import LinkState, MergeCounts, Repository

log = logging.getLogger(__name__)

DATABASE_NAME: Final = "library.sqlite3"
_MANIFEST_LIMIT: Final = 256 << 20
_DATABASE_LIMIT: Final = 1 << 30
_PARSE_TIMEOUT_S: Final = 300.0
_DISK_RESERVE: Final = 256 << 20
_KEY_CHARS: Final = frozenset("p0123456789")

Progress = Callable[[int, int], None]


class LibraryTransferError(Exception):
    """The export or import could not be done; the message is meant for the user."""


# -- export ------------------------------------------------------------------------------------


class DateField(StrEnum):
    SAVED = "saved"
    POSTED = "posted"


@dataclass(frozen=True, slots=True)
class ExportOptions:
    favorites_only: bool = False
    folder: str | None = None
    """Only the posts in the folder of this name."""
    sources: frozenset[Source] = frozenset(Source)
    dated_by: DateField = DateField.SAVED
    since: date | None = None
    until: date | None = None
    photos: bool = True
    """Photos and GIFs (as animated pictures, or MP4 where they couldn't be converted)."""
    videos: bool = True
    """Videos, and the still frames shown before they play."""
    queue: bool = True
    """Links not downloaded yet, and the posts deleted from the library (so they stay gone)."""
    boards: bool = True
    part_bytes: int | None = None
    """Split into files of about this size; None writes one file."""

    def keeps_post(self, item: ExportedPost, folder_posts: frozenset[str]) -> bool:
        post = item.archived.post
        if self.favorites_only and not item.favorite:
            return False
        if self.folder is not None and item.archived.id not in folder_posts:
            return False
        if post.source not in self.sources:
            return False
        moment = item.archived.archived_at if self.dated_by is DateField.SAVED else post.created_at
        day = moment.astimezone().date()
        if self.since is not None and day < self.since:
            return False
        return self.until is None or day <= self.until

    def keeps_file(self, ref: FileRef) -> bool:
        if ref.role is FileRole.PROFILE:
            return True
        if ref.role in {FileRole.VIDEO, FileRole.POSTER}:
            return self.videos
        return self.photos  # photos and GIFs


@dataclass(frozen=True, slots=True)
class LibraryCatalog:
    """The library's portable form plus the size of every file, measured once."""

    manifest: LibraryManifest
    sizes: dict[tuple[str, str], int]  # (post key, file name) -> bytes; missing files left out

    def folder_posts(self, name: str | None) -> frozenset[str]:
        if name is None:
            return frozenset()
        folded = name.casefold()
        return frozenset(
            key for f in self.manifest.folders if f.name.casefold() == folded for key in f.posts
        )


def catalog_library(repository: Repository, store: MediaStore) -> LibraryCatalog:
    manifest = repository.snapshot()
    sizes: dict[tuple[str, str], int] = {}
    for item in manifest.posts:
        key = item.archived.id
        for ref in referenced_files(item.archived.post):
            path = store.file(key, ref.name)
            if path is not None:
                with suppress(OSError):
                    sizes[(key, ref.name)] = path.stat().st_size
    return LibraryCatalog(manifest, sizes)


@dataclass(frozen=True, slots=True)
class ExportPlan:
    catalog: LibraryCatalog
    options: ExportOptions
    parts: tuple[tuple[ExportedPost, ...], ...]
    size: int
    """Bytes of media, roughly the size of the export."""

    @property
    def posts(self) -> int:
        return sum(len(part) for part in self.parts)

    @property
    def empty(self) -> bool:
        options, manifest = self.options, self.catalog.manifest
        return (
            not self.posts
            and not (options.queue and manifest.links)
            and not (options.boards and manifest.boards)
        )


def plan_export(catalog: LibraryCatalog, options: ExportOptions) -> ExportPlan:
    """Which posts go into which file, and about how big the export gets."""
    members = catalog.folder_posts(options.folder)
    chosen = [p for p in catalog.manifest.posts if options.keeps_post(p, members)]
    parts: list[list[ExportedPost]] = [[]]
    part_size = total = 0
    for item in chosen:
        size = _post_size(catalog, item, options)
        if options.part_bytes and parts[-1] and part_size + size > options.part_bytes:
            parts.append([])
            part_size = 0
        parts[-1].append(item)
        part_size += size
        total += size
    return ExportPlan(catalog, options, tuple(tuple(p) for p in parts), total)


def _post_size(catalog: LibraryCatalog, item: ExportedPost, options: ExportOptions) -> int:
    key = item.archived.id
    return sum(
        catalog.sizes.get((key, ref.name), 0)
        for ref in referenced_files(item.archived.post)
        if options.keeps_file(ref)
    )


@dataclass(frozen=True, slots=True)
class ExportSummary:
    paths: tuple[Path, ...]
    posts: int
    files: int
    size: int


def export_library(
    plan: ExportPlan,
    store: MediaStore,
    destination: Path,
    *,
    progress: Progress = lambda _done, _total: None,
) -> ExportSummary:
    """Write `plan` to `destination`, or to numbered files next to it if it is split.

    Every file is a complete export of its own posts and imports on its own. Files are
    written under a temporary name and renamed once all of them are done.
    """
    if destination.suffix != SUFFIX:
        destination = destination.with_name(destination.name + SUFFIX)
    count = len(plan.parts)
    targets = [
        destination
        if count == 1
        else destination.with_name(f"{destination.stem}-{index}-of-{count}{SUFFIX}")
        for index in range(1, count + 1)
    ]
    partials = [target.with_name(f".{target.name}.part") for target in targets]
    exported = {item.archived.id for part in plan.parts for item in part}
    total, done, files = plan.posts, 0, 0
    try:
        for index, (part, partial) in enumerate(zip(plan.parts, partials, strict=True)):
            manifest = _part_manifest(plan, part, exported, first=index == 0)
            with zipfile.ZipFile(partial, "w", allowZip64=True) as archive:
                archive.writestr(
                    MANIFEST_NAME, manifest.model_dump_json(indent=1), zipfile.ZIP_DEFLATED
                )
                for item in part:
                    key = item.archived.id
                    for ref in referenced_files(item.archived.post):
                        path = store.file(key, ref.name) if plan.options.keeps_file(ref) else None
                        if path is not None:
                            archive.write(path, f"posts/{key}/{ref.name}", zipfile.ZIP_STORED)
                            files += 1
                    done += 1
                    progress(done, total)
            partial.chmod(0o600)
        for partial, target in zip(partials, targets, strict=True):
            partial.replace(target)
    except BaseException:
        for partial in partials:
            partial.unlink(missing_ok=True)
        raise
    size = sum(target.stat().st_size for target in targets)
    return ExportSummary(tuple(targets), total, files, size)


def _part_manifest(
    plan: ExportPlan, part: Sequence[ExportedPost], exported: set[str], *, first: bool
) -> LibraryManifest:
    """The index of one file: its posts, their links and folders; the rest goes in the first.

    Links of posts that are in no file are left out, or importing would mark those posts
    for download. Board pins skip the posts the options left out, so a board sync after
    importing finds those as new pins and fetches them.
    """
    manifest, options = plan.catalog.manifest, plan.options
    left_out = {item.archived.id for item in manifest.posts} - exported
    keys = {item.archived.id for item in part}
    links = [link for link in manifest.links if link.post_id in keys]
    if first and options.queue:
        links += [
            link
            for link in manifest.links
            if link.post_id not in exported and link.state is not LinkState.ARCHIVED
        ]
    folders = [
        folder.model_copy(update={"posts": tuple(k for k in folder.posts if k in keys)})
        for folder in manifest.folders
        if (first and options.folder is None) or any(k in keys for k in folder.posts)
    ]
    boards = (
        [
            board.model_copy(
                update={"pins": tuple(pin for pin in board.pins if pin.post_id not in left_out)}
            )
            for board in manifest.boards
        ]
        if first and options.boards
        else []
    )
    return LibraryManifest(
        exported_at=manifest.exported_at,
        posts=tuple(part),
        links=tuple(links),
        folders=tuple(folders),
        boards=tuple(boards),
    )


# -- sources -----------------------------------------------------------------------------------


class LibrarySource(Protocol):
    @property
    def label(self) -> str: ...

    def read_manifest(self, parser: Parser) -> LibraryManifest: ...

    @contextmanager
    def open(self, key: str, name: str) -> Iterator[IO[bytes] | None]: ...

    def size(self, key: str, name: str) -> int: ...

    def close(self) -> None: ...


class ExportFile:
    """A `.yamori` file."""

    def __init__(self, path: Path) -> None:
        self.label = path.name
        try:
            self._zip = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile) as exc:
            raise LibraryTransferError("This file is not a Yamori library export.") from exc
        self._entries = {info.filename: info for info in self._zip.infolist()}

    def read_manifest(self, parser: Parser) -> LibraryManifest:
        info = self._entries.get(MANIFEST_NAME)
        if info is None:
            raise LibraryTransferError("This file is not a Yamori library export.")
        if info.file_size > _MANIFEST_LIMIT:
            raise LibraryTransferError("The library's index is too large to read.")
        try:
            with self._zip.open(info) as handle:
                body = handle.read(_MANIFEST_LIMIT + 1)
        except (OSError, zipfile.BadZipFile, ValueError) as exc:
            raise LibraryTransferError("The library file is damaged.") from exc
        if len(body) > _MANIFEST_LIMIT:
            raise LibraryTransferError("The library's index is too large to read.")
        return _parsed(parser, "library.manifest", body)

    @contextmanager
    def open(self, key: str, name: str) -> Iterator[IO[bytes] | None]:
        info = self._entries.get(f"posts/{key}/{name}")
        if info is None or info.is_dir():
            yield None
            return
        with self._zip.open(info) as handle:
            yield handle

    def size(self, key: str, name: str) -> int:
        info = self._entries.get(f"posts/{key}/{name}")
        return info.file_size if info is not None else 0

    def close(self) -> None:
        self._zip.close()


class DataFolder:
    """Another copy of Yamori's data folder: `library.sqlite3` and `posts/` next to it."""

    def __init__(self, database: Path) -> None:
        self.label = str(database.parent)
        self._database = database
        self._posts = database.parent / "posts"
        wal = database.with_name(database.name + "-wal")
        if wal.exists() and wal.stat().st_size > 0:
            raise LibraryTransferError(
                "That library is still open in another Yamori, or it wasn't closed properly. "
                "Start and quit that Yamori once, then try again."
            )

    def read_manifest(self, parser: Parser) -> LibraryManifest:
        try:
            with _open_regular(self._database) as handle:
                body = handle.read(_DATABASE_LIMIT + 1)
        except OSError as exc:
            raise LibraryTransferError(f"Couldn't read {self._database.name}: {exc}") from exc
        if len(body) > _DATABASE_LIMIT:
            raise LibraryTransferError("That library database is too large to read.")
        exported_at = datetime.now(UTC).isoformat()
        return _parsed(parser, "library.database", body, {"exported_at": exported_at})

    @contextmanager
    def open(self, key: str, name: str) -> Iterator[IO[bytes] | None]:
        try:
            handle = _open_regular(self._posts / key / name, folder=self._posts / key)
        except OSError:
            yield None
            return
        with handle:
            yield handle

    def size(self, key: str, name: str) -> int:
        try:
            info = (self._posts / key / name).lstat()
        except OSError:
            return 0
        return info.st_size if stat.S_ISREG(info.st_mode) else 0

    def close(self) -> None:
        pass


def open_source(path: Path) -> LibrarySource:
    """The library at `path`: an export file, or a `library.sqlite3` in a data folder."""
    if path.is_dir():
        path = path / DATABASE_NAME
    if path.name == DATABASE_NAME:
        return DataFolder(path)
    return ExportFile(path)


def _open_regular(path: Path, folder: Path | None = None) -> IO[bytes]:
    """Open a plain file without following symlinks, in it or in its folder."""
    if folder is not None and (folder.is_symlink() or folder.parent.is_symlink()):
        raise OSError("symlinked folder")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _parsed(
    parser: Parser, task: str, body: bytes, args: dict[str, str] | None = None
) -> LibraryManifest:
    try:
        reply = parser.run(task, body, args=args, timeout=_PARSE_TIMEOUT_S)
    except TaskFailedError as exc:
        raise LibraryTransferError(exc.message) from exc
    except IsolationError as exc:
        raise LibraryTransferError(f"Couldn't read the library: {exc}") from exc
    try:
        return LibraryManifest.model_validate_json(reply.payload)
    except ValidationError as exc:
        raise LibraryTransferError("The library could not be read.") from exc


# -- import ------------------------------------------------------------------------------------


@dataclass(slots=True)
class ImportSummary:
    added: int = 0
    already: int = 0
    skipped: int = 0
    """Posts left out because they were being downloaded at that moment."""
    files: int = 0
    missing_files: int = 0
    merged: MergeCounts = field(default_factory=MergeCounts)
    backup: Path | None = None


def plan_import(manifest: LibraryManifest, existing: set[str]) -> tuple[int, int]:
    """How many posts would be new, and how many the library has already."""
    new = sum(item.archived.id not in existing for item in manifest.posts)
    return new, len(manifest.posts) - new


def import_library(
    source: LibrarySource,
    manifest: LibraryManifest,
    repository: Repository,
    store: MediaStore,
    *,
    max_file_bytes: int,
    replace_into: Path | None = None,
    busy: set[str] | frozenset[str] = frozenset(),
    progress: Progress = lambda _done, _total: None,
) -> ImportSummary:
    """Bring `manifest` and its files in. With `replace_into`, the current library is moved
    there first (database copy and post folders), and the library starts out empty.
    """
    summary = ImportSummary()
    existing = set() if replace_into is not None else repository.post_keys()
    wanted = [
        item
        for item in manifest.posts
        if item.archived.id not in existing and item.archived.id not in busy
    ]
    summary.already = sum(item.archived.id in existing for item in manifest.posts)
    summary.skipped = sum(
        item.archived.id in busy and item.archived.id not in existing for item in manifest.posts
    )
    needed = sum(
        source.size(item.archived.id, name)
        for item in wanted
        for name, _, _ in referenced_files(item.archived.post)
    )
    free = shutil.disk_usage(store.root).free
    if needed + _DISK_RESERVE > free:
        raise LibraryTransferError(
            f"Not enough free space: the library needs about {needed >> 20} MB, "
            f"{max(free - _DISK_RESERVE, 0) >> 20} MB are free."
        )

    if replace_into is not None:
        repository.backup_to(replace_into / DATABASE_NAME)
        store.retire_all(replace_into / "posts")
        repository.clear()
        summary.backup = replace_into

    added: set[str] = set()
    for done, item in enumerate(wanted, start=1):
        key = item.archived.id
        if not set(key) <= _KEY_CHARS:
            continue  # checked by the model already; paths are built from it below
        with store.staging(key, max_file_bytes) as area:
            for name, allowed, _ in referenced_files(item.archived.post):
                copied = _copy_in(source, area, key, name, allowed, max_file_bytes)
                summary.files += copied
                summary.missing_files += not copied
            area.write_sidecar(
                {
                    "schema": 1,
                    "source_url": item.archived.post.url,
                    "archive": item.archived.model_dump(mode="json"),
                    "raw": {},
                    "imported_from": source.label[:200],
                }
            )
        added.add(key)
        progress(done, len(wanted))
    summary.added = len(added)
    summary.merged = repository.merge(manifest, added)
    return summary


def _copy_in(
    source: LibrarySource,
    area: StagingArea,
    key: str,
    name: str,
    allowed: frozenset[str],
    max_bytes: int,
) -> bool:
    try:
        with source.open(key, name) as handle:
            return handle is not None and area.receive(handle, name, allowed, max_bytes)
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        log.info("Left out %s of %s: %s", name, key, exc)
        return False
