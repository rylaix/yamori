# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Export window: choose which posts and files go into the export, and how it is split."""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QDate, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from yamori.domain.models import Source
from yamori.services.library_transfer import (
    DateField,
    ExportOptions,
    ExportPlan,
    LibraryCatalog,
    plan_export,
)
from yamori.storage.repository import Folder
from yamori.ui.formatting import file_size
from yamori.ui.widgets import (
    ChevronComboBox,
    PlainLabel,
    button,
    date_field,
    expanding,
    picked_day,
)

_ALL: Final = "all"
_FAVORITES: Final = "favorites"
_SPLITS: Final = (
    (None, "One file"),
    (500 * 10**6, "Parts of 500 MB"),
    (1000 * 10**6, "Parts of 1 GB"),
    (2000 * 10**6, "Parts of 2 GB"),
    (4000 * 10**6, "Parts of 4 GB (fits FAT32 drives)"),
)


class ExportDialog(QDialog):
    """Emits `export_requested` with the plan once the user picks Export."""

    export_requested = Signal(object)  # ExportPlan

    def __init__(self, folders: list[Folder], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export library")
        self.setMinimumWidth(580)
        self._catalog: LibraryCatalog | None = None
        self._plan: ExportPlan | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)
        root.addWidget(PlainLabel("Export library", "subtitle"))
        intro = PlainLabel(
            "Choose what goes into the .yamori file. Every file Yamori writes can be imported on "
            "its own, also when the export is split into parts.",
            "muted",
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)

        self._which = ChevronComboBox()
        self._which.addItem("All posts", _ALL)
        self._which.addItem("Favorites", _FAVORITES)
        for folder in folders:
            self._which.addItem(f"Folder: {folder.name}", folder.name)
        self._which.setMinimumWidth(220)
        self._x = QCheckBox("X")
        self._pinterest = QCheckBox("Pinterest")
        for box in (self._x, self._pinterest):
            box.setChecked(True)
        grid.addWidget(PlainLabel("Posts", "muted"), 0, 0)
        grid.addLayout(_row(self._which, self._x, self._pinterest), 0, 1)

        self._dated_by = ChevronComboBox()
        self._dated_by.addItem("Saved", DateField.SAVED)
        self._dated_by.addItem("Posted", DateField.POSTED)
        today = QDate.currentDate()
        self._since_on = QCheckBox("from")
        self._since = date_field(today.addYears(-1))
        self._until_on = QCheckBox("to")
        self._until = date_field(today)
        self._since_on.toggled.connect(self._since.setEnabled)
        self._until_on.toggled.connect(self._until.setEnabled)
        grid.addWidget(PlainLabel("Dates", "muted"), 1, 0)
        grid.addLayout(
            _row(self._dated_by, self._since_on, self._since, self._until_on, self._until), 1, 1
        )

        self._photos = QCheckBox("Photos and GIFs")
        self._videos = QCheckBox("Videos")
        for box in (self._photos, self._videos):
            box.setChecked(True)
        grid.addWidget(PlainLabel("Files", "muted"), 2, 0)
        grid.addLayout(_row(self._photos, self._videos), 2, 1)

        self._queue = QCheckBox("Queue")
        self._queue.setToolTip(
            "Links not downloaded yet, and the posts you deleted, so they stay deleted"
        )
        self._boards = QCheckBox("Followed boards")
        for box in (self._queue, self._boards):
            box.setChecked(True)
        grid.addWidget(PlainLabel("Also", "muted"), 3, 0)
        grid.addLayout(_row(self._queue, self._boards), 3, 1)

        self._split = ChevronComboBox()
        for value, label in _SPLITS:
            self._split.addItem(label, value)
        self._split.setMinimumWidth(220)
        grid.addWidget(PlainLabel("Split", "muted"), 4, 0)
        grid.addLayout(_row(self._split), 4, 1)
        root.addLayout(grid)

        note = PlainLabel(
            "Profile pictures always come along. Posts exported without some of their files "
            "show without them after importing, and Download again fetches them anew.",
            "faint",
        )
        note.setWordWrap(True)
        root.addWidget(note)
        self._summary = PlainLabel("Counting files…", "muted")
        root.addWidget(self._summary)

        buttons = QHBoxLayout()
        buttons.addWidget(expanding())
        cancel = button("Cancel", variant="ghost")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self._export = button("Export…", "queue", "primary")
        self._export.setEnabled(False)
        self._export.clicked.connect(self._accept)
        buttons.addWidget(self._export)
        root.addLayout(buttons)

        for box in (
            self._x, self._pinterest, self._since_on, self._until_on, self._photos,
            self._videos, self._queue, self._boards,
        ):  # fmt: skip
            box.toggled.connect(self._replan)
        for combo in (self._which, self._dated_by, self._split):
            combo.currentIndexChanged.connect(self._replan)
        for edit in (self._since, self._until):
            edit.dateChanged.connect(self._replan)

    def set_catalog(self, catalog: LibraryCatalog) -> None:
        self._catalog = catalog
        self._replan()

    def options(self) -> ExportOptions:
        which = self._which.currentData()
        sources = {s for s, box in ((Source.X, self._x), (Source.PINTEREST, self._pinterest))
                   if box.isChecked()}  # fmt: skip
        return ExportOptions(
            favorites_only=which == _FAVORITES,
            folder=which if which not in {_ALL, _FAVORITES} else None,
            sources=frozenset(sources),
            dated_by=DateField(self._dated_by.currentData()),
            since=picked_day(self._since) if self._since_on.isChecked() else None,
            until=picked_day(self._until) if self._until_on.isChecked() else None,
            photos=self._photos.isChecked(),
            videos=self._videos.isChecked(),
            queue=self._queue.isChecked(),
            boards=self._boards.isChecked(),
            part_bytes=self._split.currentData(),
        )

    def _replan(self, *_: object) -> None:
        if self._catalog is None:
            return
        options = self.options()
        if options.since and options.until and options.since > options.until:
            self._plan = None
            self._summary.setText("The start date is after the end date.")
            self._export.setEnabled(False)
            return
        plan = plan_export(self._catalog, options)
        self._plan = plan
        files = len(plan.parts)
        noun = "post" if plan.posts == 1 else "posts"
        split = f", in {files} files" if files > 1 else ""
        self._summary.setText(f"{plan.posts} {noun}, about {file_size(plan.size)}{split}.")
        self._export.setEnabled(not plan.empty)

    def _accept(self) -> None:
        if self._plan is not None and not self._plan.empty:
            self.export_requested.emit(self._plan)
            self.accept()


def _row(*widgets: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(12)
    for widget in widgets:
        row.addWidget(widget)
    row.addStretch(1)
    return row
