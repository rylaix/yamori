# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Background execution with results delivered on the GUI thread."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from functools import partial
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal

from yamori.domain.links import PostLink
from yamori.services.archiver import ArchiveOutcome, Archiver
from yamori.storage.repository import LinkState

log = logging.getLogger(__name__)


class _Signals(QObject):
    succeeded = Signal(object)
    failed = Signal(object)


class _Job(QRunnable):
    def __init__(self, work: Callable[[], Any], signals: _Signals) -> None:
        super().__init__()
        self._work = work
        self._signals = signals

    def run(self) -> None:
        try:
            result = self._work()
        except Exception as exc:  # reported to the GUI thread, never swallowed
            log.exception("Background job failed")
            self._signals.failed.emit(exc)
        else:
            self._signals.succeeded.emit(result)


class BackgroundRunner(QObject):
    def __init__(self, max_threads: int, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max_threads)
        self._live: set[_Signals] = set()

    def set_max_threads(self, count: int) -> None:
        self._pool.setMaxThreadCount(count)

    def submit[T](
        self,
        work: Callable[[], T],
        on_success: Callable[[T], None],
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        signals = _Signals()
        self._live.add(signals)
        queued = Qt.ConnectionType.QueuedConnection

        def finish(handler: Callable[[Any], None] | None, value: Any) -> None:
            self._live.discard(signals)
            if handler is not None:
                handler(value)

        signals.succeeded.connect(partial(finish, on_success), queued)
        signals.failed.connect(partial(finish, on_error), queued)
        self._pool.start(_Job(work, signals))

    def shutdown(self, timeout_ms: int = 4000) -> None:
        self._pool.clear()
        self._pool.waitForDone(timeout_ms)


class ArchiveQueue(QObject):
    """De-duplicating job queue on top of the runner, with batch progress reporting."""

    outcome = Signal(object)
    progress = Signal(int, int)
    drained = Signal(int, int)  # archived, not archived: this batch only

    def __init__(
        self, archiver: Archiver, runner: BackgroundRunner, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._archiver = archiver
        self._runner = runner
        self._active: set[str] = set()
        self._done = 0
        self._total = 0
        self._failed = 0

    @property
    def busy(self) -> bool:
        return bool(self._active)

    def is_active(self, post_id: str) -> bool:
        return post_id in self._active

    def submit(self, links: Iterable[PostLink]) -> int:
        accepted = 0
        for link in links:
            if link.post_id in self._active:
                continue
            self._active.add(link.post_id)
            self._total += 1
            accepted += 1
            self._runner.submit(
                partial(self._archiver.archive, link),
                self._finish,
                partial(self._crashed, link.post_id),
            )
        if accepted:
            self.progress.emit(self._done, self._total)
        return accepted

    def _crashed(self, post_id: str, error: Exception) -> None:
        self._finish(
            ArchiveOutcome(post_id, LinkState.FAILED, message=f"Unexpected error: {error}")
        )

    def _finish(self, outcome: ArchiveOutcome) -> None:
        self._active.discard(outcome.post_id)
        self._done += 1
        if outcome.state in (LinkState.FAILED, LinkState.UNAVAILABLE):
            self._failed += 1
        self.outcome.emit(outcome)
        self.progress.emit(self._done, self._total)
        if not self._active:
            done, failed = self._done, self._failed
            self._done = self._total = self._failed = 0
            self.drained.emit(done - failed, failed)
