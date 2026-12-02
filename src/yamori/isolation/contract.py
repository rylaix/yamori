# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""What the app and the parser workers exchange, and how a reply is read."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

REQUEST_META_LIMIT: Final = 64 << 10
REQUEST_PAYLOAD_LIMIT: Final = (1 << 30) + (1 << 20)  # a Telegram export, at most 1 GiB
REPLY_META_LIMIT: Final = 32 << 20
REPLY_PAYLOAD_LIMIT: Final = 256 << 20  # decoded pixels
_KIND_LIMIT: Final = 40
_MESSAGE_LIMIT: Final = 500


class IsolationError(Exception):
    """The worker could not do the job: it crashed, timed out or broke the protocol."""


class TaskFailedError(IsolationError):
    """The worker read the input and rejected it, for a reason named by `kind`."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass(frozen=True, slots=True)
class Reply:
    meta: Mapping[str, Any]
    payload: bytes = field(default=b"", repr=False)


class Parser(Protocol):
    def run(
        self,
        task: str,
        payload: bytes = b"",
        *,
        args: Mapping[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> Reply: ...


def load_json(body: bytes) -> Any:
    """Decode a JSON response inside a parser worker. An empty body reads as None."""
    if not body.strip():
        return None
    try:
        return json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TaskFailedError("json", "Response was not valid JSON") from exc


def success(meta: Mapping[str, Any]) -> dict[str, Any]:
    return {"ok": dict(meta)}


def failure(kind: str, message: str) -> dict[str, Any]:
    return {"failed": {"kind": kind[:_KIND_LIMIT], "message": message[:_MESSAGE_LIMIT]}}


def interpret(meta: Mapping[str, Any], payload: bytes) -> Reply:
    """Turn a decoded reply into a `Reply`, or raise what the worker reported."""
    ok = meta.get("ok")
    if isinstance(ok, dict):
        return Reply(ok, payload)
    failed = meta.get("failed")
    if isinstance(failed, dict):
        kind, message = failed.get("kind"), failed.get("message")
        if isinstance(kind, str) and isinstance(message, str):
            raise TaskFailedError(kind[:_KIND_LIMIT], message[:_MESSAGE_LIMIT])
    raise IsolationError("the parser process sent a malformed reply")
