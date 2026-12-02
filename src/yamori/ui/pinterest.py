# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Starts the Pinterest window as a separate process and reads what it sends back.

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

log = logging.getLogger(__name__)

_BOOT: Final = (
    "import sys; storage = sys.argv[1]; sys.path[:0] = sys.argv[2:]; "
    "from yamori.browser.main import main; raise SystemExit(main(storage))"
)


def available() -> bool:
    """Whether this build includes QtWebEngine, which the window needs."""
    try:
        return importlib.util.find_spec("PySide6.QtWebEngineWidgets") is not None
    except (ImportError, ValueError):
        return False


class PinterestWindow(QObject):
    pins_found = Signal(object)  # bridge.PinsFound
    page_received = Signal(object)  # bridge.PinPage
    open_requested = Signal(str)
    signed_out = Signal()
    failed = Signal(str)

    def __init__(self, storage: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._storage = storage
        self._process: QProcess | None = None
        self._buffer = bytearray()
        self._wipe_on_exit = False

    @property
    def running(self) -> bool:
        return self._process is not None

    def show(self) -> None:
        if self._process is not None:
            self._process.write(b"show\n")
            return
        paths = [entry for entry in sys.path if entry and Path(entry).exists()]
        process = QProcess(self)
        process.setProgram(sys.executable)
        process.setArguments(["-I", "-B", "-X", "utf8", "-c", _BOOT, str(self._storage), *paths])
        process.setProcessEnvironment(_environment())
        process.setWorkingDirectory(str(self._storage.parent))
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.setStandardErrorFile(QProcess.nullDevice())
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        process.errorOccurred.connect(self._error)
        self._process = process
        self._buffer.clear()
        process.start()

    def close(self) -> None:
        if self._process is not None:
            self._process.write(b"quit\n")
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
            log.warning("The Pinterest window sent an oversized line; it was dropped")
            self._buffer.clear()

    def _dispatch(self, message: bridge.Message | None) -> None:
        match message:
            case bridge.PinsFound():
                self.pins_found.emit(message)
            case bridge.PinPage():
                self.page_received.emit(message)
            case bridge.OpenLink(url):
                self.open_requested.emit(url)
            case bridge.SignedOut():
                self._wipe_on_exit = True

    def _finished(self, *_: object) -> None:
        self._process = None
        self._buffer.clear()
        if self._wipe_on_exit:
            self._wipe_on_exit = False
            shutil.rmtree(self._storage, ignore_errors=True)
            self.signed_out.emit()

    def _error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._process = None
            self.failed.emit("The Pinterest window could not start.")


def _environment() -> QProcessEnvironment:
    environment = QProcessEnvironment()
    for key, value in os.environ.items():
        if not key.startswith(("PYTHON", "QTWEBENGINE_DISABLE", "QTWEBENGINE_REMOTE")):
            environment.insert(key, value)
    return environment
