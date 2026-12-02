# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Post metadata providers (strategy pattern), their fallback chain for X, and Pinterest."""

from yamori.providers.base import (
    FallbackProvider,
    FetchedPost,
    PostProvider,
    PostUnavailableError,
    ProviderError,
)
from yamori.providers.fxtwitter import FxTwitterProvider
from yamori.providers.pinterest import PinterestProvider
from yamori.providers.syndication import SyndicationProvider
from yamori.providers.wayback import WaybackProvider

__all__ = [
    "FallbackProvider",
    "FetchedPost",
    "FxTwitterProvider",
    "PinterestProvider",
    "PostProvider",
    "PostUnavailableError",
    "ProviderError",
    "SyndicationProvider",
    "WaybackProvider",
]
