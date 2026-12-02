# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Message framing on the pipes between the app and a parser worker.

A frame is two little-endian 32-bit lengths, a JSON header of the first length and a binary
payload of the second. Both lengths are checked against the receiver's limits before
anything is read, and every read and write can be given a deadline.
"""

from __future__ import annotations

import json
import os
import select
import struct
import time
from collections.abc import Mapping
from typing import Any, Final

_PREFIX: Final = struct.Struct("<II")
_CHUNK: Final = 1 << 20


class ProtocolError(Exception):
    """The other side sent something that is not a valid frame."""


class IdleError(Exception):
    """No frame started arriving within the idle timeout."""


def send(
    fd: int, meta: Mapping[str, Any], payload: bytes = b"", deadline: float | None = None
) -> None:
    header = json.dumps(meta, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    _write_all(fd, _PREFIX.pack(len(header), len(payload)) + header, deadline)
    if payload:
        _write_all(fd, payload, deadline)


def receive(
    fd: int,
    *,
    max_meta: int,
    max_payload: int,
    deadline: float | None = None,
    idle_timeout: float | None = None,
) -> tuple[dict[str, Any], bytes]:
    if idle_timeout is not None and not _wait(fd, select.POLLIN, time.monotonic() + idle_timeout):
        raise IdleError
    meta_size, payload_size = _PREFIX.unpack(_read_exact(fd, _PREFIX.size, deadline))
    if meta_size > max_meta or payload_size > max_payload:
        raise ProtocolError(f"frame of {meta_size} + {payload_size} bytes is over the limit")
    try:
        meta = json.loads(_read_exact(fd, meta_size, deadline))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ProtocolError("frame header is not valid JSON") from exc
    if not isinstance(meta, dict):
        raise ProtocolError("frame header is not an object")
    return meta, _read_exact(fd, payload_size, deadline)


def _read_exact(fd: int, size: int, deadline: float | None) -> bytes:
    buffer = bytearray(size)
    view = memoryview(buffer)
    received = 0
    while received < size:
        if not _wait(fd, select.POLLIN, deadline):
            raise TimeoutError("the other side did not answer in time")
        count = os.readv(fd, [view[received : received + _CHUNK]])
        if count == 0:
            raise EOFError("the other side closed the pipe")
        received += count
    return bytes(buffer)


def _write_all(fd: int, data: bytes, deadline: float | None) -> None:
    view = memoryview(data)
    while view:
        if not _wait(fd, select.POLLOUT, deadline):
            raise TimeoutError("the other side stopped reading")
        try:
            written = os.write(fd, view[:_CHUNK])
        except BlockingIOError:
            continue
        view = view[written:]


def _wait(fd: int, event: int, deadline: float | None) -> bool:
    poller = select.poll()
    poller.register(fd, event)
    while True:
        if deadline is None:
            timeout_ms = None
        else:
            timeout_ms = max(0, round((deadline - time.monotonic()) * 1000))
        if poller.poll(timeout_ms):
            return True  # ready, or hung up: the read or write reports which
        if deadline is not None and time.monotonic() >= deadline:
            return False
