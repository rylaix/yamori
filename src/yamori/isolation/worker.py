# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Entry point of a parser worker process. Started by `WorkerPool`, never by hand.

The order matters: load every module and image plugin the tasks use, then confine the
process, then read requests. After confinement the worker cannot open a single file, so
anything loaded lazily later would fail.
"""

from __future__ import annotations

import os
import signal
from typing import Final

from yamori.isolation import wire
from yamori.isolation.contract import REQUEST_META_LIMIT, REQUEST_PAYLOAD_LIMIT, failure

IDLE_TIMEOUT_S: Final = 60.0


def main() -> int:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C is for the app, which ends us
    replies = os.dup(1)
    os.dup2(2, 1)  # stray prints from libraries must not corrupt the reply stream
    try:
        from yamori.isolation import tasks
        from yamori.isolation.confine import confine

        tasks.warm_up()
        layers = confine()
    except Exception as exc:  # reported to the app, which will not use this worker
        wire.send(replies, failure("startup", f"{type(exc).__name__}: {exc}"))
        return 1
    wire.send(replies, {"ready": True, "confinement": list(layers)})

    while True:
        try:
            request, payload = wire.receive(
                0,
                max_meta=REQUEST_META_LIMIT,
                max_payload=REQUEST_PAYLOAD_LIMIT,
                idle_timeout=IDLE_TIMEOUT_S,
                deadline=None,
            )
        except (wire.IdleError, EOFError):
            return 0  # idle for a while, or the app is gone
        except (OSError, TimeoutError, wire.ProtocolError):
            return 2
        reply, data = tasks.execute(request.get("task"), request.get("args"), payload)
        try:
            try:
                wire.send(replies, reply, data)
            except (TypeError, ValueError, RecursionError):  # nothing was written yet
                wire.send(replies, failure("limits", "the result could not be encoded"))
        except OSError:
            return 2
