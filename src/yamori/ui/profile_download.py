# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Download the posts of an X profile: pick what to keep, look through the timeline, queue."""

from __future__ import annotations

import threading
from datetime import date
from enum import Enum, auto
from functools import partial
from typing import Final

from PySide6.QtCore import QDate, QObject, Qt, Signal
from PySide6.QtGui import QCloseEvent, QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QProgressBar,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from yamori.domain.links import PostLink
from yamori.domain.models import Author
from yamori.providers.base import PostUnavailableError, ProviderError
from yamori.providers.timeline import ProfileLister
from yamori.services.profile_scan import ProfileFilter, ScanProgress, ScanResult, scan_profile
from yamori.storage.repository import LinkState, Repository
from yamori.ui import icons
from yamori.ui.theme import TOKENS
from yamori.ui.widgets import PlainLabel, button, expanding
from yamori.ui.workers import BackgroundRunner

_MAX_LIMIT: Final = 100_000
_DATE_FORMAT: Final = "yyyy-MM-dd"


class _Stage(Enum):
    SETUP = auto()
    SCANNING = auto()
    DONE = auto()


class _Relay(QObject):
    """Carries progress from the scan thread to the dialog, on the GUI thread."""

    progress = Signal(object)


class ProfileDownloadDialog(QDialog):
    """Filter window for saving a profile's posts. The posts go to the queue as links."""

    queue_requested = Signal(list)  # list[PostLink]

    def __init__(
        self,
        author: Author,
        lister: ProfileLister,
        repository: Repository,
        runner: BackgroundRunner,
        *,
        fxtwitter_off: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._author = author
        self._lister = lister
        self._repository = repository
        self._runner = runner
        self._cancel = threading.Event()
        self._stage = _Stage.SETUP
        self._closed = False
        self._links: list[PostLink] = []
        self._relay = _Relay(self)
        self._relay.progress.connect(self._on_progress)

        self.setWindowTitle(f"Download posts from @{author.handle}")
        self.setMinimumWidth(560)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)
        root.addWidget(PlainLabel(f"Download posts from @{author.handle}", "subtitle"))
        intro = PlainLabel(
            "Choose which posts to keep. Yamori looks through the profile, newest first, "
            "and adds the matching posts to the queue.",
            "muted",
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        self._form = QWidget()
        grid = QGridLayout(self._form)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)

        self._photos = QCheckBox("Photos")
        self._videos = QCheckBox("Videos")
        self._gifs = QCheckBox("GIFs")
        self._text = QCheckBox("Text only")
        self._text.setToolTip("Posts without any photo, video or GIF")
        for box in (self._photos, self._videos, self._gifs):
            box.setChecked(True)
        grid.addWidget(PlainLabel("Posts with", "muted"), 0, 0)
        grid.addLayout(_row(self._photos, self._videos, self._gifs, self._text), 0, 1)

        self._reposts = QCheckBox("Reposts")
        self._reposts.setToolTip("Posts by other accounts that this profile reposted")
        self._replies = QCheckBox("Replies")
        self._replies.setToolTip(
            "Replies to other accounts. Threads the author continues are always included."
        )
        grid.addWidget(PlainLabel("Also include", "muted"), 1, 0)
        grid.addLayout(_row(self._reposts, self._replies), 1, 1)

        today = QDate.currentDate()
        self._since_on = QCheckBox("From")
        self._since = _date_edit(today.addYears(-1))
        self._until_on = QCheckBox("to")
        self._until = _date_edit(today)
        self._since_on.toggled.connect(self._since.setEnabled)
        self._until_on.toggled.connect(self._until.setEnabled)
        grid.addWidget(PlainLabel("Posted", "muted"), 2, 0)
        grid.addLayout(_row(self._since_on, self._since, self._until_on, self._until), 2, 1)

        self._limit = QSpinBox()
        self._limit.setRange(0, _MAX_LIMIT)
        self._limit.setSingleStep(50)
        self._limit.setSpecialValueText("All")
        self._limit.setSuffix(" newest")
        self._limit.setValue(0)
        self._limit.setMinimumWidth(130)
        self._limit.setToolTip("Stop after this many matching posts. 0 means all of them.")
        grid.addWidget(PlainLabel("How many", "muted"), 3, 0)
        grid.addLayout(_row(self._limit), 3, 1)
        root.addWidget(self._form)

        for box in (self._photos, self._videos, self._gifs, self._text):
            box.toggled.connect(self._sync_buttons)

        notice = PlainLabel(
            "X shows profiles only to signed-in visitors, so the list of posts comes from "
            "FxTwitter, which sees which profile you look up. The posts themselves are then "
            "saved like any other link.",
            "faint",
        )
        notice.setWordWrap(True)
        root.addWidget(notice)
        self._consent = QCheckBox("Use FxTwitter for this list")
        self._consent.setToolTip("FxTwitter is turned off in Settings; this only applies here")
        self._consent.setVisible(fxtwitter_off)
        self._consent.toggled.connect(self._sync_buttons)
        root.addWidget(self._consent)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setTextVisible(False)
        keep_space = self._progress.sizePolicy()
        keep_space.setRetainSizeWhenHidden(True)  # the dialog keeps its size while it works
        self._progress.setSizePolicy(keep_space)
        self._progress.hide()
        root.addWidget(self._progress)
        self._status = PlainLabel("", "muted")
        self._status.setWordWrap(True)
        self._status.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._status.setMinimumHeight(self._status.fontMetrics().lineSpacing() * 3)
        root.addWidget(self._status)

        buttons = QHBoxLayout()
        buttons.addWidget(expanding())
        self._close = button("Cancel", variant="ghost")
        self._close.clicked.connect(self.close)
        buttons.addWidget(self._close)
        self._back = button("Change filter", variant="ghost")
        self._back.clicked.connect(self._edit_filter)
        self._back.hide()
        buttons.addWidget(self._back)
        self._action = button("Find posts", "search", "primary")
        widest = self._action.fontMetrics().horizontalAdvance("Nothing new to download")
        self._action.setMinimumWidth(widest + 64)
        self._action.clicked.connect(self._act)
        buttons.addWidget(self._action)
        root.addLayout(buttons)
        self._sync_buttons()

    @property
    def handle(self) -> str:
        return self._author.handle

    def wanted(self) -> ProfileFilter:
        return ProfileFilter(
            photos=self._photos.isChecked(),
            videos=self._videos.isChecked(),
            gifs=self._gifs.isChecked(),
            text_only=self._text.isChecked(),
            reposts=self._reposts.isChecked(),
            replies=self._replies.isChecked(),
            since=_day(self._since) if self._since_on.isChecked() else None,
            until=_day(self._until) if self._until_on.isChecked() else None,
            limit=self._limit.value() or None,
        )

    # -- stages ----------------------------------------------------------------------------

    def _act(self) -> None:
        match self._stage:
            case _Stage.SETUP:
                self._start()
            case _Stage.SCANNING:
                self._cancel.set()
                self._action.setEnabled(False)
                self._status.setText("Stopping after this page…")
            case _Stage.DONE:
                if self._links:
                    self.queue_requested.emit(self._links)
                self.accept()

    def _start(self) -> None:
        wanted = self.wanted()
        since, until = wanted.since, wanted.until
        if since is not None and until is not None and since > until:
            self._show_status("The start date is after the end date.")
            return
        self._stage = _Stage.SCANNING
        self._cancel = threading.Event()
        cancel, relay, handle = self._cancel, self._relay, self._author.handle

        def report(progress: ScanProgress) -> None:
            try:
                relay.progress.emit(progress)
            except RuntimeError:  # the dialog was closed and deleted meanwhile
                cancel.set()

        self._runner.submit(
            partial(scan_profile, self._lister, handle, wanted, cancel=cancel, on_progress=report),
            partial(self._on_finished, cancel),
            partial(self._on_failed, cancel),
        )
        self._form.setEnabled(False)
        self._consent.setEnabled(False)
        self._progress.show()
        self._show_status(f"Looking up @{handle}…")
        self._action.setText("Stop")
        self._action.setIcon(_primary_icon("close"))
        self._back.hide()

    def _on_progress(self, progress: ScanProgress) -> None:
        if self._closed or self._stage is not _Stage.SCANNING:
            return
        reached = f", back to {progress.reached.isoformat()}" if progress.reached else ""
        matched = "1 matches" if progress.matched == 1 else f"{progress.matched} match"
        self._show_status(f"Looked through {progress.seen} posts{reached}. {matched} so far.")

    def _on_finished(self, token: threading.Event, result: ScanResult) -> None:
        if self._closed or token is not self._cancel or self._stage is not _Stage.SCANNING:
            return
        self._stage = _Stage.DONE
        self._progress.hide()
        self._back.show()
        links = result.links()
        states = self._repository.states(link.post_id for link in links)
        archived = sum(states.get(link.post_id) is LinkState.ARCHIVED for link in links)
        deleted = sum(states.get(link.post_id) is LinkState.DISMISSED for link in links)
        self._links = [
            link
            for link in links
            if states.get(link.post_id) not in {LinkState.ARCHIVED, LinkState.DISMISSED}
        ]
        lines = [_found_line(result)]
        if archived:
            lines.append(f"{archived} already in your library.")
        if deleted:
            lines.append(f"{deleted} you deleted before {'is' if deleted == 1 else 'are'} skipped.")
        if result.error:
            lines.append(f"FxTwitter stopped answering, so the list may be short ({result.error}).")
        elif result.complete and result.seen:
            lines.append("That is as far back as the timeline goes.")
        self._show_status(" ".join(lines))
        count = len(self._links)
        self._action.setEnabled(count > 0)
        self._action.setIcon(_primary_icon("queue"))
        self._action.setText(
            f"Download {count} post{'s' * (count != 1)}" if count else "Nothing new to download"
        )

    def _on_failed(self, token: threading.Event, error: Exception) -> None:
        if self._closed or token is not self._cancel or self._stage is not _Stage.SCANNING:
            return
        if isinstance(error, PostUnavailableError):
            message = f"Couldn't open @{self._author.handle}: {error}."
        elif isinstance(error, ProviderError):
            message = f"FxTwitter isn't answering right now ({error}). Try again in a minute."
        else:
            message = f"Something went wrong: {error}"
        self._edit_filter()
        self._show_status(message)

    def _edit_filter(self) -> None:
        self._cancel.set()
        self._stage = _Stage.SETUP
        self._links = []
        self._form.setEnabled(True)
        self._consent.setEnabled(True)
        self._progress.hide()
        self._status.setText("")
        self._back.hide()
        self._action.setText("Find posts")
        self._action.setIcon(_primary_icon("search"))
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        if self._stage is not _Stage.SETUP:
            return
        allowed = not self._consent.isVisible() or self._consent.isChecked()
        self._action.setEnabled(self.wanted().wants_anything and allowed)

    def _show_status(self, text: str) -> None:
        self._status.setText(text)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._cancel.set()
        super().closeEvent(event)

    def done(self, result: int) -> None:
        self._closed = True
        self._cancel.set()
        super().done(result)


def _found_line(result: ScanResult) -> str:
    matched, seen = len(result.matched), result.seen
    noun = "post matches" if matched == 1 else "posts match"
    stopped = " before you stopped" if result.stopped else ""
    return f"{matched} {noun} out of {seen} looked through{stopped}."


def _primary_icon(name: str) -> QIcon:
    return icons.icon(name, TOKENS.accent_ink)


def _row(*widgets: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(14)
    for widget in widgets:
        row.addWidget(widget)
    row.addStretch(1)
    return row


def _date_edit(initial: QDate) -> QDateEdit:
    edit = QDateEdit(initial)
    edit.setDisplayFormat(_DATE_FORMAT)
    edit.setCalendarPopup(True)
    edit.setMaximumDate(QDate.currentDate().addDays(1))
    edit.setEnabled(False)
    edit.setMinimumWidth(130)
    edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return edit


def _day(edit: QDateEdit) -> date:
    value = edit.date()
    return date(value.year(), value.month(), value.day()) if value.isValid() else date.today()
