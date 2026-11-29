# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""User-tunable settings, persisted as JSON inside the project's data folder."""

from __future__ import annotations

import logging
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from yamori.fsutil import atomic_write_json

log = logging.getLogger(__name__)


class FxTwitterMode(StrEnum):
    """How the third-party FxTwitter API is used alongside X's own embed endpoint."""

    OFF = "off"
    """Only X itself is ever contacted."""
    FALLBACK = "fallback"
    """Used only when X refuses a post anonymously (age-restricted media, for example)."""
    PREFERRED = "preferred"
    """Asked first: richer data (banner, bio, reposts, views), but sees every post you save."""


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    fxtwitter: FxTwitterMode = FxTwitterMode.FALLBACK

    wayback: bool = True
    """Last resort for posts X no longer serves: look for a copy in the Wayback Machine."""

    animations: bool = True
    """Transitions, hover effects and small animations throughout the interface."""

    auto_archive: bool = True
    """Start downloading as soon as new links are imported."""

    check_updates: bool = True
    """Once a day, ask GitHub whether a newer Yamori is out."""

    skipped_version: str | None = None
    """A release the user chose not to be reminded about."""

    parallel_downloads: Annotated[int, Field(ge=1, le=6)] = 3
    max_media_megabytes: Annotated[int, Field(ge=16, le=8192)] = 2048
    proxy_url: str | None = None

    @field_validator("proxy_url")
    @classmethod
    def _validate_proxy(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        parts = urlsplit(value.strip())
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("proxy must be an http:// or https:// URL")
        return value.strip()

    @property
    def max_media_bytes(self) -> int:
        return self.max_media_megabytes * 1024 * 1024


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> Settings:
        if not self._path.is_file():
            return Settings()
        try:
            return Settings.model_validate_json(self._path.read_bytes())
        except (OSError, ValidationError) as exc:
            log.warning("Ignoring unreadable settings file (%s); using defaults", exc)
            return Settings()

    def save(self, settings: Settings) -> None:
        atomic_write_json(self._path, settings.model_dump(mode="json"))
