# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from yamori.isolation.contract import Reply, interpret


class InProcessParser:
    """Runs parser tasks in the test process, with the same reply checks as a worker's."""

    def run(
        self,
        task: str,
        payload: bytes = b"",
        *,
        args: Mapping[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> Reply:
        from yamori.isolation.tasks import execute

        meta, data = execute(task, dict(args or {}), payload)
        return interpret(json.loads(json.dumps(meta)), data)


@pytest.fixture
def fixtures() -> Path:
    return Path(__file__).parent / "fixtures"


@pytest.fixture
def parser() -> InProcessParser:
    return InProcessParser()
