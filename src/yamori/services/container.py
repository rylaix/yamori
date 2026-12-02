# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Composition root for the non-UI services."""

from __future__ import annotations

from dataclasses import dataclass

from yamori.bootstrap import BootContext
from yamori.config import FxTwitterMode, Settings, SettingsStore
from yamori.isolation import Parser, WorkerPool
from yamori.net.http import HttpOptions, SafeHttpClient
from yamori.providers import (
    FallbackProvider,
    FxTwitterProvider,
    PinterestProvider,
    PostProvider,
    SyndicationProvider,
    WaybackProvider,
)
from yamori.services.animation import AnimationEncoder
from yamori.services.archiver import Archiver
from yamori.storage.media_store import MediaStore
from yamori.storage.repository import Repository


def build_provider(settings: Settings, http: SafeHttpClient, parser: Parser) -> PostProvider:
    official = SyndicationProvider(http, parser)
    fxtwitter = FxTwitterProvider(http, parser)
    match settings.fxtwitter:
        case FxTwitterMode.OFF:
            chain: list[PostProvider] = [official]
        case FxTwitterMode.FALLBACK:
            chain = [official, fxtwitter]
        case FxTwitterMode.PREFERRED:
            chain = [fxtwitter, official]
    if settings.wayback:
        chain.append(WaybackProvider(http, parser))  # always last: slow, and only partial data
    return chain[0] if len(chain) == 1 else FallbackProvider(chain)


@dataclass
class AppServices:
    context: BootContext
    settings_store: SettingsStore
    settings: Settings
    http: SafeHttpClient
    parser: WorkerPool
    repository: Repository
    media_store: MediaStore
    archiver: Archiver

    @classmethod
    def create(cls, context: BootContext) -> AppServices:
        paths = context.paths
        settings_store = SettingsStore(paths.settings_file)
        settings = settings_store.load()
        http = SafeHttpClient(HttpOptions(proxy_url=settings.proxy_url))
        parser = WorkerPool()
        repository = Repository(paths.database)
        media_store = MediaStore(paths.posts, http)
        media_store.sweep_leftovers()
        archiver = Archiver(
            provider=build_provider(settings, http, parser),
            store=media_store,
            repository=repository,
            max_media_bytes=settings.max_media_bytes,
            animation_encoder=AnimationEncoder.discover(),
            pinterest=PinterestProvider(http, parser),
        )
        return cls(
            context, settings_store, settings, http, parser, repository, media_store, archiver
        )

    def update_settings(self, settings: Settings) -> bool:
        """Persist and apply `settings`. Returns True if a restart is needed to apply all."""
        self.settings_store.save(settings)
        needs_restart = settings.proxy_url != self.settings.proxy_url
        self.archiver.provider = build_provider(settings, self.http, self.parser)
        self.archiver.max_media_bytes = settings.max_media_bytes
        self.settings = settings
        return needs_restart

    def close(self) -> None:
        self.http.close()
        self.parser.close()
        self.repository.close()
