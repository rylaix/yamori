# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Human-friendly formatting helpers."""

from __future__ import annotations

from datetime import datetime
from typing import Final

# Month names are spelled out here rather than taken from strftime, which follows the system
# locale once Qt has started: the rest of the interface is English, so the dates are too.
_MONTHS: Final = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


def compact_number(value: int | None) -> str:
    if value is None:
        return "-"
    for threshold, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if abs(value) >= threshold:
            scaled = value / threshold
            return f"{scaled:.1f}".rstrip("0").rstrip(".") + suffix
    return str(value)


def short_date(moment: datetime) -> str:
    local = moment.astimezone()
    text = f"{local.day} {_MONTHS[local.month - 1][:3]}"
    return text if local.year == datetime.now().astimezone().year else f"{text} {local.year}"


def long_date(moment: datetime) -> str:
    local = moment.astimezone()
    return f"{local:%H:%M} · {local.day:02d} {_MONTHS[local.month - 1]} {local.year}"


def duration(milliseconds: int | None) -> str:
    if not milliseconds:
        return ""
    seconds = round(milliseconds / 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def file_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"
