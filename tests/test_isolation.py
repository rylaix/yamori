# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import zlib
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage, QImageWriter

from tests.conftest import InProcessParser
from yamori.isolation import IsolationError, Reply, TaskFailedError, WorkerPool
from yamori.providers.base import ProviderError
from yamori.providers.syndication import SyndicationProvider
from yamori.sources.telegram_export import ExportFormatError, load_saved_messages
from yamori.ui.images import configure_image_decoding, decode, decode_frames

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")


@pytest.fixture(scope="module")
def pool() -> Iterator[WorkerPool]:
    workers = WorkerPool()
    yield workers
    workers.close()


def _encode(image: QImage, encoder: bytes) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert QImageWriter(buffer, QByteArray(encoder)).write(image)
    buffer.close()
    return bytes(buffer.data().data())


def _photo(width: int = 1200, height: int = 800) -> bytes:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#884422"))
    return _encode(image, b"jpeg")


def _png_claiming(width: int, height: int) -> bytes:
    """A tiny PNG whose header claims a huge size: a decompression bomb, minus the bomb."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    pixels = zlib.compress(b"\0" * 64)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


def _fake_worker(body: str) -> list[str]:
    """A stand-in worker that says it is ready, then does `body`."""
    ready = json.dumps({"ready": True, "confinement": []})
    boot = (
        "import os, struct, time\n"
        f"h = {ready!r}.encode()\n"
        "os.write(1, struct.pack('<II', len(h), 0) + h)\n"
    )
    return [sys.executable, "-I", "-c", boot + body]


# -- the real worker ---------------------------------------------------------------------


def test_worker_parses_like_the_in_process_reference(pool: WorkerPool, fixtures: Path) -> None:
    body = (fixtures / "syndication_post.json").read_bytes()
    assert pool.run("x-embed", body).meta == InProcessParser().run("x-embed", body).meta


def test_worker_decodes_images_to_checked_pixels(pool: WorkerPool) -> None:
    reply = pool.run("image.cover", _photo(), args={"width": 240, "height": 280})
    width, height = reply.meta["width"], reply.meta["height"]
    assert width >= 240 and height >= 280 and width < 1200
    assert len(reply.payload) == width * height * 4


def test_worker_rejects_what_is_not_an_image(pool: WorkerPool) -> None:
    with pytest.raises(TaskFailedError) as caught:
        pool.run("image.decode", b"%PDF-1.7 not an image", args={"max_side": 64})
    assert caught.value.kind == "image"


def test_decompression_bombs_fail_instead_of_allocating(pool: WorkerPool) -> None:
    with pytest.raises(TaskFailedError):
        pool.run("image.decode", _png_claiming(60_000, 60_000), args={"max_side": 16384})


def test_worker_survives_hostile_documents(pool: WorkerPool) -> None:
    with pytest.raises(TaskFailedError) as caught:
        pool.run("x-embed", b"[" * 100_000)
    assert caught.value.kind in {"json", "limits"}
    with pytest.raises(TaskFailedError) as caught:  # and is still there for the next one
        pool.run("x-embed", b'{"__typename": "TweetTombstone"}')
    assert caught.value.kind == "unavailable"


def test_unknown_tasks_are_refused(pool: WorkerPool) -> None:
    with pytest.raises(TaskFailedError) as caught:
        pool.run("shell", b"rm -rf /")
    assert caught.value.kind == "arguments"


def test_a_killed_worker_is_replaced(pool: WorkerPool) -> None:
    pool.run("image.decode", _photo(64, 64), args={"max_side": 64})
    for worker in list(pool._idle):
        os.kill(worker._process.pid, signal.SIGKILL)
        worker._process.wait()
    assert pool.run("image.decode", _photo(64, 64), args={"max_side": 64}).meta["width"] == 64


@linux_only
def test_confinement_blocks_files_network_and_programs(tmp_path: Path) -> None:
    probe = f"""
import json, os, socket, subprocess
from yamori.isolation.confine import confine
layers = confine()
result = {{"layers": list(layers)}}
for name, attempt in {{
    "read": lambda: open({str(Path(__file__))!r}).read(),
    "write": lambda: open({str(tmp_path / "written")!r}, "w").write("x"),
    "socket": lambda: socket.socket(),
    "exec": lambda: subprocess.run(["true"]),
}}.items():
    try:
        attempt()
        result[name] = "allowed"
    except OSError:
        result[name] = "denied"
