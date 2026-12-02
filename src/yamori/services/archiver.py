# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Fetch, download and persist one post. Thread-safe; designed to run on a worker pool."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from yamori.domain.links import PostLink
from yamori.domain.models import ArchivedPost, MediaItem, MediaKind, Post, Source
from yamori.net.http import NetworkError
from yamori.providers.base import PostProvider, PostUnavailableError, ProviderError
from yamori.providers.pinterest import PinterestProvider
from yamori.services.animation import AnimationEncoder, AnimationError
from yamori.storage.media_store import (
    ContentClass,
    MediaStore,
    StagingArea,
    UnexpectedContentError,
)
from yamori.storage.repository import LinkState, Repository

log = logging.getLogger(__name__)

SIDECAR_SCHEMA: Final = 1
_QUOTE_PREFIX: Final = "q"


@dataclass(frozen=True, slots=True)
class ArchiveOutcome:
    post_id: str
    state: LinkState
    archived: ArchivedPost | None = None
    message: str | None = None


class Archiver:
    def __init__(
        self,
        *,
        provider: PostProvider,
        store: MediaStore,
        repository: Repository,
        max_media_bytes: int,
        animation_encoder: AnimationEncoder | None = None,
        pinterest: PinterestProvider | None = None,
    ) -> None:
        # Both attributes may be swapped at runtime when settings change; a single reference
        # assignment is atomic, and in-flight jobs finish with the old value.
        self.provider = provider
        self.pinterest = pinterest
        self.max_media_bytes = max_media_bytes
        self._store = store
        self._repository = repository
        self._animation = animation_encoder

    def archive(self, link: PostLink) -> ArchiveOutcome:
        post_id = link.post_id
        try:
            fetched = self._provider_for(link).fetch(post_id, link.handle)
            key = fetched.post.key
            if key != post_id and not self._repository.adopt_alias(post_id, key):
                # A short link to a pin the user deleted earlier: keep it deleted.
                return self._settle(post_id, LinkState.DISMISSED, None)
            with self._store.staging(key, self.max_media_bytes) as area:
                post = self._materialize(fetched.post, area, prefix="")
                archived = ArchivedPost(
                    post=post, archived_at=datetime.now(UTC), provider=fetched.provider
                )
                area.write_sidecar(
                    {
                        "schema": SIDECAR_SCHEMA,
                        "source_url": link.canonical_url,
                        "archive": archived.model_dump(mode="json"),
                        "raw": dict(fetched.raw),
                    }
                )
            self._repository.save_post(archived)
        except PostUnavailableError as exc:
            return self._settle(post_id, LinkState.UNAVAILABLE, str(exc))
        except (ProviderError, NetworkError, UnexpectedContentError, OSError) as exc:
            log.warning("Archiving %s failed: %s", post_id, exc)
            return self._settle(post_id, LinkState.FAILED, str(exc))

        self._repository.mark(post_id, LinkState.ARCHIVED)
        if key != post_id:
            self._repository.mark(key, LinkState.ARCHIVED)
        log.info("Archived post %s (%d media)", key, len(post.media))
        return ArchiveOutcome(post_id, LinkState.ARCHIVED, archived=archived)

    def archive_page(self, page: bytes, source_url: str) -> ArchiveOutcome:
        """Archive a pin from page bytes fetched elsewhere, rather than by the provider."""
        if self.pinterest is None:
            raise ProviderError("Pinterest support is not available")
        try:
            fetched = self.pinterest.read(page)
        except PostUnavailableError as exc:
            return ArchiveOutcome("", LinkState.UNAVAILABLE, message=str(exc))
        except ProviderError as exc:
            return ArchiveOutcome("", LinkState.FAILED, message=str(exc))
        key = fetched.post.key
        self._repository.enqueue([PostLink(key)], "browser")
        try:
            with self._store.staging(key, self.max_media_bytes) as area:
                post = self._materialize(fetched.post, area, prefix="")
                archived = ArchivedPost(
                    post=post, archived_at=datetime.now(UTC), provider="pinterest-browser"
                )
                area.write_sidecar(
                    {
                        "schema": SIDECAR_SCHEMA,
                        "source_url": source_url,
                        "archive": archived.model_dump(mode="json"),
                        "raw": dict(fetched.raw),
                    }
                )
            self._repository.save_post(archived)
        except (NetworkError, UnexpectedContentError, OSError) as exc:
            log.warning("Archiving %s from the browser failed: %s", key, exc)
            return self._settle(key, LinkState.FAILED, str(exc))
        self._repository.mark(key, LinkState.ARCHIVED)
        return ArchiveOutcome(key, LinkState.ARCHIVED, archived=archived)

    def _provider_for(self, link: PostLink) -> PostProvider:
        if link.source is Source.PINTEREST:
            if self.pinterest is None:
                raise ProviderError("Pinterest support is not available")
            return self.pinterest
        return self.provider

    def upgrade_animations(self, archived: ArchivedPost) -> ArchivedPost | None:
        """Convert GIFs that an earlier run (or a run without ffmpeg) stored as MP4.

        Works purely on local files, so no network access is needed. Returns the updated
        post, or None if there was nothing to do.
        """
        if self._animation is None or not self._animation.available:
            return None
        if not needs_animation_upgrade(archived.post):
            return None
        with self._store.revise(archived.id, self.max_media_bytes) as area:
            upgraded = archived.model_copy(update={"post": self._convert_gifs(area, archived.post)})
            sidecar = area.read_sidecar()
            sidecar["archive"] = upgraded.model_dump(mode="json")
            area.write_sidecar(sidecar)
        self._repository.save_post(upgraded)
        return upgraded

    def _convert_gifs(self, area: StagingArea, post: Post) -> Post:
        media = tuple(
            item.model_copy(update={"file": self._animate(area, item.file, Path(item.file).stem)})
            if _is_mp4_gif(item) and item.file
            else item
            for item in post.media
        )
        quoted = self._convert_gifs(area, post.quoted) if post.quoted else None
        return post.model_copy(update={"media": media, "quoted": quoted})

    def _settle(self, post_id: str, state: LinkState, message: str | None) -> ArchiveOutcome:
        self._repository.mark(post_id, state, message)
        return ArchiveOutcome(post_id, state, message=message)

    def _materialize(self, post: Post, area: StagingArea, prefix: str) -> Post:
        author = post.author.model_copy(
            update={
                "avatar_file": _optional(area, post.author.avatar_url, f"{prefix}avatar", "image"),
                "banner_file": None
                if prefix
                else _optional(area, post.author.banner_url, "banner", "image"),
            }
        )
        media = tuple(
            self._download_media(area, item, f"{prefix}media_{index:02d}")
            for index, item in enumerate(post.media, start=1)
        )
        quoted = (
            self._materialize(post.quoted, area, prefix=f"{prefix}{_QUOTE_PREFIX}_")
            if post.quoted
            else None
        )
        return post.model_copy(update={"author": author, "media": media, "quoted": quoted})

    def _download_media(self, area: StagingArea, item: MediaItem, stem: str) -> MediaItem:
        expected: ContentClass = "video" if item.kind.is_motion else "image"
        # Media itself is mandatory: if it fails, the whole post fails and can be retried.
        file_name = area.download(item.url, stem, expected)
        if item.kind is MediaKind.GIF:
            file_name = self._animate(area, file_name, stem)
        preview = _optional(area, item.preview_url, f"{stem}_preview", "image")
        return item.model_copy(update={"file": file_name, "preview_file": preview})

    def _animate(self, area: StagingArea, video_name: str, stem: str) -> str:
        """Turn X's MP4 'GIF' into an animated WebP; keep the MP4 if that is impossible."""
        if self._animation is None or not self._animation.available:
            return video_name
        source = area.path / video_name
        produced = area.path / f"{stem}.webp.part"
        try:
            self._animation.to_webp(source, produced)
            image_name = area.adopt(produced, stem, "image")
        except (AnimationError, UnexpectedContentError, OSError) as exc:
            produced.unlink(missing_ok=True)
            log.warning("Keeping %s as MP4: %s", stem, exc)
            return video_name
        source.unlink()
        return image_name


def _is_mp4_gif(item: MediaItem) -> bool:
    return item.kind is MediaKind.GIF and bool(item.file) and Path(item.file or "").suffix == ".mp4"


def needs_animation_upgrade(post: Post) -> bool:
    return any(_is_mp4_gif(item) for item in post.media) or (
        post.quoted is not None and needs_animation_upgrade(post.quoted)
    )


def _optional(area: StagingArea, url: str | None, stem: str, expected: ContentClass) -> str | None:
    """Best-effort download for cosmetic assets (avatars, banners, video posters)."""
    if not url:
        return None
    try:
        return area.download(url, stem, expected)
    except (NetworkError, UnexpectedContentError) as exc:
        log.info("Optional asset %s skipped: %s", stem, exc)
        return None
