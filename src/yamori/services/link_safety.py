# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Assess a URL before it is handed to the user's browser.

The UI never opens a link directly. Every link goes through `assess_url`, and the user sees
the result in a confirmation dialog. Dangerous schemes are refused outright. Deceptive
constructions (credentials in the URL, look-alike Unicode domains, raw IPs, shorteners, bidi
control characters) are spelled out, so the decision is an informed one.
"""

from __future__ import annotations

import ipaddress
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final
from urllib.parse import urlsplit, urlunsplit

from yamori.domain.links import X_HOSTS

MAX_URL_LENGTH: Final = 2_048
_SHORTENERS: Final = frozenset(
    {
        "t.co", "bit.ly", "tinyurl.com", "goo.gl", "ow.ly", "buff.ly", "is.gd", "cutt.ly",
        "rebrand.ly", "t.ly", "shorturl.at", "rb.gy", "tiny.cc", "lnkd.in", "dlvr.it",
    }
)  # fmt: skip


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    BLOCKER = "blocker"


@dataclass(frozen=True, slots=True)
class Finding:
    severity: Severity
    message: str


@dataclass(frozen=True, slots=True)
class LinkAssessment:
    original: str
    url: str
    """The exact URL that would be opened, with the host in ASCII (punycode) form."""
    host: str
    display_host: str
    findings: tuple[Finding, ...] = field(default=())

    @property
    def blocked(self) -> bool:
        return any(f.severity is Severity.BLOCKER for f in self.findings)

    @property
    def risky(self) -> bool:
        return any(f.severity is Severity.WARNING for f in self.findings)

    @property
    def is_x(self) -> bool:
        return self.host in X_HOSTS


def _blocked(original: str, reason: str) -> LinkAssessment:
    return LinkAssessment(
        original=original,
        url="",
        host="",
        display_host="",
        findings=(Finding(Severity.BLOCKER, reason),),
    )


def assess_url(original: str) -> LinkAssessment:
    candidate = original.strip()
    if not candidate:
        return _blocked(original, "The link is empty.")
    if len(candidate) > MAX_URL_LENGTH:
        return _blocked(original, f"The link is suspiciously long ({len(candidate)} characters).")
    if any(
        unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"} or ch.isspace() for ch in candidate
    ):
        return _blocked(
            original,
            "The link contains invisible or control characters (for example, right-to-left "
            "overrides) that can disguise where it goes.",
        )

    try:
        parts = urlsplit(candidate)
        port = parts.port
    except ValueError:
        return _blocked(original, "The link is malformed.")

    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        return _blocked(
            original,
            f"Links with the '{scheme or 'no'}' scheme are never opened. Only web links are.",
        )
    if parts.username is not None or parts.password is not None:
        return _blocked(
            original,
            "The link has an '@' credential section. This is a classic trick to disguise the "
            "real destination.",
        )

    raw_host = (parts.hostname or "").rstrip(".")
    if not raw_host:
        return _blocked(original, "The link has no host.")

    try:
        ascii_host = raw_host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return _blocked(original, "The domain name is not valid.")

    findings: list[Finding] = []
    display_host = _display_host(ascii_host)

    if display_host != ascii_host:
        findings.append(
            Finding(
                Severity.WARNING,
                f"Internationalized domain: shown as '{display_host}', registered as "
                f"'{ascii_host}'. Look-alike letters can impersonate well-known sites.",
            )
        )
    if _is_ip_literal(ascii_host):
        findings.append(Finding(Severity.WARNING, "The link points at a raw IP address."))
    if scheme == "http":
        findings.append(Finding(Severity.WARNING, "The connection would not be encrypted (http)."))
    if port not in {None, 80, 443}:
        findings.append(Finding(Severity.WARNING, f"Unusual port {port}."))
    if ascii_host in _SHORTENERS:
        findings.append(
            Finding(Severity.WARNING, "This is a link shortener: the final destination is hidden.")
        )
    if ascii_host in X_HOSTS:
        findings.append(Finding(Severity.INFO, "This link stays on x.com."))

    netloc = ascii_host if port is None else f"{ascii_host}:{port}"
    url = urlunsplit((scheme, netloc, parts.path, parts.query, parts.fragment))
    return LinkAssessment(
        original=original,
        url=url,
        host=ascii_host,
        display_host=display_host,
        findings=tuple(findings),
    )


def _display_host(ascii_host: str) -> str:
    try:
        return ascii_host.encode("ascii").decode("idna")
    except UnicodeError:
        return ascii_host


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True
