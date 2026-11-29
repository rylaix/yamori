# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Project-local filesystem layout.

Everything the application reads or writes lives below a single root directory (the project
folder by default). Nothing is written to $HOME, /tmp or any system location.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Final

HOME_OVERRIDE_VAR: Final = "YAMORI_HOME"
_PRIVATE_DIR_MODE: Final = 0o700


@dataclass(frozen=True)
class AppPaths:
    root: Path

    @classmethod
    def discover(cls) -> AppPaths:
        override = os.environ.get(HOME_OVERRIDE_VAR)
        # src/yamori/paths.py -> parents[2] is the project root.
        root = Path(override) if override else Path(__file__).resolve().parents[2]
        return cls(root.resolve())

    @cached_property
    def data(self) -> Path:
        return self.root / "data"

    @cached_property
    def posts(self) -> Path:
        return self.data / "posts"

    @cached_property
    def database(self) -> Path:
        return self.data / "library.sqlite3"

    @cached_property
    def settings_file(self) -> Path:
        return self.data / "settings.json"

    @cached_property
    def logs(self) -> Path:
        return self.data / "logs"

    @cached_property
    def inbox(self) -> Path:
        """Drop folder for Telegram exports (reachable from inside the sandbox)."""
        return self.root / "inbox"

    @cached_property
    def runtime(self) -> Path:
        """Redirect target for XDG config/cache/state of Qt and its native libraries."""
        return self.root / ".runtime"

    @cached_property
    def tmp(self) -> Path:
        return self.runtime / "tmp"

    def ensure(self) -> None:
        for directory in (self.data, self.posts, self.logs, self.inbox, self.runtime, self.tmp):
            directory.mkdir(mode=_PRIVATE_DIR_MODE, parents=True, exist_ok=True)

    def contains(self, candidate: Path) -> bool:
        return candidate.resolve().is_relative_to(self.root)
