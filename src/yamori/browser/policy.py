# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Which sites the Pinterest and X windows may connect to, and why.

Everything not listed here is blocked, including the sites' own tracking hosts. Each window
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
    X = "X"
    X_MEDIA = "X pictures, videos and page files"
    X_CHECK = "X sign-in check"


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
    "www.apple.com": Purpose.APPLE,
    "is1-ssl.mzstatic.com": Purpose.APPLE,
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
_BOARD_PATH: Final = re.compile(
    r"^/(?P<user>[A-Za-z0-9_]{1,30})/(?P<board>[A-Za-z0-9_%.-]{1,200})"
    r"(?:/(?P<section>[A-Za-z0-9_%.-]{1,200}))?/?$"
)
# First path parts that are Pinterest pages, not usernames.
_NOT_USERS: Final = frozenset(
    {
        "pin", "search", "ideas", "today", "settings", "business", "resource", "explore",
        "videos", "categories", "topics", "news_hub", "homefeed", "login", "signup", "logout",
        "password", "about", "_", "_tools", "notifications", "messages", "shopping", "edit",
    }
)  # fmt: skip
_NOT_BOARDS: Final = frozenset({"_saved", "_created", "_profile", "pins", "boards", "_tools"})


def board_url(url: str) -> str | None:
    """The canonical address of the board (or board section) `url` points to, if any."""
    if not is_pinterest_page(url):
        return None
    match = _BOARD_PATH.match(urlsplit(url).path)
    if match is None or match["user"].lower() in _NOT_USERS:
        return None
    parts = [match["user"], match["board"], match["section"]]
    if parts[1].lower() in _NOT_BOARDS or (parts[2] or "").startswith("_"):
        return None
    return f"{HOME}{'/'.join(p for p in parts if p)}/"


def pin_on_page(url: str) -> str | None:
    """The pin ID if `url` is a single pin's page on Pinterest."""
    if not is_pinterest_page(url):
        return None
    match = _PIN_PATH.match(urlsplit(url).path)
    return match[1] if match and match[1].lstrip("0") else None


# -- X -----------------------------------------------------------------------------------------

X_HOME: Final = "https://x.com/home"
_X_SITE: Final = re.compile(r"^(?:[a-z0-9-]{1,30}\.)?(?:x|twitter)\.com$")
_X_MEDIA: Final = re.compile(r"^[a-z0-9-]{1,30}\.twimg\.com$")
_X_TRACKERS: Final = frozenset(
    {
        "analytics.x.com", "analytics.twitter.com", "ads-api.x.com", "ads-api.twitter.com",
        "ads.x.com", "ads.twitter.com", "syndication.x.com", "syndication.twitter.com",
    }
)  # fmt: skip
# X logs what you look at and how long through "jot" requests on its own host.
_X_TRACKING_PATHS: Final = ("/i/api/1.1/jot/", "/1.1/jot/", "/i/jot")
# X shows a puzzle from Arkose Labs when a sign-in looks unusual.
_X_CHECK: Final = re.compile(r"^(?:[a-z0-9-]{1,40}\.)?arkoselabs\.com$")
_X_SIGN_IN: Final = frozenset({Purpose.GOOGLE, Purpose.APPLE})


def classify_x(url: str) -> Purpose | None:
    """Why the X window may load `url`, or None if it must be blocked."""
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
    if host in _X_TRACKERS:
        return None
    if _X_SITE.fullmatch(host):
        return None if parts.path.startswith(_X_TRACKING_PATHS) else Purpose.X
    if _X_MEDIA.fullmatch(host):
        return Purpose.X_MEDIA
    if _X_CHECK.fullmatch(host):
        return Purpose.X_CHECK
    if host in _SIGN_IN and _SIGN_IN[host] in _X_SIGN_IN:
        return _SIGN_IN[host]
    prefix = _CAPTCHA.get(host)
    if prefix is not None and parts.path.startswith(prefix):
        return Purpose.GOOGLE
    return None


def is_x_page(url: str) -> bool:
    return classify_x(url) is Purpose.X
