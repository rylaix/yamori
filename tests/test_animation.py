# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from yamori.services.animation import AnimationEncoder, AnimationError
from yamori.storage.media_store import sniff_format

needs_ffmpeg = pytest.mark.skipif(
    not AnimationEncoder.discover().available, reason="ffmpeg with libwebp_anim not installed"
)


def _make_clip(path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg
    source = "testsrc=size=160x90:rate=10:duration=1"
    # fmt: off
    subprocess.run(
        [ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", source,
         "-pix_fmt", "yuv420p", "-c:v", "libx264", str(path)],
        check=True,
    )
    # fmt: on


@needs_ffmpeg
def test_converts_mp4_to_animated_webp(tmp_path: Path) -> None:
    clip, out = tmp_path / "gif.mp4", tmp_path / "gif.webp"
    _make_clip(clip)

    AnimationEncoder.discover().to_webp(clip, out)

    header = out.read_bytes()
    detected = sniff_format(header[:16])
    assert detected is not None
    assert detected.extension == "webp"
    assert b"ANIM" in header[:64]  # animated WebP container, not a still image


@needs_ffmpeg
def test_refuses_non_video_input(tmp_path: Path) -> None:
    bogus = tmp_path / "x.mp4"
    bogus.write_text("#EXTM3U\nhttps://evil.example/a.ts\n")
    with pytest.raises(AnimationError):
        AnimationEncoder.discover().to_webp(bogus, tmp_path / "out.webp")


def test_missing_ffmpeg_is_reported_not_raised() -> None:
    assert AnimationEncoder(None).available is False


@needs_ffmpeg
def test_upgrades_gifs_archived_as_mp4(tmp_path: Path) -> None:
    import json
    from datetime import UTC, datetime

    from yamori.domain.models import ArchivedPost, Author, MediaItem, MediaKind, Post
    from yamori.net.http import SafeHttpClient
    from yamori.services.archiver import Archiver, needs_animation_upgrade
    from yamori.storage.media_store import MediaStore
    from yamori.storage.repository import Repository

    store = MediaStore(tmp_path / "posts", SafeHttpClient())
    folder = store.folder("5")
    folder.mkdir()
    _make_clip(folder / "media_01.mp4")
    gif = MediaItem(kind=MediaKind.GIF, url="https://video.twimg.com/g.mp4", file="media_01.mp4")
    post = Post(
        id="5", author=Author(id="1", handle="a", name="A"), text="", media=(gif,),
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )  # fmt: skip
    archived = ArchivedPost(post=post, archived_at=datetime.now(UTC), provider="test")
    (folder / "post.json").write_text(json.dumps({"archive": {}, "raw": {"kept": True}}))
    repository = Repository(tmp_path / "db.sqlite3")
    archiver = Archiver(
        provider=None,  # type: ignore[arg-type]  # not used for local upgrades
        store=store, repository=repository, max_media_bytes=1 << 20,
        animation_encoder=AnimationEncoder.discover(),
    )  # fmt: skip

    upgraded = archiver.upgrade_animations(archived)

    assert upgraded is not None
    assert upgraded.post.media[0].file == "media_01.webp"
    assert not needs_animation_upgrade(upgraded.post)
    assert sorted(p.name for p in folder.iterdir()) == ["media_01.webp", "post.json"]
    sidecar = json.loads((folder / "post.json").read_text())
    assert sidecar["raw"] == {"kept": True}
    assert sidecar["archive"]["post"]["media"][0]["file"] == "media_01.webp"
    assert archiver.upgrade_animations(upgraded) is None


def _webp_canvas(path: Path) -> tuple[int, int]:
    header = path.read_bytes()[:30]
    assert header[12:16] == b"VP8X", "animated WebP must carry a VP8X header"
    return 1 + int.from_bytes(header[24:27], "little"), 1 + int.from_bytes(header[27:30], "little")


@needs_ffmpeg
def test_conversion_keeps_original_resolution(tmp_path: Path) -> None:
    clip, out = tmp_path / "gif.mp4", tmp_path / "gif.webp"
    _make_clip(clip)  # 160x90

    AnimationEncoder.discover().to_webp(clip, out)

    assert _webp_canvas(out) == (160, 90)


def test_regular_videos_are_never_converted() -> None:
    from datetime import UTC, datetime

    from yamori.domain.models import Author, MediaItem, MediaKind, Post
    from yamori.services.archiver import needs_animation_upgrade

    video = MediaItem(
        kind=MediaKind.VIDEO, url="https://video.twimg.com/v.mp4", file="media_01.mp4"
    )
    quoted = Post(
        id="6", author=Author(id="1", handle="a", name="A"), text="", media=(video,),
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )  # fmt: skip
    post = quoted.model_copy(update={"id": "7", "quoted": quoted})

    assert not needs_animation_upgrade(post)
