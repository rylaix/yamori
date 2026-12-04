# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import locale
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from yamori.ui.formatting import long_date, short_date

# Qt switches the process to the system locale at start-up, so test under a foreign one.
_FOREIGN = ("ru_RU.UTF-8", "ru_RU.utf8", "de_DE.UTF-8", "de_DE.utf8", "es_ES.UTF-8", "es_ES.utf8")


@pytest.fixture
def foreign_locale() -> Iterator[None]:
    previous = locale.setlocale(locale.LC_TIME)
    for name in _FOREIGN:
        try:
            locale.setlocale(locale.LC_TIME, name)
            break
        except locale.Error:
            continue
    else:
        pytest.skip("no non-English locale installed")
    yield
    locale.setlocale(locale.LC_TIME, previous)


def test_dates_stay_english_under_a_foreign_locale(foreign_locale: None) -> None:
    moment = datetime(2024, 3, 5, 12, 30, tzinfo=UTC).astimezone()
    assert short_date(moment) == f"{moment.day} Mar {moment.year}"
    assert long_date(moment) == f"{moment:%H:%M} · {moment.day:02d} March {moment.year}"


def test_short_date_leaves_out_the_current_year() -> None:
    now = datetime.now().astimezone()
    assert str(now.year) not in short_date(now)
