# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Human-friendly formatting helpers."""

from __future__ import annotations

from datetime import datetime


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
    now = datetime.now().astimezone()
    return local.strftime("%d %b" if local.year == now.year else "%d %b %Y").lstrip("0")


def long_date(moment: datetime) -> str:
    return moment.astimezone().strftime("%H:%M · %d %B %Y")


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
