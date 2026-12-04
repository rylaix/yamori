# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Queue: every discovered link and its archiving state."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final

from PySide6.QtCore import (
    QEasingCurve,
    QItemSelection,
    QItemSelectionModel,
    QPropertyAnimation,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QProgressBar,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from yamori.storage.repository import LinkRecord, LinkState
from yamori.ui import motion
from yamori.ui.models import LinkTableModel
from yamori.ui.widgets import PlainLabel, button, expanding


class QueuePage(QWidget):
    import_requested = Signal()
    paste_requested = Signal()
    archive_pending_requested = Signal()
    retry_requested = Signal()
    remove_requested = Signal(list)
    requeue_requested = Signal(list)
    boards_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Page")
        # Its buttons drop their labels when space runs out (see resizeEvent), so the page
        # never needs the room the labels take. Hidden, it still sets the window's minimum.
        self.setMinimumWidth(520)
        self._model = LinkTableModel()

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 20)
        root.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(12)
        header.addWidget(PlainLabel("Queue", "title"))
        header.addWidget(PlainLabel("キュー", "jp"), alignment=Qt.AlignmentFlag.AlignVCenter)
        self._summary = PlainLabel("", "mono")
        header.addWidget(self._summary, alignment=Qt.AlignmentFlag.AlignBottom)
        header.addWidget(expanding())
        import_button = button("Import Telegram export", "import", "primary", "Ctrl+I")
        import_button.clicked.connect(self.import_requested)
        paste = button(
            "Paste links", "paste", None, "Paste text containing X or Pinterest links (Ctrl+V)"
        )
        paste.clicked.connect(self.paste_requested)
        boards = button("Pinterest boards", "pin", "ghost", "Boards you follow and their sync")
        boards.clicked.connect(self.boards_requested)
        header.addWidget(boards)
        header.addWidget(paste)
        header.addWidget(import_button)
        root.addLayout(header)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self._archive = button("Archive pending", "queue", None, "Download all pending posts")
        self._archive.clicked.connect(self.archive_pending_requested)
        self._retry = button(
            "Retry failed", "refresh", "ghost", "Try failed and unavailable posts again"
        )
        self._retry.clicked.connect(self.retry_requested)
        self._requeue = button("Retry selected", "refresh", "ghost")
        self._requeue.clicked.connect(lambda: self.requeue_requested.emit(self._selected_ids()))
        self._remove = button(
            "Remove selected", "trash", "ghost", "Forget these links (archived posts are kept)"
        )
        self._remove.clicked.connect(lambda: self.remove_requested.emit(self._selected_ids()))
        for widget in (self._archive, self._retry, self._requeue, self._remove):
            toolbar.addWidget(widget)
        toolbar.addWidget(expanding())
        self._activity = PlainLabel("", "muted")
        toolbar.addWidget(self._activity)
        self._progress = QProgressBar()
        self._progress.setFixedWidth(180)
        self._progress.setTextVisible(False)
        self._progress.hide()
        self._progress_glide = QPropertyAnimation(self._progress, b"value", self)
        self._progress_glide.setEasingCurve(QEasingCurve.Type.OutCubic)
        toolbar.addWidget(self._progress)
        self._pulse = QVariantAnimation(self)  # breathing "Working…" status of active rows
        self._pulse.setStartValue(0.0)
        self._pulse.setEndValue(1.0)
        self._pulse.setDuration(1400)
        self._pulse.setLoopCount(-1)
        self._pulse.valueChanged.connect(self._on_pulse)
        root.addLayout(toolbar)

        self._table = QTableView()
        self._table.setModel(self._model)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table.setAlternatingRowColors(True)
        self._table.setShowGrid(False)
        self._table.setWordWrap(False)
        self._table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._table.verticalHeader().hide()
        self._table.verticalHeader().setDefaultSectionSize(38)
        header_view = self._table.horizontalHeader()
        header_view.setHighlightSections(False)
        header_view.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for column, mode in enumerate(
            (
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Interactive,
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Stretch,
            )
        ):
            header_view.setSectionResizeMode(column, mode)
        header_view.resizeSection(1, 360)
        self._table.selectionModel().selectionChanged.connect(self._sync_buttons)
        frame = QFrame()
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._table)
        root.addWidget(frame, 1)

        hint = PlainLabel(
            "Tip: drop a Telegram result.json or messages.html anywhere on the window, or put "
            "it in the project's inbox/ folder.",
            "faint",
        )
        hint.setWordWrap(True)
        root.addWidget(hint)
        self._compactable = [
            (widget, widget.text(), widget.toolTip())
            for widget in (self._archive, self._retry, self._requeue, self._remove, paste)
        ]
        self._sync_buttons()

    # Columns hidden first when space runs out: Updated, Tries, Source, then Details.
    _COLUMN_BREAKPOINTS: Final = ((4, 1000), (3, 900), (2, 780), (5, 640))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        width = self.width()
        for column, minimum in self._COLUMN_BREAKPOINTS:
            self._table.setColumnHidden(column, width < minimum)
        compact = width < 920
        for widget, label, tip in self._compactable:
            widget.setText("" if compact else label)
            widget.setToolTip(tip or label)

    def set_records(self, records: Sequence[LinkRecord], working: set[str]) -> None:
        selected = set(self._selected_ids())
        self._model.reset(records, working)
        if working and motion.enabled():
            if self._pulse.state() != QVariantAnimation.State.Running:
                self._pulse.start()
        else:
            self._pulse.stop()
            self._model.set_pulse(1.0)
        restored = QItemSelection()
        last_column = self._model.columnCount() - 1
        for row in range(self._model.rowCount()):
            if self._model.record(row).post_id in selected:
                restored.select(self._model.index(row, 0), self._model.index(row, last_column))
        self._table.selectionModel().select(
            restored, QItemSelectionModel.SelectionFlag.ClearAndSelect
        )
        counts = dict.fromkeys(LinkState, 0)
        for record in records:
            counts[record.state] += 1
        parts = [
            f"{counts[LinkState.ARCHIVED]} archived",
            f"{counts[LinkState.PENDING]} pending",
        ]
        if counts[LinkState.FAILED]:
            parts.append(f"{counts[LinkState.FAILED]} failed")
        if counts[LinkState.UNAVAILABLE]:
            parts.append(f"{counts[LinkState.UNAVAILABLE]} unavailable")
        self._summary.setText(" · ".join(parts))
        self._archive.setEnabled(counts[LinkState.PENDING] > len(working))
        self._retry.setEnabled(bool(counts[LinkState.FAILED] or counts[LinkState.UNAVAILABLE]))
        self._sync_buttons()

    def set_progress(self, done: int, total: int) -> None:
        active = total > 0 and done < total
        was_visible = self._progress.isVisible()
        self._progress.setVisible(active)
        self._progress.setRange(0, max(total, 1))
        self._progress_glide.stop()
        if active and was_visible:
            self._progress_glide.setDuration(motion.ms(motion.SLOW))
            self._progress_glide.setStartValue(self._progress.value())
            self._progress_glide.setEndValue(done)
            self._progress_glide.start()
        else:
            self._progress.setValue(done)
        self._activity.setText(f"Archiving {done} / {total}" if active else "")

    def _on_pulse(self, value: float) -> None:
        # 0.45 .. 1.0 opacity, eased by a sine so the rhythm feels like breathing.
        self._model.set_pulse(0.725 + 0.275 * math.cos(float(value) * 2 * math.pi))

    def _selected_ids(self) -> list[str]:
        rows = {index.row() for index in self._table.selectionModel().selectedRows()}
        return [self._model.record(row).post_id for row in sorted(rows)]

    def _sync_buttons(self, *_: object) -> None:
        has_selection = self._table.selectionModel().hasSelection()
        self._remove.setEnabled(has_selection)
        self._requeue.setEnabled(has_selection)
