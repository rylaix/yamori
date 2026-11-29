# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import pytest

from yamori.net.http import PolicyViolationError, enforce_policy

HOSTS = frozenset({"pbs.twimg.com"})


def test_accepts_allowlisted_https() -> None:
    assert enforce_policy("https://pbs.twimg.com/media/a.jpg", HOSTS) == "pbs.twimg.com"


@pytest.mark.parametrize(
    "url",
    [
        "http://pbs.twimg.com/a.jpg",
        "https://evil.com/a.jpg",
        "https://pbs.twimg.com.evil.com/a.jpg",
        "https://user:pw@pbs.twimg.com/a.jpg",
        "https://pbs.twimg.com:8443/a.jpg",
        "file:///etc/passwd",
    ],
)
def test_rejects_policy_violations(url: str) -> None:
    with pytest.raises(PolicyViolationError):
        enforce_policy(url, HOSTS)
