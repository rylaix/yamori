# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Small modal dialogs."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from yamori.domain.links import PostLink, extract_post_links
from yamori.ui.widgets import PlainLabel, button, expanding


class PasteLinksDialog(QDialog):
    """Free-form text in, post and pin links out. Nothing pasted here is ever executed or opened."""

    def __init__(self, initial: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add links")
        self.setMinimumSize(560, 360)
        self.links: list[PostLink] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)
        root.addWidget(PlainLabel("Paste links", "subtitle"))
        root.addWidget(
            PlainLabel("Paste any text. Yamori picks out X posts and Pinterest pins.", "muted")
        )
        self._editor = QPlainTextEdit(initial)
        self._editor.setPlaceholderText(
            "https://x.com/someone/status/1234567890…\nhttps://www.pinterest.com/pin/1234567890/…"
        )
        self._editor.textChanged.connect(self._reparse)
        root.addWidget(self._editor, 1)

        row = QHBoxLayout()
        self._status = PlainLabel("", "muted")
        row.addWidget(self._status)
        row.addWidget(expanding())
        cancel = button("Cancel", variant="ghost")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self._add = button("Add to queue", "check", "primary")
        self._add.clicked.connect(self.accept)
        row.addWidget(self._add)
        root.addLayout(row)
        self._reparse()

    def _reparse(self) -> None:
        self.links = extract_post_links(self._editor.toPlainText())
        count = len(self.links)
        self._status.setText(f"{count} link{'s' * (count != 1)} found")
        self._add.setEnabled(count > 0)
