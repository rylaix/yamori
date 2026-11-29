# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Give freed memory back to the operating system.

Decoding images churns through large short-lived buffers. glibc's allocator keeps freed
memory around for reuse instead of returning it, so after browsing a while the process looks
much bigger than what it actually uses (about 70 MB more in measurements on a real library).
`malloc_trim` hands those pages back. It's cheap, so it runs on a relaxed timer, and it is
skipped entirely where glibc isn't available.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
from typing import Final

from PySide6.QtCore import QObject, QTimer

log = logging.getLogger(__name__)

_INTERVAL_MS: Final = 20_000


def _load_trim() -> ctypes._CFuncPtr | None:  # type: ignore[name-defined]
    # "libc.so.6" first: find_library() shells out to ldconfig, which the sandbox may lack.
    for name in ("libc.so.6", ctypes.util.find_library("c")):
        if not name:
            continue
        try:
            trim = ctypes.CDLL(name).malloc_trim
            break
        except (OSError, AttributeError):  # missing, or not glibc (musl, macOS...)
            continue
    else:
        return None
    trim.argtypes = [ctypes.c_size_t]
    trim.restype = ctypes.c_int
    return trim


class HeapTrimmer(QObject):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._trim = _load_trim()
        self._timer = QTimer(self)
        self._timer.setInterval(_INTERVAL_MS)
        self._timer.timeout.connect(self.trim)
        if self._trim is not None:
            self._timer.start()

    @property
    def available(self) -> bool:
        return self._trim is not None

    def trim(self) -> None:
        if self._trim is not None:
            self._trim(0)
