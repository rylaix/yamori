# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The only gateway from the app to the outside world (browser, file manager)."""

from __future__ import annotations

import logging
import shutil
from collections.abc import Mapping
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from yamori.services.link_safety import assess_url
from yamori.ui.link_dialog import LinkConfirmDialog, LinkDecision

log = logging.getLogger(__name__)


class ExternalOpener(QObject):
    """Opens URLs only after the safety assessment and an explicit user confirmation.

    The browser is started via xdg-open with the user's *original* environment, so it runs
    with their normal profile instead of inheriting the app's confined XDG directories.
    Arguments are passed as an argv vector (no shell) and are always validated http(s)
    URLs, so they can never be mistaken for command-line options.
    """

    def __init__(
        self, host_environment: Mapping[str, str], sandboxed: bool, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._environment = QProcessEnvironment()
        for key, value in host_environment.items():
            self._environment.insert(key, value)
        launcher = (
            None if sandboxed else shutil.which("xdg-open", path=host_environment.get("PATH"))
        )
        self._launcher = launcher

    @property
    def can_launch(self) -> bool:
        return self._launcher is not None

    def request_open(self, url: str, parent: QWidget | None) -> None:
        assessment = assess_url(url)
        dialog = LinkConfirmDialog(assessment, can_launch=self.can_launch, parent=parent)
        dialog.exec()
        if dialog.decision is LinkDecision.OPEN and not assessment.blocked:
            self._launch(assessment.url)

    def reveal_folder(self, folder: Path) -> bool:
        """Show a local folder in the file manager; returns False if that is impossible."""
        if not self.can_launch or not folder.is_dir():
            QGuiApplication.clipboard().setText(str(folder))
            return False
        return self._launch(QUrl.fromLocalFile(str(folder)).toString())

    def _launch(self, target: str) -> bool:
        if self._launcher is None:
            QGuiApplication.clipboard().setText(target)
            return False
        process = QProcess()
        process.setProgram(self._launcher)
        process.setArguments([target])
        process.setProcessEnvironment(self._environment)
        result = process.startDetached()
        started = bool(result[0] if isinstance(result, tuple) else result)
        if not started:
            log.warning("Could not start %s", self._launcher)
        return started
