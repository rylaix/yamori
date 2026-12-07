# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Starts the Pinterest or X window as a separate process and reads what it sends back.

The window runs QtWebEngine in a process of its own, with Chromium's sandbox, so a broken or
hostile web page never runs inside Yamori. The only things Yamori accepts from it are the
messages in `yamori.browser.bridge`, each checked before use.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import shutil
import sys
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from yamori.browser import bridge
from yamori.browser.bridge import ANIMATIONS_VARIABLE
from yamori.ui import motion

log = logging.getLogger(__name__)

_FETCH_BATCH: Final = 500
_BOOT: Final = (
    "import sys; storage, mode, site = sys.argv[1:4]; sys.path[:0] = sys.argv[4:]; "
    "from yamori.browser.main import main; "
    "raise SystemExit(main(storage, mode == 'background', site))"
)


def available() -> bool:
    """Whether this build includes QtWebEngine, which the window needs."""
    try:
        return importlib.util.find_spec("PySide6.QtWebEngineWidgets") is not None
    except (ImportError, ValueError):
        return False


class SiteWindow(QObject):
    """One site's window (`site` is "pinterest" or "x"), running in its own process."""

    pins_found = Signal(object)  # bridge.PinsFound
    posts_found = Signal(object)  # bridge.PostsFound
    page_received = Signal(object)  # bridge.PinPage
    pins_missing = Signal(object)  # bridge.PinsMissing
    follow_requested = Signal(object)  # bridge.FollowBoard
    board_checked = Signal(object)  # bridge.BoardScanned
    stopped = Signal()
    open_requested = Signal(str)
    signed_out = Signal()
    failed = Signal(str)

    def __init__(self, storage: Path, site: str, name: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._storage = storage
        self._site = site
        self._name = name
        self._process: QProcess | None = None
        self._buffer = bytearray()
        self._wipe_on_exit = False
        self._outbox: list[bytes] = []

    @property
    def running(self) -> bool:
        return self._process is not None

    @property
    def has_session(self) -> bool:
        """Whether the window was used before, so it may hold a sign-in."""
        return (self._storage / "profile").is_dir()

    def show(self) -> None:
        if self._process is None:
            self._start(background=False)
        else:
            self._write(b"show\n")

    def fetch(self, ids: list[str]) -> None:
        """Have the window fetch these pins' pages with its session, starting it hidden."""
        if self._process is None:
            self._start(background=True)
        for start in range(0, len(ids), _FETCH_BATCH):
            self._write(bridge.fetch_command(ids[start : start + _FETCH_BATCH]))

    def scan(self, url: str) -> None:
        """Have the window scroll through a board, starting it hidden if needed."""
        if self._process is None:
            self._start(background=True)
        self._write(bridge.scan_command(url))

    def _write(self, data: bytes) -> None:
        process = self._process
        if process is not None and process.state() == QProcess.ProcessState.Running:
            process.write(data)
        else:
            self._outbox.append(data)

    def _flush(self) -> None:
        if self._process is not None:
            for data in self._outbox:
                self._process.write(data)
        self._outbox.clear()

    def _start(self, *, background: bool) -> None:
        paths = [entry for entry in sys.path if entry and Path(entry).exists()]
        process = QProcess(self)
        process.setProgram(sys.executable)
        mode = "background" if background else "window"
        process.setArguments(
            ["-I", "-B", "-X", "utf8", "-c", _BOOT, str(self._storage), mode, self._site, *paths]
        )
        process.setProcessEnvironment(_environment())
        process.setWorkingDirectory(str(self._storage.parent))
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.setStandardErrorFile(QProcess.nullDevice())
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        process.started.connect(self._flush)
        process.errorOccurred.connect(self._error)
        self._process = process
        self._buffer.clear()
        process.start()

    def close(self) -> None:
        if self._process is not None:
            self._write(b"quit\n")
            self._process.closeWriteChannel()
            if not self._process.waitForFinished(3000):
                self._process.kill()
                self._process.waitForFinished(1000)

    def _read(self) -> None:
        if self._process is None:
            return
        self._buffer.extend(bytes(self._process.readAllStandardOutput().data()))
        while (end := self._buffer.find(b"\n")) >= 0:
            line = bytes(self._buffer[:end])
            del self._buffer[: end + 1]
            self._dispatch(bridge.decode(line))
        if len(self._buffer) > bridge.MAX_LINE:
            log.warning("The %s window sent an oversized line; it was dropped", self._name)
            self._buffer.clear()

    def _dispatch(self, message: bridge.Message | None) -> None:
        match message:
            case bridge.PinsFound() if self._site == "pinterest":
                self.pins_found.emit(message)
            case bridge.PostsFound() if self._site == "x":
                self.posts_found.emit(message)
            case bridge.PinPage():
                self.page_received.emit(message)
            case bridge.PinsMissing():
                self.pins_missing.emit(message)
            case bridge.FollowBoard():
                self.follow_requested.emit(message)
            case bridge.BoardScanned():
                self.board_checked.emit(message)
            case bridge.OpenLink(url):
                self.open_requested.emit(url)
            case bridge.SignedOut():
                self._wipe_on_exit = True

    def _finished(self, *_: object) -> None:
        self._process = None
        self._buffer.clear()
        self._outbox.clear()
        self.stopped.emit()
        if self._wipe_on_exit:
            self._wipe_on_exit = False
            shutil.rmtree(self._storage, ignore_errors=True)
            self.signed_out.emit()

    def _error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._process = None
            self._outbox.clear()
            self.failed.emit(f"The {self._name} window could not start.")
            self.stopped.emit()


def _environment() -> QProcessEnvironment:
    environment = QProcessEnvironment()
    for key, value in os.environ.items():
        if not key.startswith(("PYTHON", "QTWEBENGINE_DISABLE", "QTWEBENGINE_REMOTE")):
            environment.insert(key, value)
    # The window follows Yamori's setting for animations, as it is when the window starts.
    environment.insert(ANIMATIONS_VARIABLE, "1" if motion.enabled() else "0")
    return environment
