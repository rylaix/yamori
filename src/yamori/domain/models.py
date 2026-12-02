# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Normalized, provider-independent representation of an archived post.

A post comes from one source: an X post or a Pinterest pin. Both share one model; the fields
only one source has (a pin's title, board and website) are simply empty for the other.

All models are immutable and strictly validated, so a tampered sidecar or a hostile API
response cannot smuggle in path traversal, odd identifiers or unexpected fields.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

PostId = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,20}$")]
UserId = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,20}$")]
Handle = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_]{1,50}$")]
# Local files are always named by us; this pattern makes path traversal unrepresentable.
LocalFile = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,48}\.[a-z0-9]{2,5}$")]
ShortText = Annotated[str, StringConstraints(max_length=1_000)]
LongText = Annotated[str, StringConstraints(max_length=100_000)]
RemoteUrl = Annotated[str, StringConstraints(pattern=r"^https://", max_length=4_096)]

X_ORIGIN: Final = "https://x.com"
PINTEREST_ORIGIN: Final = "https://www.pinterest.com"
PIN_KEY_PREFIX: Final = "p"
"""Library keys of pins start with this letter, so they can never collide with X post IDs."""


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Source(StrEnum):
    X = "x"
    PINTEREST = "pinterest"

    @property
    def label(self) -> str:
        return "Pinterest" if self is Source.PINTEREST else "X"


class MediaKind(StrEnum):
    PHOTO = "photo"
    VIDEO = "video"
    GIF = "gif"

    @property
    def is_motion(self) -> bool:
        return self is not MediaKind.PHOTO


class Author(_Model):
    source: Source = Source.X
    id: UserId
    handle: Handle
    name: ShortText
    description: LongText = ""
    verified: bool = False
    avatar_url: RemoteUrl | None = None
    banner_url: RemoteUrl | None = None
    avatar_file: LocalFile | None = None
    banner_file: LocalFile | None = None

    @property
    def profile_url(self) -> str:
        if self.source is Source.PINTEREST:
            return f"{PINTEREST_ORIGIN}/{self.handle}/"
        return f"{X_ORIGIN}/{self.handle}"


class MediaItem(_Model):
    kind: MediaKind
    url: RemoteUrl
    preview_url: RemoteUrl | None = None
    width: int | None = Field(default=None, ge=0)
    height: int | None = Field(default=None, ge=0)
    duration_ms: int | None = Field(default=None, ge=0)
    alt_text: LongText | None = None
    file: LocalFile | None = None
    preview_file: LocalFile | None = None


class TextLink(_Model):
    """An external link mentioned in the post text (already expanded from t.co)."""

    url: Annotated[str, StringConstraints(max_length=4_096)]
    display: ShortText


class Board(_Model):
    """The Pinterest board a pin was saved to."""

    name: ShortText
    url: RemoteUrl


class Engagement(_Model):
    replies: int | None = None
    reposts: int | None = None
    likes: int | None = None
    quotes: int | None = None
    bookmarks: int | None = None
    views: int | None = None
    saves: int | None = None


class Post(_Model):
    source: Source = Source.X
    id: PostId
    author: Author
    title: ShortText | None = None
    text: LongText
    created_at: AwareDatetime
    lang: ShortText | None = None
    sensitive: bool = False
    links: tuple[TextLink, ...] = ()
    media: tuple[MediaItem, ...] = ()
    engagement: Engagement = Engagement()
    reply_to: Handle | None = None
    quoted: Post | None = None
    board: Board | None = None
    website: TextLink | None = None
    """For a pin: the page the picture was saved from, kept in case the pin disappears."""

    @property
    def key(self) -> str:
        """The library key: the post ID for X, the pin ID with a prefix for Pinterest."""
        return f"{PIN_KEY_PREFIX}{self.id}" if self.source is Source.PINTEREST else self.id

    @property
    def url(self) -> str:
        if self.source is Source.PINTEREST:
            return f"{PINTEREST_ORIGIN}/pin/{self.id}/"
        return f"{X_ORIGIN}/{self.author.handle}/status/{self.id}"

    @property
    def has_video(self) -> bool:
        return any(item.kind.is_motion for item in self.media)

    @property
    def has_photos(self) -> bool:
        return any(item.kind is MediaKind.PHOTO for item in self.media)


class ArchivedPost(_Model):
    post: Post
    archived_at: AwareDatetime
    provider: ShortText

    @property
    def id(self) -> str:
        return self.post.key
