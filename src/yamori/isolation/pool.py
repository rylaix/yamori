# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The app's side of the parser workers: a small pool of them, started on demand.

A worker that crashes, hangs past its deadline or breaks the protocol is killed and replaced
by a fresh one on the next request. Idle workers exit by themselves after a while, so they
cost no memory when nothing needs parsing.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO, Any, Final

from yamori.isolation import wire
from yamori.isolation.contract import (
    REPLY_META_LIMIT,
    REPLY_PAYLOAD_LIMIT,
    IsolationError,
    Reply,
    TaskFailedError,
    interpret,
)

log = logging.getLogger(__name__)

_BOOT: Final = (
    "import sys; sys.path[:0] = sys.argv[1:]; "
    "from yamori.isolation.worker import main; raise SystemExit(main())"
)
_EXPECTED_LAYERS: Final = ("Landlock", "seccomp")
_EXIT_WAIT_S: Final = 1.0


def worker_command() -> list[str]:
    """Start the worker with this interpreter and this process's import path, nothing else.

    `-I` ignores every PYTHON* variable, the user's site-packages and the working directory.
    """
    command = [sys.executable, "-I", "-B", "-X", "utf8"]
    if sys.pycache_prefix:
        command += ["-X", f"pycache_prefix={sys.pycache_prefix}"]
    paths = [entry for entry in sys.path if entry and Path(entry).exists()]
    return [*command, "-c", _BOOT, *paths]


class _GoneError(IsolationError):
    """The worker had exited on its own (idle) before it saw the request."""


class _Worker:
    def __init__(self, command: Sequence[str], startup_timeout: float) -> None:
        self._process = subprocess.Popen(  # noqa: S603 - our own interpreter, argv vector
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"MALLOC_ARENA_MAX": "2"},
            cwd="/",
            close_fds=True,
        )
        self._requests = _pipe(self._process.stdin)
        self._replies = _pipe(self._process.stdout)
        os.set_blocking(self._requests, False)
        try:
            meta, _ = wire.receive(
                self._replies,
                max_meta=REPLY_META_LIMIT,
                max_payload=0,
                deadline=time.monotonic() + startup_timeout,
            )
        except (OSError, EOFError, TimeoutError, wire.ProtocolError) as exc:
            self.kill()
            raise IsolationError(f"the parser process did not start: {exc}") from exc
        layers = meta.get("confinement")
        if meta.get("ready") is not True or not isinstance(layers, list):
            self.kill()
            try:
                interpret(meta, b"")
            except TaskFailedError as exc:
                raise IsolationError(f"the parser process did not start: {exc}") from exc
            except IsolationError:
                pass
            raise IsolationError("the parser process did not start")
        self.confinement = tuple(str(layer)[:60] for layer in layers[:8])

    @property
    def alive(self) -> bool:
        return self._process.poll() is None

    def call(self, task: str, args: Mapping[str, Any], payload: bytes, timeout: float) -> Reply:
        deadline = time.monotonic() + timeout
        try:
            wire.send(self._requests, {"task": task, "args": dict(args)}, payload, deadline)
            meta, data = wire.receive(
                self._replies,
                max_meta=REPLY_META_LIMIT,
                max_payload=REPLY_PAYLOAD_LIMIT,
                deadline=deadline,
            )
        except (BrokenPipeError, EOFError) as exc:
            if self._exited_idle():
                raise _GoneError(str(exc)) from exc
            raise IsolationError(f"the parser process died ({self._describe_exit()})") from exc
        except TimeoutError as exc:
            raise IsolationError(f"the parser process took longer than {timeout:g} s") from exc
        except (OSError, wire.ProtocolError) as exc:
            raise IsolationError(f"the parser process failed: {exc}") from exc
        return interpret(meta, data)

    def close(self) -> None:
        if self._process.stdin is not None:
            self._process.stdin.close()  # the worker exits when its input ends
        try:
            self._process.wait(_EXIT_WAIT_S)
        except subprocess.TimeoutExpired:
            self.kill()
        self._close_pipes()

    def kill(self) -> None:
        self._process.kill()
        self._process.wait()
        self._close_pipes()

    def _close_pipes(self) -> None:
        for stream in (self._process.stdin, self._process.stdout):
            if stream is not None:
                stream.close()

    def _exited_idle(self) -> bool:
        try:
            return self._process.wait(_EXIT_WAIT_S) == 0
        except subprocess.TimeoutExpired:
            return False

    def _describe_exit(self) -> str:
        code = self._process.poll()
        if code is None:
            return "still running"
        return f"signal {-code}" if code < 0 else f"exit code {code}"


def _pipe(stream: IO[bytes] | None) -> int:
    if stream is None:
        raise IsolationError("the parser process has no pipe")
    return stream.fileno()


class WorkerPool:
    """Runs tasks in up to `size` parser workers. Thread-safe."""

    def __init__(
        self,
        size: int = 2,
        *,
        command: Sequence[str] | None = None,
        startup_timeout: float = 30.0,
    ) -> None:
        self._size = size
        self._command = list(command) if command is not None else worker_command()
        self._startup_timeout = startup_timeout
        self._idle: list[_Worker] = []
        self._count = 0
        self._closed = False
        self._announced = False
        self._condition = threading.Condition()

    def run(
        self,
        task: str,
        payload: bytes = b"",
        *,
        args: Mapping[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> Reply:
        for _ in range(2):  # a second try only if an idle worker had just exited
            worker = self._acquire()
            try:
                reply = worker.call(task, args or {}, payload, timeout)
            except TaskFailedError:
                self._release(worker)  # the input was bad, the worker is fine
                raise
            except _GoneError:
                worker.kill()
                self._release(None)
                continue
            except BaseException:
                worker.kill()  # whatever state it is in, it is not trusted again
                self._release(None)
                raise
            self._release(worker)
            return reply
        raise IsolationError("the parser process exited before it answered")

    def close(self) -> None:
        with self._condition:
            self._closed = True
            idle, self._idle = self._idle, []
            self._count -= len(idle)
            self._condition.notify_all()
        for worker in idle:
            worker.close()

    def _acquire(self) -> _Worker:
        with self._condition:
            while True:
                if self._closed:
                    raise IsolationError("the parser processes have been shut down")
                while self._idle:
                    worker = self._idle.pop()
                    if worker.alive:
                        return worker
                    worker.kill()
                    self._count -= 1
                if self._count < self._size:
                    self._count += 1
                    break
                self._condition.wait()
        try:
            worker = _Worker(self._command, self._startup_timeout)
        except BaseException:
            self._release(None)
            raise
        self._announce(worker.confinement)
        return worker

    def _release(self, worker: _Worker | None) -> None:
        with self._condition:
            if worker is not None and worker.alive and not self._closed:
                self._idle.append(worker)
            else:
                self._count -= 1
                if worker is not None:
                    worker.kill()
            self._condition.notify()

    def _announce(self, layers: tuple[str, ...]) -> None:
        if self._announced:
            return
        self._announced = True
        missing = [name for name in _EXPECTED_LAYERS if not any(name in x for x in layers)]
        if missing:
            log.warning(
                "Parser processes run without %s (in force: %s)",
                " and ".join(missing),
                ", ".join(layers),
            )
        else:
            log.info("Parser processes confined: %s", ", ".join(layers))
