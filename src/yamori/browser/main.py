# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Entry point of the browser process, started by Yamori with the window's storage folder
and the site it shows (Pinterest or X).

Yamori talks to this process over its standard input (show, quit, fetch, scan) and reads
messages from its standard output (see `bridge`). Chromium's own sandbox stays on: any
setting that would turn it off is removed before QtWebEngine starts.
"""

from __future__ import annotations

import os
import signal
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
    # Google's "Continue with Google" button tries FedCM first. QtWebEngine has the API but
    # can't complete it, so the click did nothing. Without it, the button opens Google's
    # sign-in window as it does in other browsers.
    _disable(flags, "--disable-features", "FedCm")
    # Passkeys can't work here: QtWebEngine has no authenticator to offer and never answers
    # PublicKeyCredential.getClientCapabilities(). Apple's sign-in waits for that answer
    # before it moves on, so Continue spun forever. Without WebAuthn, sign-in pages fall back
    # to the password step.
    _disable(flags, "--disable-blink-features", "WebAuth")
    # Ask sites for their dark look, to match Yamori.
    flags.append("--blink-settings=preferredColorScheme=0")
    # WebRTC may not reveal local addresses; there is no use for it here.
    flags.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(flags)


def _disable(flags: list[str], switch: str, name: str) -> None:
    """Add `name` to the list `switch` turns off. Only the last such flag would count."""
    for index, flag in enumerate(flags):
        if flag.startswith(f"{switch}="):
            flags[index] = f"{flag},{name}"
            return
    flags.append(f"{switch}={name}")


def main(storage: str, background: bool = False, site: str = "pinterest") -> int:
    # Ctrl+C in Yamori's terminal reaches this process too. Yamori decides when the window
    # ends: once it exits, standard input closes and the window quits cleanly. A
    # KeyboardInterrupt raised here could instead fire inside the stdin handler and leave
    # the process running.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    _harden_environment()
    from PySide6.QtCore import QSocketNotifier
    from PySide6.QtWidgets import QApplication

    from yamori.browser.window import PinterestWindow
    from yamori.browser.x_window import XWindow
    from yamori.ui import motion
    from yamori.ui.theme import apply_theme

    motion.set_enabled(os.environ.get(bridge.ANIMATIONS_VARIABLE) != "0")

    app = QApplication(sys.argv[:1])
    app.setApplicationName("yamori-x" if site == "x" else "yamori-pinterest")
    app.setQuitOnLastWindowClosed(True)
    apply_theme(app)

    out = sys.stdout.buffer

    def send(message: bridge.Message) -> None:
        out.write(bridge.encode(message))
        out.flush()

    window = XWindow(Path(storage), send) if site == "x" else PinterestWindow(Path(storage), send)
    if not background:
        window.show()
    # Hidden, the window still serves Yamori's requests; it exits when Yamori does.
    app.setQuitOnLastWindowClosed(not background)

    pending = bytearray()

    def read_commands() -> None:
        chunk = os.read(0, 65536)
        if not chunk:
            app.quit()  # Yamori went away
            return
        pending.extend(chunk)
        while b"\n" in pending:
            line, _, rest = bytes(pending).partition(b"\n")
            pending[:] = rest
            match bridge.parse_command(line):
                case ("show", _):
                    app.setQuitOnLastWindowClosed(True)
                    window.showNormal()
                    window.raise_()
                    window.activateWindow()
                case ("quit", _):
                    window.close()
                    app.quit()
                case ("fetch", ids) if isinstance(window, PinterestWindow):
                    window.fetch_for_yamori(ids)
                case ("scan", (url,)) if isinstance(window, PinterestWindow):
                    window.scan_for_yamori(url)
        if len(pending) > 1 << 20:
            pending.clear()

    notifier = QSocketNotifier(0, QSocketNotifier.Type.Read)
    notifier.activated.connect(read_commands)
    return app.exec()
