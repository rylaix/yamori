# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The list of followed Pinterest boards, with their last check and sync controls."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from yamori.storage.repository import BoardRecord
from yamori.ui.widgets import PlainLabel, button, expanding


class BoardsDialog(QDialog):
    check_requested = Signal()
    unfollow_requested = Signal(int)
    open_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Pinterest boards")
        self.setMinimumSize(720, 420)
        self._boards: list[BoardRecord] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)
        root.addWidget(PlainLabel("Followed boards", "subtitle"))
        hint = PlainLabel(
            "Yamori checks these boards for new pins when it starts and every few hours, through "
            "the Pinterest window. Each board has a folder of its own. Pins removed from a board "
            "on Pinterest stay in your library and in the folder.",
            "muted",
        )
        hint.setWordWrap(True)
        root.addWidget(hint)
        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(("Board", "Pins", "Removed on Pinterest", "Checked"))
        self._table.verticalHeader().hide()
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self._table, 1)
        self._empty = PlainLabel(
            "No boards yet. Open a board in the Pinterest window and press Follow board.", "muted"
        )
        root.addWidget(self._empty)

        row = QHBoxLayout()
        unfollow = button(
            "Unfollow", "folder_minus", "ghost", "Stop syncing (folder and pins stay)"
        )
        unfollow.clicked.connect(self._unfollow)
        row.addWidget(unfollow)
        open_window = button("Open Pinterest", "pin", "ghost")
        open_window.clicked.connect(self.open_requested)
        row.addWidget(open_window)
        row.addWidget(expanding())
        self._check = button("Check now", "refresh", "primary", "Look for new pins on every board")
        self._check.clicked.connect(self.check_requested)
        row.addWidget(self._check)
        close = button("Close", variant="ghost")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        root.addLayout(row)

    def set_boards(self, boards: Sequence[BoardRecord], checking: bool) -> None:
        self._boards = list(boards)
        self._table.setRowCount(len(self._boards))
        for index, board in enumerate(self._boards):
            checked = "Checking…" if checking else _when(board.checked_at)
            if board.error and not checking:
                checked = f"{checked}: {board.error}"
            cells = (board.name, str(board.pins), str(board.removed or ""), checked)
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(board.url if column == 0 else text)
                if column in {1, 2}:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self._table.setItem(index, column, item)
        self._table.setVisible(bool(self._boards))
        self._empty.setVisible(not self._boards)
        self._check.setEnabled(bool(self._boards) and not checking)

    def _unfollow(self) -> None:
        row = self._table.currentRow()
        if 0 <= row < len(self._boards):
            self.unfollow_requested.emit(self._boards[row].id)


def _when(moment: datetime | None) -> str:
    if moment is None:
        return "Not yet"
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")
