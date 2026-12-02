# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Which sites the Pinterest window may connect to, and why.

Everything not listed here is blocked, including Pinterest's own tracking hosts. The window
shows every connection and every blocked request, grouped by these purposes.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final
from urllib.parse import urlsplit

from yamori.domain.links import is_pinterest_host


class Purpose(StrEnum):
    PINTEREST = "Pinterest"
    PICTURES = "Pinterest pictures and videos"
    GOOGLE = "Google sign-in"
    APPLE = "Apple sign-in"
    FACEBOOK = "Facebook sign-in"


_PINTEREST_TRACKERS: Final = frozenset(
    {"ct.pinterest.com", "trk.pinterest.com", "log.pinterest.com", "widgets.pinterest.com"}
)
_PICTURE_HOST: Final = re.compile(r"^[a-z0-9]{1,4}\.pinimg\.com$")
_SIGN_IN: Final[dict[str, Purpose]] = {
    "accounts.google.com": Purpose.GOOGLE,
    "accounts.youtube.com": Purpose.GOOGLE,
    "apis.google.com": Purpose.GOOGLE,
    "ssl.gstatic.com": Purpose.GOOGLE,
    "www.gstatic.com": Purpose.GOOGLE,
    "fonts.gstatic.com": Purpose.GOOGLE,
    "lh3.googleusercontent.com": Purpose.GOOGLE,
    "appleid.apple.com": Purpose.APPLE,
    "appleid.cdn-apple.com": Purpose.APPLE,
    "idmsa.apple.com": Purpose.APPLE,
    "www.facebook.com": Purpose.FACEBOOK,
    "m.facebook.com": Purpose.FACEBOOK,
    "connect.facebook.net": Purpose.FACEBOOK,
    "static.xx.fbcdn.net": Purpose.FACEBOOK,
}
# Sign-in pages sometimes show a captcha. Only Google's captcha path is allowed on these hosts.
_CAPTCHA: Final[dict[str, str]] = {
    "www.google.com": "/recaptcha/",
    "www.recaptcha.net": "/recaptcha/",
}
_SCHEMES: Final = frozenset({"https", "wss"})
HOME: Final = "https://www.pinterest.com/"


def classify(url: str) -> Purpose | None:
    """Why the window may load `url`, or None if it must be blocked."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in _SCHEMES or parts.username or parts.password:
        return None
    if port not in {None, 443}:
        return None
    host = (parts.hostname or "").lower()
    if host in _PINTEREST_TRACKERS:
        return None
    if is_pinterest_host(host) or host == "api.pinterest.com":
        return Purpose.PINTEREST
    if _PICTURE_HOST.fullmatch(host):
        return Purpose.PICTURES
    if host in _SIGN_IN:
        return _SIGN_IN[host]
    prefix = _CAPTCHA.get(host)
    if prefix is not None and parts.path.startswith(prefix):
        return Purpose.GOOGLE
    return None


def is_pinterest_page(url: str) -> bool:
    """Whether `url` is a page on Pinterest itself, the only place the window reads pins."""
    return classify(url) is Purpose.PINTEREST


_PIN_PATH: Final = re.compile(r"^/pin/([0-9]{1,19})/?$")


def pin_on_page(url: str) -> str | None:
    """The pin ID if `url` is a single pin's page on Pinterest."""
    if not is_pinterest_page(url):
        return None
    match = _PIN_PATH.match(urlsplit(url).path)
    return match[1] if match and match[1].lstrip("0") else None
