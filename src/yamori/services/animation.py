# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Convert X's "GIF" videos into animated WebP images.

X never serves real GIF files: an animated GIF is stored as a silent, looping MP4. Yamori turns
it back into an animated image, using WebP rather than GIF. Animated WebP has 24-bit color and
alpha (GIF has a 256-color palette) and is typically several times smaller. Browsers, image
viewers and Qt all play it natively.

The conversion uses the system's ffmpeg, which is treated as untrusted-input processing:
- the input demuxer is forced (`-f mov`), so ffmpeg never probes formats like HLS or concat
  playlists that could reference other files or URLs;
- only the `file` protocol is allowed, and input and output are given as `file:` URLs;
- it runs from an argv vector (no shell), with an empty stdin, a minimal environment and a
  timeout. Inside the bubblewrap sandbox it inherits the same confinement as the app.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Final

log = logging.getLogger(__name__)

_ENCODER: Final = "libwebp_anim"
_MINIMAL_ENV: Final = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}


class AnimationError(RuntimeError):
    """The conversion failed; the caller keeps the original MP4."""


@dataclass(frozen=True)
class WebpOptions:
    quality: int = 88
    """0-100; 88 is visually lossless for typical GIF content at a fraction of the size."""
    compression_level: int = 4
    """0-6, encoder effort. Measured on real X GIFs, 6 takes ~12x longer than 4 (37 s vs 3 s for
    a 2.8 s 1010x1010 clip) for files only ~2% smaller, so 4 is the sweet spot."""
    timeout_s: float = 180.0


class AnimationEncoder:
    def __init__(self, ffmpeg: str | None, options: WebpOptions = WebpOptions()) -> None:
        self._ffmpeg = ffmpeg
        self._options = options

    @classmethod
    def discover(cls) -> AnimationEncoder:
        return cls(shutil.which("ffmpeg", path=_MINIMAL_ENV["PATH"]))

    @cached_property
    def available(self) -> bool:
        if self._ffmpeg is None:
            return False
        try:
            listing = self._run(["-hide_banner", "-encoders"], timeout=15).stdout
        except AnimationError:
            return False
        supported = _ENCODER in listing
        if not supported:
            log.warning("ffmpeg lacks %s; GIFs will be kept as MP4", _ENCODER)
        return supported

    def to_webp(self, source: Path, destination: Path) -> None:
        if not self.available:
            raise AnimationError("ffmpeg with libwebp is not available")
        options = self._options
        # fmt: off
        arguments = [
            "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
            "-protocol_whitelist", "file",
            "-f", "mov", "-i", f"file:{source.resolve()}",
            "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1",
            "-c:v", _ENCODER,
            "-quality", str(options.quality),
            "-compression_level", str(options.compression_level),
            "-loop", "0",
            "-f", "webp", f"file:{destination.resolve()}",
        ]
        # fmt: on
        self._run(arguments, timeout=options.timeout_s)

    def _run(self, arguments: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        assert self._ffmpeg is not None
        try:
            result = subprocess.run(  # noqa: S603 - fixed binary, argv vector, no shell
                [self._ffmpeg, *arguments],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                env=_MINIMAL_ENV,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AnimationError(f"ffmpeg did not complete: {exc}") from exc
        if result.returncode != 0:
            raise AnimationError(f"ffmpeg failed: {result.stderr.strip()[-300:]}")
        return result
