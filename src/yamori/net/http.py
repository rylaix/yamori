# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""A deliberately narrow HTTP client.

Every request has to satisfy a per-call host allowlist, including every redirect hop. Only
HTTPS is allowed, with no credentials in URLs and no non-standard ports. Responses are capped
in size while streaming, and the client ignores ambient configuration (~/.netrc, proxy
variables), so the only state it uses is what the caller passes in.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from urllib.parse import urljoin, urlsplit

import httpx

TWITTER_MEDIA_HOSTS: Final = frozenset({"pbs.twimg.com", "video.twimg.com"})
WAYBACK_HOST: Final = "web.archive.org"
# Media may come from X's CDN or, for posts recovered from the Wayback Machine, from its copy.
MEDIA_HOSTS: Final = TWITTER_MEDIA_HOSTS | {WAYBACK_HOST}

_USER_AGENT: Final = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
_MAX_REDIRECTS: Final = 4
_CHUNK: Final = 1 << 16
_JSON_LIMIT: Final = 8 << 20


class NetworkError(Exception):
    """Base class for every failure raised by this module."""


class PolicyViolationError(NetworkError):
    """A URL or response broke the security policy (host, scheme, size...)."""


class HttpStatusError(NetworkError):
    def __init__(self, status: int, host: str) -> None:
        super().__init__(f"HTTP {status} from {host}")
        self.status = status


@dataclass(frozen=True, slots=True)
class HttpOptions:
    proxy_url: str | None = None
    connect_timeout: float = 10.0
    read_timeout: float = 30.0


class SafeHttpClient:
    def __init__(self, options: HttpOptions = HttpOptions()) -> None:
        self._client = httpx.Client(
            timeout=httpx.Timeout(options.read_timeout, connect=options.connect_timeout),
            follow_redirects=False,  # redirects are followed manually, under policy
            trust_env=False,  # never read ~/.netrc or proxy variables from the environment
            proxy=options.proxy_url,
            headers={"User-Agent": _USER_AGENT, "Accept-Language": "en-US,en;q=0.8"},
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> SafeHttpClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def get_json(
        self,
        url: str,
        *,
        allowed_hosts: Collection[str],
        params: dict[str, str] | None = None,
        max_bytes: int = _JSON_LIMIT,
    ) -> Any:
        if params:
            url = str(httpx.URL(url, params=params))
        buffer = bytearray()
        with self._open(url, allowed_hosts) as response:
            for chunk in _bounded_chunks(response, max_bytes):
                buffer += chunk
        if not buffer.strip():
            return None
        try:
            return json.loads(buffer)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise NetworkError("Response was not valid JSON") from exc

    def get_text(
        self,
        url: str,
        *,
        allowed_hosts: Collection[str],
        params: dict[str, str] | None = None,
        max_bytes: int = _JSON_LIMIT,
    ) -> str:
        if params:
            url = str(httpx.URL(url, params=params))
        buffer = bytearray()
        with self._open(url, allowed_hosts) as response:
            for chunk in _bounded_chunks(response, max_bytes):
                buffer += chunk
        return buffer.decode("utf-8", errors="replace")

    def download(
        self, url: str, destination: Path, *, allowed_hosts: Collection[str], max_bytes: int
    ) -> int:
        written = 0
        with self._open(url, allowed_hosts) as response, destination.open("xb") as sink:
            for chunk in _bounded_chunks(response, max_bytes):
                sink.write(chunk)
                written += len(chunk)
        return written

    @contextmanager
    def _open(self, url: str, allowed_hosts: Collection[str]) -> Iterator[httpx.Response]:
        current = url
        try:
            for _ in range(_MAX_REDIRECTS + 1):
                host = enforce_policy(current, allowed_hosts)
                with self._client.stream("GET", current) as response:
                    if response.is_redirect:
                        current = urljoin(current, response.headers.get("location", ""))
                        continue
                    if response.status_code >= 400:
                        raise HttpStatusError(response.status_code, host)
                    yield response
                    return
        except httpx.HTTPError as exc:
            raise NetworkError(f"{type(exc).__name__}: {exc}") from exc
        raise PolicyViolationError("Too many redirects")


def enforce_policy(url: str, allowed_hosts: Collection[str]) -> str:
    """Validate `url` against the outbound policy and return its host."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise PolicyViolationError("Malformed URL") from exc
    host = (parts.hostname or "").lower()
    if parts.scheme != "https":
        raise PolicyViolationError(f"Refusing non-HTTPS URL to {host or 'unknown host'}")
    if parts.username is not None or parts.password is not None:
        raise PolicyViolationError("Refusing URL with embedded credentials")
    if port not in {None, 443}:
        raise PolicyViolationError("Refusing non-standard port")
    if host not in allowed_hosts:
        raise PolicyViolationError(f"Host {host!r} is not on the allowlist")
    return host


def _bounded_chunks(response: httpx.Response, max_bytes: int) -> Iterator[bytes]:
    declared = response.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > max_bytes:
        raise PolicyViolationError(f"Response of {int(declared)} bytes exceeds the limit")
    received = 0
    for chunk in response.iter_bytes(_CHUNK):
        received += len(chunk)
        if received > max_bytes:
            raise PolicyViolationError(f"Response exceeds the {max_bytes}-byte limit")
        yield chunk
