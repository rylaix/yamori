# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Qt application entry: builds services and the main window."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from PySide6.QtWidgets import QApplication

from yamori import __version__
from yamori.bootstrap import BootContext
from yamori.services.container import AppServices
from yamori.ui import motion
from yamori.ui.images import configure_image_decoding
from yamori.ui.main_window import MainWindow
from yamori.ui.theme import apply_theme

log = logging.getLogger(__name__)


def run(context: BootContext, argv: Sequence[str]) -> int:
    QApplication.setApplicationName("Yamori")
    QApplication.setApplicationVersion(__version__)
    QApplication.setDesktopFileName("yamori")
    app = QApplication(list(argv))
    apply_theme(app)
    motion.install_button_feedback(app)
    motion.install_smooth_scrolling(app)

    services = AppServices.create(context)
    configure_image_decoding(services.parser)
    log.info(
        "Yamori %s started (root=%s, sandboxed=%s)",
        __version__,
        context.paths.root,
        context.sandboxed,
    )
    try:
        window = MainWindow(services)
        window.show()
        return app.exec()
    finally:
        services.close()
