# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Entry point of the browser process, started by Yamori with the window's storage folder.

Yamori talks to this process over its standard input (show, quit) and reads messages from
its standard output (see `bridge`). Chromium's own sandbox stays on: any setting that
would turn it off is removed before QtWebEngine starts.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Final

from yamori.browser import bridge

_UNSAFE_FLAGS: Final = ("--no-sandbox", "--disable-web-security", "--remote-debugging")


def _harden_environment() -> None:
    for variable in (
        "QTWEBENGINE_DISABLE_SANDBOX",
        "QTWEBENGINE_REMOTE_DEBUGGING",
        "QTWEBENGINE_DICTIONARIES_PATH",
    ):
        os.environ.pop(variable, None)
    flags = [
        flag
        for flag in os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").split()
        if not flag.startswith(_UNSAFE_FLAGS)
    ]
    # WebRTC may not reveal local addresses; there is no use for it here.
    flags.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(flags)


def main(storage: str) -> int:
    _harden_environment()
    from PySide6.QtCore import QSocketNotifier
    from PySide6.QtWidgets import QApplication

    from yamori.browser.window import PinterestWindow
    from yamori.ui.theme import apply_theme

    app = QApplication(sys.argv[:1])
    app.setApplicationName("yamori-pinterest")
    app.setQuitOnLastWindowClosed(True)
    apply_theme(app)

    out = sys.stdout.buffer

    def send(message: bridge.Message) -> None:
        out.write(bridge.encode(message))
        out.flush()

    window = PinterestWindow(Path(storage), send)
    window.show()

    pending = bytearray()

    def read_commands() -> None:
        chunk = os.read(0, 4096)
        if not chunk:
            app.quit()  # Yamori went away
            return
        pending.extend(chunk)
        while b"\n" in pending:
            line, _, rest = bytes(pending).partition(b"\n")
            pending[:] = rest
            command = line.strip()
            if command == b"show":
                window.showNormal()
                window.raise_()
                window.activateWindow()
            elif command == b"quit":
                window.close()
        if len(pending) > 4096:
            pending.clear()

    notifier = QSocketNotifier(0, QSocketNotifier.Type.Read)
    notifier.activated.connect(read_commands)
    return app.exec()
