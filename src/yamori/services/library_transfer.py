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
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Final, Protocol

from pydantic import ValidationError

from yamori.isolation.contract import IsolationError, Parser, TaskFailedError
from yamori.storage.library_format import (
    MANIFEST_NAME,
    SUFFIX,
    LibraryManifest,
    referenced_files,
)
from yamori.storage.media_store import MediaStore, StagingArea
from yamori.storage.repository import MergeCounts, Repository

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


@dataclass(frozen=True, slots=True)
class ExportSummary:
    path: Path
    posts: int
    files: int
    size: int


def export_library(
    repository: Repository,
    store: MediaStore,
    destination: Path,
    *,
    progress: Progress = lambda _done, _total: None,
) -> ExportSummary:
    """Write the whole library to `destination`, a `.yamori` file. Replaces it atomically."""
    if destination.suffix != SUFFIX:
        destination = destination.with_name(destination.name + SUFFIX)
    manifest = repository.snapshot()
    partial = destination.with_name(f".{destination.name}.part")
    files = 0
    try:
        with zipfile.ZipFile(partial, "w", allowZip64=True) as archive:
            archive.writestr(
                MANIFEST_NAME, manifest.model_dump_json(indent=1), zipfile.ZIP_DEFLATED
            )
            total = len(manifest.posts)
            for done, item in enumerate(manifest.posts, start=1):
                key = item.archived.id
                for name, _ in dict(referenced_files(item.archived.post)).items():
                    path = store.file(key, name)
                    if path is not None:
                        archive.write(path, f"posts/{key}/{name}", zipfile.ZIP_STORED)
                        files += 1
                progress(done, total)
        partial.chmod(0o600)
        partial.replace(destination)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return ExportSummary(destination, len(manifest.posts), files, destination.stat().st_size)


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
        for name, _ in dict(referenced_files(item.archived.post)).items()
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
            for name, allowed in dict(referenced_files(item.archived.post)).items():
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
