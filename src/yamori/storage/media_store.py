# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""On-disk layout of archived posts: `data/posts/<post id>/`, or `data/posts/p<pin id>/` for pins.

Each folder is self-contained: the media files, the author's avatar and banner, and
`post.json` with the normalized post and the provider's raw response. Folders are built in a
staging directory and swapped in atomically, so a crash never leaves a half-written post.

Downloaded bytes are trusted only after their magic number is checked. The file extension
comes from the actual content, never from the URL or server headers.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Final, Literal

from yamori.fsutil import atomic_write_json
from yamori.net.http import MEDIA_HOSTS, SafeHttpClient

log = logging.getLogger(__name__)

ContentClass = Literal["image", "video"]

SIDECAR_NAME: Final = "post.json"
_POST_ID: Final = re.compile(r"^p?[0-9]{1,20}$")  # "p" marks a Pinterest pin
_LOCAL_NAME: Final = re.compile(r"^[a-z0-9_]{1,48}\.[a-z0-9]{2,5}$")
_STAGING_MARK: Final = ".staging-"
_RETIRED_MARK: Final = ".retired-"


class UnexpectedContentError(ValueError):
    """Downloaded bytes are not the media type we asked for."""


@dataclass(frozen=True, slots=True)
class SniffedFormat:
    extension: str
    content: ContentClass


def sniff_format(header: bytes) -> SniffedFormat | None:
    if header.startswith(b"\xff\xd8\xff"):
        return SniffedFormat("jpg", "image")
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return SniffedFormat("png", "image")
    if header[:6] in {b"GIF87a", b"GIF89a"}:
        return SniffedFormat("gif", "image")
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return SniffedFormat("webp", "image")
    if header[4:8] == b"ftyp":
        return SniffedFormat("mov" if header[8:10] == b"qt" else "mp4", "video")
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return SniffedFormat("webm", "video")
    return None


def _check_post_id(post_id: str) -> str:
    if not _POST_ID.fullmatch(post_id):
        raise ValueError(f"invalid post id {post_id!r}")
    return post_id


