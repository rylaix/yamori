# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

from pathlib import Path

import pytest

from yamori.net.http import SafeHttpClient
from yamori.storage.media_store import MediaStore, sniff_format


@pytest.mark.parametrize(
    ("header", "extension", "content"),
    [
        (b"\xff\xd8\xff\xe0" + b"\0" * 12, "jpg", "image"),
        (b"\x89PNG\r\n\x1a\n" + b"\0" * 8, "png", "image"),
        (b"RIFF\0\0\0\0WEBPVP8 ", "webp", "image"),
        (b"\0\0\0\x20ftypisom\0\0\0\0", "mp4", "video"),
    ],
)
def test_sniffs_known_formats(header: bytes, extension: str, content: str) -> None:
    detected = sniff_format(header)
    assert detected is not None
    assert (detected.extension, detected.content) == (extension, content)


def test_rejects_html_disguised_as_media() -> None:
    assert sniff_format(b"<!doctype html><script>") is None


def test_paths_cannot_escape_store(tmp_path: Path) -> None:
    store = MediaStore(tmp_path, SafeHttpClient())
    with pytest.raises(ValueError, match="invalid post id"):
        store.folder("../etc")
    assert store.file("20", "../../secret.txt") is None


def test_staging_failure_leaves_nothing(tmp_path: Path) -> None:
    store = MediaStore(tmp_path, SafeHttpClient())
    with pytest.raises(RuntimeError), store.staging("20", 1024) as area:
        (area.path / "x.jpg").write_bytes(b"1")
        raise RuntimeError
    assert list(tmp_path.iterdir()) == []


def test_delete_refuses_symlinks(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("precious")
    root = tmp_path / "posts"
    store = MediaStore(root, SafeHttpClient())
    (root / "20").symlink_to(outside, target_is_directory=True)

    assert store.delete("20") is False
    assert (outside / "keep.txt").exists()