print(json.dumps(result))
"""
    output = subprocess.run(
        [sys.executable, "-c", probe],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(entry for entry in sys.path if entry)},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout
    result = json.loads(output)
    layers = " ".join(result["layers"])
    if "Landlock" in layers:
        assert result["read"] == "denied"
    if "seccomp" in layers:
        assert result["socket"] == "denied"
        assert result["exec"] == "denied"
    if "Landlock" in layers or "seccomp" in layers:
        assert result["write"] == "denied"
    assert not (tmp_path / "written").exists() or (tmp_path / "written").stat().st_size == 0


# -- broken or dishonest workers ------------------------------------------------------------


def test_a_worker_that_never_starts_is_an_error() -> None:
    pool = WorkerPool(command=[sys.executable, "-I", "-c", "pass"], startup_timeout=10)
    with pytest.raises(IsolationError):
        pool.run("image.decode", b"")


def test_a_hanging_worker_is_killed_at_the_deadline() -> None:
    pool = WorkerPool(command=_fake_worker("time.sleep(60)"))
    with pytest.raises(IsolationError, match="longer than"):
        pool.run("image.decode", b"", timeout=0.5)
    assert pool._count == 0  # the hung process is gone, not parked for reuse


def test_a_garbled_reply_is_an_error() -> None:
    garbage = "os.read(0, 1 << 16)\nos.write(1, struct.pack('<II', 3, 0) + b'{{{')\ntime.sleep(5)"
    pool = WorkerPool(command=_fake_worker(garbage))
    with pytest.raises(IsolationError):
        pool.run("image.decode", b"")


def test_an_oversized_reply_is_refused_before_reading_it() -> None:
    huge = "os.read(0, 1 << 16)\nos.write(1, struct.pack('<II', 2, 1 << 31) + b'{}')\ntime.sleep(5)"
    pool = WorkerPool(command=_fake_worker(huge))
    with pytest.raises(IsolationError, match="over the limit"):
        pool.run("image.decode", b"")


class _Dishonest:
    """A compromised worker: returns whatever it likes."""

    def __init__(self, meta: Mapping[str, Any], payload: bytes = b"") -> None:
        self.reply = Reply(meta, payload)

    def run(self, task: str, payload: bytes = b"", **_: Any) -> Reply:
        return self.reply


class _Http:
    def get_bytes(self, url: str, **_: Any) -> bytes:
        return b"{}"


def test_posts_from_a_worker_are_validated_again(fixtures: Path) -> None:
    body = (fixtures / "syndication_post.json").read_bytes()
    good = InProcessParser().run("x-embed", body).meta
    forged = json.loads(json.dumps(good))
    forged["post"]["author"]["avatar_file"] = "../../.ssh/id_ed25519"
    provider = SyndicationProvider(_Http(), _Dishonest(forged))  # type: ignore[arg-type]
    with pytest.raises(ProviderError):
        provider.fetch("1")


def test_links_from_a_worker_are_validated_again(tmp_path: Path) -> None:
    export = tmp_path / "result.json"
    export.write_text("{}", encoding="utf-8")
    for row in (["12", "../etc", None, None], ["0x1", None, None, None], ["5", None, True, None]):
        with pytest.raises(ExportFormatError):
            load_saved_messages(export, _Dishonest({"links": [row]}))


def test_pixels_from_a_worker_must_match_their_size(tmp_path: Path) -> None:
    path = tmp_path / "photo.jpg"
    path.write_bytes(_photo(32, 32))
    configure_image_decoding(_Dishonest({"width": 1000, "height": 1000}, b"\0" * 16))
    assert decode(path, 4096) is None
    configure_image_decoding(_Dishonest({"width": 2, "height": 2, "delays": [40]}, b"\0" * 99))
    assert decode_frames(path, 64, 1 << 20) is None


# -- animations -----------------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_animations_decode_to_every_frame(pool: WorkerPool, tmp_path: Path) -> None:
    animation = tmp_path / "anim.webp"
    subprocess.run(
        [shutil.which("ffmpeg") or "ffmpeg", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=1",
         "-c:v", "libwebp", "-loop", "0", str(animation)],
        check=True, timeout=60,
    )  # fmt: skip
    configure_image_decoding(pool)
    frames = decode_frames(animation, 1280, 64 << 20)
    assert frames is not None
    assert len(frames.images) == 10
    assert frames.images[0].size().width() == 160
    assert all(delay == 100 for delay in frames.delays)
    small = decode_frames(animation, 1280, 160 * 120 * 4 * 10 // 4)  # a quarter of the pixels
    assert small is not None and len(small.images) == 10
    assert small.images[0].width() <= 80