class StagingArea:
    def __init__(self, path: Path, http: SafeHttpClient, max_bytes: int) -> None:
        self.path = path
        self._http = http
        self._max_bytes = max_bytes

    def download(self, url: str, stem: str, expected: ContentClass) -> str:
        """Fetch `url` into the staging folder; return the final local file name."""
        if not re.fullmatch(r"[a-z0-9_]{1,40}", stem):
            raise ValueError(f"invalid file stem {stem!r}")
        partial = self.path / f"{stem}.part"
        partial.unlink(missing_ok=True)
        try:
            self._http.download(url, partial, allowed_hosts=MEDIA_HOSTS, max_bytes=self._max_bytes)
            with partial.open("rb") as handle:
                detected = sniff_format(handle.read(16))
            if detected is None or detected.content != expected:
                raise UnexpectedContentError(
                    f"{stem}: server sent something that is not {expected}"
                )
            name = f"{stem}.{detected.extension}"
            partial.replace(self.path / name)
            (self.path / name).chmod(0o600)
            return name
        finally:
            partial.unlink(missing_ok=True)

    def adopt(self, produced: Path, stem: str, expected: ContentClass) -> str:
        """Validate a file generated inside the staging folder and give it its final name."""
        if produced.parent != self.path:
            raise ValueError("produced file must live in the staging folder")
        with produced.open("rb") as handle:
            detected = sniff_format(handle.read(16))
        if detected is None or detected.content != expected:
            produced.unlink(missing_ok=True)
            raise UnexpectedContentError(f"{stem}: generated file is not a valid {expected}")
        name = f"{stem}.{detected.extension}"
        produced.replace(self.path / name)
        (self.path / name).chmod(0o600)
        return name

    def receive(
        self, source: IO[bytes], name: str, allowed: frozenset[str], max_bytes: int
    ) -> bool:
        """Copy a file from another library in under `name`, if its content fits the name.

        The bytes have to be one of the `allowed` kinds of content, with the extension the
        name has. Anything else is left out and False is returned.
        """
        if not _LOCAL_NAME.fullmatch(name):
            return False
        partial = self.path / f".{name}.part"
        partial.unlink(missing_ok=True)
        try:
            written = 0
            with partial.open("xb") as sink:
                while chunk := source.read(1 << 16):
                    written += len(chunk)
                    if written > max_bytes:
                        return False
                    sink.write(chunk)
            with partial.open("rb") as handle:
                detected = sniff_format(handle.read(16))
            if (
                detected is None
                or detected.content not in allowed
                or name.rsplit(".", 1)[1] != detected.extension
            ):
                return False
            partial.replace(self.path / name)
            (self.path / name).chmod(0o600)
            return True
        finally:
            partial.unlink(missing_ok=True)

    def read_sidecar(self) -> dict[str, Any]:
        document = json.loads((self.path / SIDECAR_NAME).read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError("corrupt sidecar")
        return document

    def write_sidecar(self, document: dict[str, Any]) -> None:
        atomic_write_json(self.path / SIDECAR_NAME, document)


class MediaStore:
    def __init__(self, root: Path, http: SafeHttpClient) -> None:
        self._root = root.resolve()
        self._http = http
        self._root.mkdir(mode=0o700, parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        return self._root

    def folder(self, post_id: str) -> Path:
        return self._root / _check_post_id(post_id)

    def file(self, post_id: str, name: str | None) -> Path | None:
        """Absolute path of an archived file, or None if it is missing or the name is odd."""
        if not name or not _LOCAL_NAME.fullmatch(name):
            return None
        candidate = self.folder(post_id) / name
        return candidate if candidate.is_file() and not candidate.is_symlink() else None

    @contextmanager
    def staging(self, post_id: str, max_bytes: int) -> Iterator[StagingArea]:
        final = self.folder(post_id)
        staging = self._root / f".{post_id}{_STAGING_MARK}{secrets.token_hex(4)}"
        staging.mkdir(mode=0o700)
        try:
            yield StagingArea(staging, self._http, max_bytes)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        self._swap_in(staging, final)

    @contextmanager
    def revise(self, post_id: str, max_bytes: int) -> Iterator[StagingArea]:
        """Edit an archived post atomically: work on a hard-linked copy, then swap it in."""
        final = self.folder(post_id)
        if final.is_symlink() or not final.is_dir():
            raise FileNotFoundError(f"post {post_id} is not archived")
        with self.staging(post_id, max_bytes) as area:
            for entry in final.iterdir():
                if entry.is_file() and not entry.is_symlink():
                    try:
                        os.link(entry, area.path / entry.name)
                    except OSError:  # filesystems without hard links (exFAT, FAT32)
                        shutil.copy2(entry, area.path / entry.name)
            yield area

    def delete(self, post_id: str) -> bool:
        target = self.folder(post_id)
        if target.is_symlink() or not target.is_dir() or target.parent != self._root:
            return False
        shutil.rmtree(target)
        return True

    def retire_all(self, destination: Path) -> int:
        """Move every archived post folder into `destination`; return how many moved."""
        destination.mkdir(mode=0o700, parents=True, exist_ok=True)
        moved = 0
        for entry in self._root.iterdir():
            if entry.is_dir() and not entry.is_symlink() and _POST_ID.fullmatch(entry.name):
                entry.replace(destination / entry.name)
                moved += 1
        return moved

    def size_on_disk(self) -> int:
        return sum(p.stat().st_size for p in self._root.rglob("*") if p.is_file())

    def sweep_leftovers(self) -> None:
        """Remove staging/retired folders left behind by an interrupted run."""
        for entry in self._root.iterdir():
            if (
                entry.is_dir()
                and not entry.is_symlink()
                and (_STAGING_MARK in entry.name or _RETIRED_MARK in entry.name)
            ):
                log.info("Removing leftover %s", entry.name)
                shutil.rmtree(entry, ignore_errors=True)

    def _swap_in(self, staging: Path, final: Path) -> None:
        retired: Path | None = None
        if final.exists():
            retired = final.with_name(f".{final.name}{_RETIRED_MARK}{secrets.token_hex(4)}")
            final.replace(retired)
        staging.replace(final)
        if retired is not None:
            shutil.rmtree(retired, ignore_errors=True)
