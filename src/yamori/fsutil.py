# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Small, safe filesystem primitives."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

_PRIVATE_FILE_MODE = 0o600


def atomic_write_bytes(path: Path, payload: bytes) -> None:
    """Write `payload` so readers observe either the old or the new file, never a torn one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.chmod(_PRIVATE_FILE_MODE)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, document: Any) -> None:
    payload = json.dumps(document, ensure_ascii=False, indent=2, sort_keys=False)
    atomic_write_bytes(path, payload.encode("utf-8"))
