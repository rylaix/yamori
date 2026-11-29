# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The confirmation step every outbound link goes through."""

from __future__ import annotations

from enum import Enum, auto
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from yamori.services.link_safety import LinkAssessment, Severity
from yamori.ui import icons
from yamori.ui.theme import TOKENS
from yamori.ui.widgets import PlainLabel, button, expanding


class LinkDecision(Enum):
    CANCEL = auto()
    COPY = auto()
    OPEN = auto()


_SEVERITY_STYLE: Final = {
    Severity.BLOCKER: ("FindingBlocker", "ban", TOKENS.danger),
    Severity.WARNING: ("FindingWarning", "alert", TOKENS.warning),
    Severity.INFO: ("FindingInfo", "info", TOKENS.accent),
}


class LinkConfirmDialog(QDialog):
    def __init__(
        self, assessment: LinkAssessment, *, can_launch: bool, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.decision = LinkDecision.CANCEL
        self._assessment = assessment
        self.setWindowTitle("Open external link?")
        self.setMinimumWidth(520)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        header = QHBoxLayout()
        glyph = QLabel()
        state = "ban" if assessment.blocked else ("alert" if assessment.risky else "shield")
        tint = (
            TOKENS.danger
            if assessment.blocked
            else (TOKENS.warning if assessment.risky else TOKENS.accent)
        )
        glyph.setPixmap(icons.pixmap(state, tint, 28))
        header.addWidget(glyph)
        header.addSpacing(6)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        heading = (
            "This link cannot be opened" if assessment.blocked else "You are about to leave Yamori"
        )
        titles.addWidget(PlainLabel(heading, "subtitle"))
        if assessment.display_host:
            titles.addWidget(PlainLabel(f"Destination: {assessment.display_host}", "muted"))
        header.addLayout(titles, 1)
        root.addLayout(header)

        url_box = QPlainTextEdit(assessment.url or assessment.original)
        url_box.setObjectName("UrlBox")
        url_box.setReadOnly(True)
        url_box.setFixedHeight(76)
        url_box.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        root.addWidget(url_box)

        for finding in assessment.findings:
            root.addWidget(_finding_row(finding.severity, finding.message))

        self._acknowledge = QCheckBox("I understand the risks and still want to continue")
        self._acknowledge.setVisible(assessment.risky and not assessment.blocked)
        root.addWidget(self._acknowledge)

        if not can_launch and not assessment.blocked:
            root.addWidget(
                PlainLabel(
                    "Yamori runs in a sandbox without access to your browser. The link will be "
                    "copied to the clipboard instead.",
                    "faint",
                )
            )

        actions = QHBoxLayout()
        actions.addWidget(expanding())
        cancel = button("Cancel", variant="ghost")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        copy = button("Copy link", "copy")
        copy.setEnabled(bool(assessment.url))
        copy.clicked.connect(lambda: self._finish(LinkDecision.COPY))
        actions.addWidget(copy)
        if can_launch and not assessment.blocked:
            self._open = button("Open in browser", "external", variant="primary")
            self._open.clicked.connect(lambda: self._finish(LinkDecision.OPEN))
            self._open.setEnabled(not assessment.risky)
            self._acknowledge.toggled.connect(self._open.setEnabled)
            actions.addWidget(self._open)
        root.addLayout(actions)
        cancel.setFocus()

    def _finish(self, decision: LinkDecision) -> None:
        if decision is LinkDecision.COPY:
            QGuiApplication.clipboard().setText(self._assessment.url)
        self.decision = decision
        self.accept()


def _finding_row(severity: Severity, message: str) -> QWidget:
    object_name, icon_name, color = _SEVERITY_STYLE[severity]
    row = QWidget()
    row.setObjectName(object_name)
    row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(12, 9, 12, 9)
    layout.setSpacing(10)
    glyph = QLabel()
    glyph.setPixmap(icons.pixmap(icon_name, color, 16))
    glyph.setAlignment(Qt.AlignmentFlag.AlignTop)
    layout.addWidget(glyph)
    text = PlainLabel(message)
    text.setWordWrap(True)
    layout.addWidget(text, 1)
    return row
