# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The site windows (Pinterest, X). Run only in the browser process, never in the main app."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Final

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QCloseEvent, QCursor, QKeySequence, QShortcut
from PySide6.QtWebEngineCore import (
    QWebEngineDownloadRequest,
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineScript,
    QWebEngineSettings,
    QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from yamori.browser import bridge, skin
from yamori.browser.chrome import (
    CHROME,
    AddressPill,
    ChromeButton,
    PageCorners,
    Sidebar,
    StatusPill,
    WindowButton,
    WindowFrame,
    duration,
    toggle_maximized,
)
from yamori.browser.policy import (
    HOME,
    Purpose,
    board_url,
    classify,
    is_pinterest_page,
    pin_on_page,
)
from yamori.ui import icons
from yamori.ui.theme import TOKENS
from yamori.ui.widgets import PlainLabel

WORLD: Final = QWebEngineScript.ScriptWorldId.ApplicationWorld
"""Yamori's scripts run in their own JavaScript world: the page's scripts cannot see them."""
_COLLECT_EVERY_MS: Final = 700
_COLLECT_PATIENCE: Final = 5
_PAGE_WAIT_MS: Final = 20_000
_FETCH_GAP_MS: Final = 900
"""Pause between two pin pages fetched for Yamori, to stay a polite visitor."""
_FETCHER_HOME: Final = "https://www.pinterest.com/robots.txt"
"""A small page on Pinterest's own site, so the fetcher's requests carry the session."""
_QT_TOKEN: Final = re.compile(r" ?QtWebEngine/[0-9.]+")

# Reads the pin links in the page's grid, then scrolls on. Pinterest's grid only keeps the
# rows near the screen, so the links are gathered at every step rather than at the end.
_COLLECT_STEP: Final = r"""(() => {
  const ids = [];
  for (const a of document.querySelectorAll('[data-grid-item] a[href*="/pin/"]')) {
    const m = /^\/pin\/([0-9]{1,19})\/?(?:[?#]|$)/.exec(a.getAttribute('href') || '');
    if (m) ids.push(m[1]);
  }
  const hidden = document.querySelectorAll('[data-test-id="gated-pin-rep"]').length;
  const end = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 4;
  window.scrollBy(0, Math.round(window.innerHeight * 0.85));
  return JSON.stringify({ids, hidden, end});
})()"""
# Fetches the pin's page again with this window's session: a same-site request, as when the
# page reloads. The text is kept in Yamori's script world until it is picked up.
_FETCH_PAGE: Final = r"""(() => {
  window.__yamoriPage = undefined;
  fetch('/pin/%s/', {credentials: 'same-origin'})
    .then(r => r.ok ? r.text() : '')
    .then(t => { window.__yamoriPage = t; }, () => { window.__yamoriPage = ''; });
  return true;
})()"""
# Answers 0 while the request runs; afterwards the page text, or "" if it failed.
_TAKE_PAGE: Final = (
    "(() => { const t = window.__yamoriPage; if (t === undefined) return 0;"
    " window.__yamoriPage = undefined; return t; })()"
)
_SCAN_VIEWPORT: Final = QSize(1280, 1600)
_SCAN_SETTLE_MS: Final = 3000
_SCAN_LIMIT_S: Final = 15 * 60
# Like _COLLECT_STEP, for a board: only its own grid, plus the board's title.
_SCAN_STEP: Final = r"""(() => {
  const feed = document.querySelector('[data-test-id="board-feed"]')
    || document.querySelector('[data-test-id="masonry-container"]') || document;
  const ids = [];
  for (const a of feed.querySelectorAll('[data-grid-item] a[href*="/pin/"]')) {
    const m = /^\/pin\/([0-9]{1,19})\/?(?:[?#]|$)/.exec(a.getAttribute('href') || '');
    if (m) ids.push(m[1]);
  }
  const hidden = feed.querySelectorAll('[data-test-id="gated-pin-rep"]').length;
  const title = document.querySelector('[data-test-id="board-title"]');
  const end = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 4;
  window.scrollBy(0, Math.round(window.innerHeight * 0.85));
  return JSON.stringify({ids, hidden, end, board: !!title, title: title ? title.innerText : ''});
})()"""
_BOARD_TITLE: Final = r"""(() => {
  const title = document.querySelector('[data-test-id="board-title"]');
  return title ? title.innerText : '';
})()"""
# Adds a "Save to Yamori" button to every pin in Pinterest's grids. It runs in Yamori's own
# script world, so Pinterest's scripts can neither see nor press it, and the button lives in a
# closed shadow root, so the page's styles cannot reach it. Clicks only queue the pin ID in
# this world; the window picks them up from there.
_SAVE_BUTTONS_TEMPLATE: Final = r"""(() => {
  if (!/(^|\.)pinterest\.[a-z.]{2,10}$/.test(location.hostname) || window.__yamoriButtons) return;
  window.__yamoriButtons = true;
  window.__yamoriQueue = [];
  const queued = new Set();
  const cards = new Set();
  const PIN = /^\/pin\/([0-9]{1,19})\/?$/;
  const STYLE = __STYLE__;
  const pinOf = (link) => {
    try {
      const url = new URL(link.getAttribute('href') || '', location.href);
      if (!/(^|\.)pinterest\.[a-z.]{2,10}$/.test(url.hostname)) return null;
      const m = PIN.exec(url.pathname);
      return m ? m[1] : null;
    } catch (error) {
      return null;
    }
  };
  // The card of a pin: the grid cell if Pinterest marks one, otherwise the link's parent.
  const cardOf = (link) => link.closest('[data-grid-item]') || link.parentElement;
  const linkIn = (card) => {
    for (const a of card.querySelectorAll('a[href*="/pin/"]')) if (pinOf(a)) return a;
    return null;
  };
  const pinCard = (card) => {
    if (getComputedStyle(card).position === 'static') card.style.position = 'relative';
  };
  const attach = (card) => {
    if (!card) return;
    if (card.__yamori) {
      // Pinterest redraws pins (a cached feed gets redrawn right after it shows) and drops
      // what it didn't put there, the button included: put it back.
      if (card.__yamori.parentNode !== card) { pinCard(card); card.appendChild(card.__yamori); }
      return;
    }
    cards.add(card);
    const host = document.createElement('div');
    card.__yamori = host;
    const root = host.attachShadow({mode: 'closed'});
    root.innerHTML = '<style>' + STYLE + '</style><button type="button"></button>';
    const button = root.querySelector('button');
    const refresh = () => {
      const link = linkIn(card);
      const id = link && pinOf(link);
      host.style.display = id ? '' : 'none';
      const done = id && queued.has(id);
      button.textContent = done ? '✓ In Yamori' : 'Save to Yamori';
      button.className = done ? 'done' : '';
      return id;
    };
    for (const type of ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click',
                        'auxclick', 'dblclick', 'contextmenu', 'touchstart', 'touchend']) {
      host.addEventListener(type, (event) => {
        event.stopPropagation();
        if (type !== 'pointerdown' && type !== 'mousedown') event.preventDefault();
      });
    }
    let hovering = false;
    let fade = 0;
    button.addEventListener('click', () => {
      const id = refresh();
      if (!id || queued.has(id)) return;
      queued.add(id);
      window.__yamoriQueue.push(id);
      button.textContent = '✓ Saved to Yamori';
      button.className = 'done saved';
      host.style.opacity = '1';
      clearTimeout(fade);
      fade = setTimeout(() => { if (!hovering) host.style.opacity = ''; refresh(); }, 1600);
    });
    // Sit at the left edge of the picture, halfway down, wherever it is inside the card.
    const place = () => {
      let media = null;
      let area = 0;
      for (const el of card.querySelectorAll('img, video')) {
        const box = el.getBoundingClientRect();
        if (box.width * box.height > area) { area = box.width * box.height; media = el; }
      }
      if (!media) return;
      const box = media.getBoundingClientRect();
      const frame = card.getBoundingClientRect();
      host.style.top = (box.top - frame.top + box.height / 2) + 'px';
      host.style.left = (box.left - frame.left + 12) + 'px';
    };
    const show = () => {
      hovering = true;
      place();
      if (!button.classList.contains('saved')) refresh();
      host.style.opacity = '1';
    };
    host.__show = show;
    const hide = () => {
      hovering = false;
      if (!button.classList.contains('saved')) host.style.opacity = '';
    };
    card.addEventListener('pointerenter', show);
    card.addEventListener('pointerleave', hide);
    card.addEventListener('mouseover', show);
    pinCard(card);
    card.appendChild(host);
    refresh();
    place();
  };
  let pending = false;
  const scan = () => {
    pending = false;
    for (const link of document.querySelectorAll('a[href*="/pin/"]')) {
      if (pinOf(link) && link.querySelector('img, video')) attach(cardOf(link));
    }
  };
  window.__yamoriCount = () => {
    let count = 0;
    for (const card of cards) {
      if (card.isConnected && linkIn(card)) count++;
      else if (!card.isConnected) cards.delete(card);
    }
    return count;
  };
  // Whatever Pinterest did to the page meanwhile, a pin gets its button the moment the
  // pointer reaches it.
  document.addEventListener('pointerover', (event) => {
    const link = event.target instanceof Element && event.target.closest('a[href*="/pin/"]');
    if (!link || !pinOf(link) || !link.querySelector('img, video')) return;
    const card = cardOf(link);
    if (!card) return;
    const fresh = !card.__yamori || card.__yamori.parentNode !== card;
    attach(card);
    if (fresh && card.__yamori && card.__yamori.__show) card.__yamori.__show();
  }, true);
  setInterval(scan, 2000);
  new MutationObserver(() => {
    // A timer, not a frame callback: frames don't run while the window is hidden.
    if (!pending) { pending = true; setTimeout(scan, 150); }
  }).observe(document.documentElement, {childList: true, subtree: true});
  scan();
})()"""
_TAKE_SAVED: Final = (
    "(() => { const q = window.__yamoriQueue || []; window.__yamoriQueue = [];"
    " const n = window.__yamoriCount ? window.__yamoriCount() : -1;"
    " return JSON.stringify({ids: q, buttons: n}); })()"
)
_SAVED_POLL_MS: Final = 700
_SIDEBAR_WIDTH: Final = 232
_DOCKED_MARGINS: Final = (2, 2, 0, 2)
_FOLD_MS: Final = 280
_SLIDE_MS: Final = 240
_CONCEAL_MS: Final = 420
_WATCH_MS: Final = 60
_EDGE_ZONE: Final = 12
"""How close to the left edge the pointer brings back the hidden sidebar."""
_IDEAS: Final = "https://www.pinterest.com/ideas/"
Rules = Callable[[str], Purpose | None]
"""Why a window may load a URL (see `policy`), or None to block it."""
_INTRO: Final = (
    "This is Pinterest's own site, loaded straight from Pinterest. When you sign in, your "
    "password and session stay between this window and Pinterest: Yamori never reads them, "
    "and nothing is sent anywhere else. Yamori only gets the pins you choose to save, with "
    "the violet Save to Yamori buttons it adds to each pin, or with Save all here and Follow "
    "board in the toolbar."
)


@dataclass
class _HostStats:
    purpose: Purpose | None
    allowed: int = 0
    blocked: int = 0
    last: float = field(default_factory=time.time)


class _Guard(QWebEngineUrlRequestInterceptor):
    """Blocks every request outside the policy and counts what each host was used for."""

    changed = Signal()

    def __init__(self, rules: Rules) -> None:
        super().__init__()
        self._rules = rules
        self.hosts: dict[str, _HostStats] = {}

    def interceptRequest(self, info: QWebEngineUrlRequestInfo) -> None:
        url = info.requestUrl()
        purpose = self._rules(url.toString())
        host = url.host() or url.scheme()
        stats = self.hosts.setdefault(host, _HostStats(purpose))
        stats.last = time.time()
        if purpose is None:
            info.block(True)
            stats.blocked += 1
        else:
            stats.allowed += 1
        self.changed.emit()

    def totals(self) -> tuple[int, int]:
        return (
            sum(s.allowed for s in self.hosts.values()),
            sum(s.blocked for s in self.hosts.values()),
        )


class _Page(QWebEnginePage):
    """A page that stays on the allowed sites and hands every other link to Yamori."""

    external_link = Signal(str)
    popup_requested = Signal(object)

    def __init__(
        self, profile: QWebEngineProfile, rules: Rules = classify, parent: QWidget | None = None
    ) -> None:
        super().__init__(profile, parent)
        self.rules = rules
        self.permissionRequested.connect(lambda permission: permission.deny())
        self.fullScreenRequested.connect(lambda request: request.reject())

    def acceptNavigationRequest(
        self, url: QUrl | str, kind: QWebEnginePage.NavigationType, is_main_frame: bool
    ) -> bool:
        target = url.toString() if isinstance(url, QUrl) else url
        if self.rules(target) is not None:
            return True
        if is_main_frame and kind == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            self.external_link.emit(target)
        return False

    def createWindow(self, kind: QWebEnginePage.WebWindowType) -> QWebEnginePage:
        # Sign-in with Google, Apple or Facebook opens a small window of its own.
        popup = _Page(self.profile(), self.rules)
        popup.external_link.connect(self.external_link)
        self.popup_requested.emit(popup)
        return popup


class _Popup(QDialog):
    def __init__(self, page: _Page, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sign in")
        self.setStyleSheet(f"QDialog {{ background: {CHROME}; }}")
        self.resize(520, 700)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        address = AddressPill(editable=False, rules=page.rules, own=frozenset())
        layout.addWidget(address)
        # The view doesn't own its page. Without an owner here, the page made in createWindow
        # could be deleted as soon as that returns, taking the sign-in window with it.
        page.setParent(self)
        view = QWebEngineView()
        view.setPage(page)
        layout.addWidget(view, 1)
        page.urlChanged.connect(address.show_url)
        page.windowCloseRequested.connect(self.close)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)


class NetworkLog(QDialog):
    """Every site the window connected to or was stopped from reaching."""

    def __init__(self, guard: _Guard, site: str, intro: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"How the {site} window works")
        self.resize(640, 520)
        self._guard = guard
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        about = PlainLabel(intro, "muted")
        about.setWordWrap(True)
        layout.addWidget(about)
        layout.addSpacing(6)
        connections = PlainLabel(
            "Every site this window talked to since it opened. Anything not needed for "
            f"{site} or for signing in is blocked before it leaves your computer.",
            "muted",
        )
        connections.setWordWrap(True)
        layout.addWidget(connections)
        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(("Site", "Used for", "Requests", "Blocked"))
        self._table.verticalHeader().hide()
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self._table, 1)
        guard.changed.connect(self._refresh_soon)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._refresh)
        self._refresh()

    def _refresh_soon(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def _refresh(self) -> None:
        rows = sorted(self._guard.hosts.items(), key=lambda item: -item[1].last)
        self._table.setRowCount(len(rows))
        for row, (host, stats) in enumerate(rows):
            cells = (
                host,
                str(stats.purpose) if stats.purpose else "Not allowed",
                str(stats.allowed),
                str(stats.blocked) if stats.blocked else "",
            )
            for column, text in enumerate(cells):
                self._table.setItem(row, column, QTableWidgetItem(text))


class _PageFetcher:
    """Fetches pin pages with the window's session, one at a time, off screen.

    It works from a hidden page showing Pinterest's robots.txt: plain text, no scripts of
    Pinterest's own, but the same site, so the requests carry the signed-in session.
    """

    def __init__(
        self,
        profile: QWebEngineProfile,
        send: Callable[[bridge.Message], None],
        progress: Callable[[int, int], None],
    ) -> None:
        self._page = QWebEnginePage(profile)
        self._send = send
        self._progress = progress
        self._queue: dict[str, None] = {}
        self._ready = False
        self._busy = False
        self._done = 0
        self._page.loadFinished.connect(self._loaded)
        self._page.load(QUrl(_FETCHER_HOME))

    def add(self, ids: tuple[str, ...]) -> None:
        for pin_id in ids:
            self._queue.setdefault(pin_id, None)
        self._next()

    def _loaded(self, ok: bool) -> None:
        self._ready = ok
        if ok:
            self._next()
        else:
            QTimer.singleShot(5000, lambda: self._page.load(QUrl(_FETCHER_HOME)))

    def _next(self) -> None:
        if self._busy or not self._ready:
            return
        if not self._queue:
            self._done = 0
            self._progress(0, 0)
            return
        pin_id = next(iter(self._queue))
        del self._queue[pin_id]
        self._busy = True
        self._progress(self._done, self._done + len(self._queue) + 1)
        fetch_page(self._page, pin_id, lambda page: self._finished(pin_id, page))

    def _finished(self, pin_id: str, page: bytes) -> None:
        if page:
            self._send(bridge.PinPage(pin_id, page))
        else:
            self._send(bridge.PinsMissing((pin_id,)))
        self._done += 1
        self._busy = False
        QTimer.singleShot(_FETCH_GAP_MS, self._next)


class _BoardScanner:
    """Scrolls through boards for Yamori in a view that is never put on screen.

    The view is shown as far as Chromium can tell, so the board loads more pins as it
    scrolls, exactly as it would for the user, but nothing appears on the desktop.
    """

    def __init__(
        self,
        profile: QWebEngineProfile,
        send: Callable[[bridge.Message], None],
        say: Callable[[str], None],
    ) -> None:
        self._send = send
        self._say = say
        self._page = _Page(profile)
        self._view = QWebEngineView()
        self._view.setPage(self._page)
        self._view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self._view.resize(_SCAN_VIEWPORT)
        self._queue: dict[str, None] = {}
        self._url: str | None = None
        self._ids: dict[str, None] = {}
        self._hidden = 0
        self._still = 0
        self._name = ""
        self._board = False
        self._started = 0.0
        self._timer = QTimer()
        self._timer.setInterval(_COLLECT_EVERY_MS)
        self._timer.timeout.connect(self._step)
        self._page.loadFinished.connect(self._loaded)

    def add(self, url: str) -> None:
        if url != self._url:
            self._queue.setdefault(url, None)
        self._next()

    def _next(self) -> None:
        if self._url is not None or not self._queue:
            return
        self._url = next(iter(self._queue))
        del self._queue[self._url]
        self._ids.clear()
        self._hidden = self._still = 0
        self._name, self._board = "", False
        self._started = time.monotonic()
        self._view.show()
        self._say("Checking a followed board for Yamori…")
        self._page.load(QUrl(self._url))

    def _loaded(self, ok: bool) -> None:
        if self._url is None or self._timer.isActive():
            return
        if not ok:
            self._finish(complete=False, error="The board did not load")
            return
        QTimer.singleShot(_SCAN_SETTLE_MS, self._timer.start)

    def _step(self) -> None:
        if self._url is None:
            self._timer.stop()
            return
        if time.monotonic() - self._started > _SCAN_LIMIT_S:
            self._finish(complete=False, error="The board took too long to load")
            return
        self._page.runJavaScript(_SCAN_STEP, WORLD, self._stepped)

    def _stepped(self, result: object) -> None:
        if self._url is None or not isinstance(result, str):
            return
        try:
            step = json.loads(result)
        except ValueError:
            return
        before = len(self._ids)
        for pin_id in step.get("ids", []):
            if isinstance(pin_id, str) and len(self._ids) < bridge.MAX_PINS:
                self._ids.setdefault(pin_id, None)
        if isinstance(step.get("hidden"), int):
            self._hidden = max(self._hidden, step["hidden"])
        if step.get("board"):
            self._board = True
            self._name = str(step.get("title") or self._name)
        self._still = 0 if len(self._ids) > before else self._still + 1
        if len(self._ids) >= bridge.MAX_PINS:
            self._finish(complete=False, error="The board has too many pins to check fully")
        elif step.get("end") and self._still >= _COLLECT_PATIENCE:
            if not self._board:
                self._finish(complete=False, error="Pinterest did not show this board")
            elif self._hidden and not self._ids:
                self._finish(
                    complete=False, error="Pinterest only shows this board to signed-in visitors"
                )
            else:
                self._finish(complete=True, error="")

    def _finish(self, *, complete: bool, error: str) -> None:
        self._timer.stop()
        url, self._url = self._url, None
        if url is not None:
            self._send(
                bridge.BoardScanned(
                    url, self._name, tuple(self._ids), self._hidden, complete, error
                )
            )
        self._view.hide()
        self._page.load(QUrl("about:blank"))
        self._say("")
        QTimer.singleShot(_FETCH_GAP_MS, self._next)


def fetch_page(page: QWebEnginePage, pin_id: str, done: Callable[[bytes], None]) -> None:
    """Fetch a pin's page with the session of `page`; `done` gets b"" if that failed."""
    page.runJavaScript(_FETCH_PAGE % pin_id, WORLD)
    deadline = time.monotonic() + _PAGE_WAIT_MS / 1000

    def poll() -> None:
        page.runJavaScript(_TAKE_PAGE, WORLD, take)

    def take(text: object) -> None:
        if not isinstance(text, str):
            if time.monotonic() < deadline:
                QTimer.singleShot(250, poll)
            else:
                done(b"")
            return
        body = text.encode()
        done(body if 0 < len(body) <= bridge.MAX_PAGE else b"")

    QTimer.singleShot(250, poll)


class SiteWindow(QMainWindow):
    """A sidebar browser for one site, with Yamori's save buttons and privacy controls.

    Subclasses name the site, its address rules and pages, and how saved items reach Yamori.
    """

    SITE: ClassVar[str]
    HOME: ClassVar[str]
    INTRO: ClassVar[str]
    PROFILE: ClassVar[str]
    """Name of the browser profile; also keeps the windows' storage apart."""
    NOUN: ClassVar[str]
    """What the site's items are called ("pin", "post")."""
    LINKS: ClassVar[tuple[tuple[str, str, str], ...]]
    """Shortcuts in the sidebar: icon, label, address."""
    OWN: ClassVar[frozenset[Purpose]]
    """The purposes that are the site itself, so the address shows no label for them."""
    SAVE_ALL_TIP: ClassVar[str]
    COLLECT_STEP: ClassVar[str]
    """Reads the item IDs on the page and scrolls on; answers JSON {ids, hidden, end}."""

    @staticmethod
    def rules(url: str) -> Purpose | None:
        raise NotImplementedError

    def __init__(self, storage: Path, send: Callable[[bridge.Message], None]) -> None:
        super().__init__()
        self._send = send
        self._closing_for_wipe = False
        self.setWindowTitle(f"{self.SITE} · Yamori")
        # The window draws its own rounded frame, so the system's title bar and square
        # corners go; what lies outside the rounded corners is see-through.
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowIcon(icons.icon("logo", TOKENS.accent))
        self.resize(1180, 860)

        self._guard = _Guard(self.rules)
        self._profile = _profile(storage, self._guard, self, self.PROFILE)
        self._page = _Page(self._profile, self.rules, self)
        self._page.external_link.connect(lambda url: self._send(bridge.OpenLink(url)))
        self._page.popup_requested.connect(self._show_popup)
        self._view = QWebEngineView()
        self._view.setPage(self._page)
        self._log: NetworkLog | None = None

        self._collect_timer = QTimer(self)
        self._collect_timer.setInterval(_COLLECT_EVERY_MS)
        self._collect_timer.timeout.connect(self._collect)
        self._collected: dict[str, None] = {}
        self._hidden = 0
        self._still = 0

        self.setCentralWidget(self._build())
        self._setup_compact(storage)
        self._view.setFocus()
        for script in self._scripts():
            self._page.scripts().insert(script)
        self._saved_timer = QTimer(self)
        self._saved_timer.setInterval(_SAVED_POLL_MS)
        self._saved_timer.timeout.connect(self._take_saved)
        self._saved_timer.start()
        self._page.urlChanged.connect(self._on_url)
        self._guard.changed.connect(self._update_counts)
        self._page.load(QUrl(self.HOME))

    def _scripts(self) -> list[QWebEngineScript]:
        """Scripts added to every page; the save buttons among them fill `__yamoriQueue`."""
        return []

    def _add_actions(self, column: QVBoxLayout) -> None:
        """Room for the site's own buttons below Save all here."""

    def _page_changed(self, url: str) -> None:
        """Called whenever the page's address changes."""

    def _can_collect(self, url: str) -> bool:
        return self.rules(url) is Purpose.X or self.rules(url) is Purpose.PINTEREST

    def _deliver(self, ids: tuple[str, ...], hidden: int) -> None:
        """Hand saved or collected item IDs to Yamori."""
        raise NotImplementedError

    def _nothing_found(self) -> str:
        return f"No {self.NOUN}s found here."

    # -- layout ------------------------------------------------------------------------------

    def _build(self) -> QWidget:
        # Laid out like a modern sidebar browser: Yamori's controls in a slim column on the
        # left, Pinterest's site floating beside it as a rounded card. The frame itself is
        # the title bar: drag any free part of it to move the window.
        root = WindowFrame()
        self._frame = root
        layout = QHBoxLayout(root)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        side = Sidebar(root, _SIDEBAR_WIDTH)
        side.setFixedWidth(_SIDEBAR_WIDTH)
        self._side = side
        self._layout = layout
        column = QVBoxLayout(side.content)
        self._column = column
        column.setContentsMargins(*_DOCKED_MARGINS)
        column.setSpacing(6)

        top = QHBoxLayout()
        top.setContentsMargins(4, 0, 0, 0)
        top.setSpacing(2)
        mark = QLabel()
        mark.setPixmap(icons.brand(22))
        mark.setToolTip(f"Yamori's {self.SITE} window")
        top.addWidget(mark)
        self._side_toggle = ChromeButton("sidebar", tooltip="Hide the sidebar (Ctrl+B)")
        self._side_toggle.clicked.connect(self._toggle_compact)
        top.addWidget(self._side_toggle)
        top.addStretch(1)
        for role, tip, slot in (
            ("minimize", "Minimize", self.showMinimized),
            ("maximize", "Maximize", lambda: toggle_maximized(self)),
            ("close", "Close", self.close),
        ):
            control = WindowButton(role, tip)
            control.clicked.connect(slot)
            top.addWidget(control)
        column.addLayout(top)
        column.addSpacing(6)

        nav = QHBoxLayout()
        nav.setSpacing(2)
        for icon_name, tip, slot in (
            ("chevron_left", "Back", self._view.back),
            ("chevron_right", "Forward", self._view.forward),
            ("refresh", "Reload", self._view.reload),
        ):
            widget = ChromeButton(icon_name, tooltip=tip)
            widget.clicked.connect(slot)
            nav.addWidget(widget)
        nav.addStretch(1)
        column.addLayout(nav)

        self._address = AddressPill(editable=True, rules=self.rules, own=self.OWN)
        self._address.navigate.connect(self._go)
        column.addWidget(self._address)
        column.addSpacing(10)

        for icon_name, label, url in self.LINKS:
            link = ChromeButton(icon_name, label, wide=True)
            link.clicked.connect(lambda _=False, target=url: self._page.load(QUrl(target)))
            column.addWidget(link)
        column.addSpacing(10)

        self._save_all = ChromeButton(
            "library", "Save all here", self.SAVE_ALL_TIP, kind="primary", wide=True
        )
        self._save_all.clicked.connect(self._toggle_collect)
        column.addWidget(self._save_all)
        self._add_actions(column)
        column.addStretch(1)

        # How the window keeps a sign-in private, and every site it reached, in one place.
        self._counts = ChromeButton("shield", wide=True)
        self._counts.clicked.connect(self._show_log)
        column.addWidget(self._counts)
        wipe = ChromeButton(
            "trash",
            "Sign out and wipe",
            "Delete this window's cookies and cache",
            kind="danger",
            wide=True,
        )
        wipe.clicked.connect(self._wipe)
        column.addWidget(wipe)
        layout.addWidget(side)

        card = QWidget()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.addWidget(self._view)
        PageCorners(card, root.paint_backdrop)
        self._status = StatusPill(card)
        layout.addWidget(card, 1)
        self._update_counts()
        return root

    # -- compact mode ------------------------------------------------------------------------

    def _setup_compact(self, storage: Path) -> None:
        """Compact mode hides the sidebar; it slides back in from the window's left edge."""
        self._prefs = QSettings(str(storage / "window.ini"), QSettings.Format.IniFormat)
        self._compact = False
        self._revealed = False
        self._fold = QVariantAnimation(self)
        self._fold.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fold.valueChanged.connect(self._fold_step)
        self._slide = QVariantAnimation(self)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.valueChanged.connect(lambda x: self._side.move(int(x), self._side.y()))
        self._slide.finished.connect(self._slid)
        self._conceal = QTimer(self)
        self._conceal.setSingleShot(True)
        self._conceal.setInterval(_CONCEAL_MS)
        self._conceal.timeout.connect(lambda: self._reveal(False))
        QShortcut(QKeySequence("Ctrl+B"), self, self._toggle_compact)
        # Where the pointer is, checked a few times a second while compact. An event filter
        # on the whole application would see QtWebEngine's internal objects, which PySide
        # can't always wrap safely.
        self._watch = QTimer(self)
        self._watch.setInterval(_WATCH_MS)
        self._watch.timeout.connect(self._watch_pointer)
        if self._prefs.value("compact", False, type=bool):
            self._dock(False, animate=False)

    def _toggle_compact(self) -> None:
        self._dock(self._compact, animate=True)

    def _dock(self, docked: bool, *, animate: bool) -> None:
        self._fold.stop()
        self._slide.stop()
        self._conceal.stop()
        self._compact = not docked
        self._prefs.setValue("compact", self._compact)
        if self._compact:
            self._watch.start()
        else:
            self._watch.stop()
        self._side_toggle.setToolTip(
            "Keep the sidebar open (Ctrl+B)" if self._compact else "Hide the sidebar (Ctrl+B)"
        )
        if docked:
            # From floating (or hidden) back into the frame, unfolding to full width.
            self._revealed = False
            self._side.set_floating(False)
            self._column.setContentsMargins(*_DOCKED_MARGINS)
            self._side.setParent(None)
            self._layout.insertWidget(0, self._side)
            self._side.show()
            self._fold.setStartValue(0 if animate else _SIDEBAR_WIDTH)
        else:
            self._fold.setStartValue(_SIDEBAR_WIDTH if animate else 0)
        self._fold.setEndValue(_SIDEBAR_WIDTH if docked else 0)
        self._fold.setDuration(duration(_FOLD_MS) if animate else 0)
        if self._fold.duration():
            self._fold.start()
        else:
            self._fold_step(self._fold.endValue())
        if not docked:
            QTimer.singleShot(self._fold.duration() + 10, self._undock)

    def _fold_step(self, width: object) -> None:
        value = int(width) if isinstance(width, int | float) else 0
        self._side.setFixedWidth(value)
        self._layout.setSpacing(round(10 * value / _SIDEBAR_WIDTH))

    def _undock(self) -> None:
        """Take the folded sidebar out of the layout; it now floats, hidden off the edge."""
        if not self._compact:
            return
        self._layout.removeWidget(self._side)
        self._layout.setSpacing(0)
        self._side.setParent(self._frame)
        self._side.set_floating(True)
        self._side.setFixedWidth(_SIDEBAR_WIDTH + Sidebar.SHADOW)
        self._side.setGeometry(
            -_SIDEBAR_WIDTH - 60, 10, _SIDEBAR_WIDTH + Sidebar.SHADOW, self._frame.height() - 20
        )
        self._column.setContentsMargins(10, 10, 8, 10)
        self._side.hide()

    def _reveal(self, shown: bool) -> None:
        if not self._compact or shown == self._revealed:
            return
        focused = QApplication.focusWidget()
        if not shown and focused is not None and self._side.isAncestorOf(focused):
            return  # typing an address
        self._revealed = shown
        self._side.setGeometry(
            self._side.x(),
            10,
            _SIDEBAR_WIDTH + Sidebar.SHADOW,
            max(200, self._frame.height() - 20),
        )
        self._side.show()
        self._side.raise_()
        self._slide.stop()
        self._slide.setStartValue(self._side.x())
        self._slide.setEndValue(10 if shown else -_SIDEBAR_WIDTH - 60)
        self._slide.setDuration(duration(_SLIDE_MS))
        if self._slide.duration():
            self._slide.start()
        else:
            self._side.move(self._slide.endValue(), 10)
            self._slid()

    def _slid(self) -> None:
        if not self._revealed and self._compact:
            self._side.hide()

    def _watch_pointer(self) -> None:
        if not self._compact or not self.isActiveWindow():
            return
        at = self._frame.mapFromGlobal(QCursor.pos())
        inside = 0 <= at.y() <= self._frame.height()
        if not self._revealed:
            if inside and 0 <= at.x() <= _EDGE_ZONE:
                self._reveal(True)
            return
        if self._side.geometry().adjusted(-24, -24, 24 - Sidebar.SHADOW, 24).contains(at):
            self._conceal.stop()
        elif not self._conceal.isActive():
            self._conceal.start()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "_frame"):
            self._frame.update()  # square corners when maximized, round otherwise
        super().changeEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(1180, 860)

    # -- navigation --------------------------------------------------------------------------

    def _go(self, url: str) -> None:
        if self.rules(url) is None:
            self._say(f"This window only opens {self.SITE}.")
            return
        self._page.load(QUrl(url))

    def _on_url(self, url: QUrl) -> None:
        self._address.show_url(url)
        text = url.toString()
        self._save_all.setEnabled(self._can_collect(text))
        self._page_changed(text)
        if self._collect_timer.isActive():
            self._stop_collect("Stopped: the page changed.")

    def _show_popup(self, page: _Page) -> None:
        popup = _Popup(page, self)
        popup.show()

    def _say(self, text: str) -> None:
        self._status.say(text)

    def _update_counts(self) -> None:
        allowed, blocked = self._guard.totals()
        self._counts.setText(
            f"{blocked} request{'s' * (blocked != 1)} blocked" if blocked else "Nothing blocked"
        )
        self._counts.setToolTip(
            f"{allowed} requests went to {self.SITE} or a sign-in page, {blocked} were blocked."
            "\nOpen to see how this window works and every site it reached."
        )

    def _show_log(self) -> None:
        if self._log is None:
            self._log = NetworkLog(self._guard, self.SITE, self.INTRO, self)
        self._log.show()
        self._log.raise_()

    # -- saving ------------------------------------------------------------------------------

    def _take_saved(self) -> None:
        if self.rules(self._page.url().toString()) in {Purpose.PINTEREST, Purpose.X}:
            self._page.runJavaScript(_TAKE_SAVED, WORLD, self._saved)

    def _saved(self, result: object) -> None:
        if not isinstance(result, str):
            return
        try:
            state = json.loads(result)
        except ValueError:
            return
        buttons = state.get("buttons")
        if isinstance(buttons, int) and buttons >= 0 and not self._collect_timer.isActive():
            here = f"\n\nSave buttons on {buttons} {self.NOUN}{'s' * (buttons != 1)} here"
            self._save_all.setToolTip(self.SAVE_ALL_TIP + (here if buttons else ""))
        ids = tuple(dict.fromkeys(i for i in state.get("ids", []) if isinstance(i, str)))[
            : bridge.MAX_PINS
        ]
        if ids:
            self._deliver(ids, 0)
            self._say(f"Queued in Yamori: {len(ids)} {self.NOUN}{'s' * (len(ids) != 1)}.")

    def _toggle_collect(self) -> None:
        if self._collect_timer.isActive():
            self._stop_collect("Stopped.")
            return
        self._collected.clear()
        self._hidden = 0
        self._still = 0
        self._save_all.setText("Stop")
        self._save_all.set_busy(True)
        self._say(f"Scrolling through the page and collecting {self.NOUN}s…")
        self._collect_timer.start()

    def _collect(self) -> None:
        if not self._can_collect(self._page.url().toString()):
            self._stop_collect(f"Stopped: this is not a {self.SITE} page.")
            return
        self._page.runJavaScript(self.COLLECT_STEP, WORLD, self._collected_step)

    def _collected_step(self, result: object) -> None:
        if not self._collect_timer.isActive() or not isinstance(result, str):
            return
        try:
            step = json.loads(result)
        except ValueError:
            return
        before = len(self._collected)
        for pin_id in step.get("ids", [])[: bridge.MAX_PINS]:
            if isinstance(pin_id, str):
                self._collected.setdefault(pin_id, None)
        hidden = step.get("hidden")
        if isinstance(hidden, int):
            self._hidden = max(self._hidden, hidden)
        grew = len(self._collected) > before
        self._still = 0 if grew else self._still + 1
        self._say(f"Collecting {self.NOUN}s… {len(self._collected)} found so far.")
        full = len(self._collected) >= bridge.MAX_PINS
        if full or (step.get("end") and self._still >= _COLLECT_PATIENCE):
            self._stop_collect(None)

    def _stop_collect(self, reason: str | None) -> None:
        self._collect_timer.stop()
        self._save_all.setText("Save all here")
        self._save_all.set_busy(False)
        ids = tuple(self._collected)[: bridge.MAX_PINS]
        if ids or self._hidden:
            self._deliver(ids, self._hidden)
        found = f"{len(ids)} {self.NOUN}{'s' * (len(ids) != 1)} sent to Yamori."
        if not ids:
            found = self._nothing_found() if not self._hidden else self._only_signed_in()
        self._say(f"{reason} {found}" if reason else found)
        self._collected.clear()

    # -- sign out ----------------------------------------------------------------------------

    def _wipe(self) -> None:
        answer = QMessageBox.question(
            self,
            "Sign out and wipe",
            "This deletes the cookies, cache and site data of this window, which signs you out "
            f"of {self.SITE} here. Your Yamori library is not touched. The window closes "
            "afterwards.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._profile.cookieStore().deleteAllCookies()
        self._profile.clearHttpCache()
        self._profile.clearAllVisitedLinks()
        self._send(bridge.SignedOut())
        self._closing_for_wipe = True
        self.close()

    def _only_signed_in(self) -> str:
        return (
            f"{self.SITE} only shows these {self.NOUN}s to signed-in visitors. "
            "Sign in to save them."
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        self._collect_timer.stop()
        super().closeEvent(event)


class PinterestWindow(SiteWindow):
    SITE = "Pinterest"
    HOME = HOME
    INTRO = _INTRO
    PROFILE = "pinterest"
    NOUN = "pin"
    OWN = frozenset({Purpose.PINTEREST})
    LINKS = (("pin", "Home", HOME), ("search", "Ideas", _IDEAS))
    SAVE_ALL_TIP = "Scroll through this feed or board\nand save its pins"
    COLLECT_STEP = _COLLECT_STEP

    @staticmethod
    def rules(url: str) -> Purpose | None:
        return classify(url)

    def __init__(self, storage: Path, send: Callable[[bridge.Message], None]) -> None:
        super().__init__(storage, send)
        self._fetcher = _PageFetcher(self._profile, send, self._fetch_progress)
        self._scanner = _BoardScanner(self._profile, send, self._fetch_progress_text)

    def _scripts(self) -> list[QWebEngineScript]:
        return [_skin(), _save_buttons()]

    def _add_actions(self, column: QVBoxLayout) -> None:
        self._follow = ChromeButton(
            "folder_plus",
            "Follow board",
            "Keep this board in sync\nin a folder of its own",
            wide=True,
        )
        self._follow.clicked.connect(self._follow_board)
        column.addWidget(self._follow)

    def _can_collect(self, url: str) -> bool:
        return is_pinterest_page(url) and pin_on_page(url) is None

    def _page_changed(self, url: str) -> None:
        self._follow.setEnabled(board_url(url) is not None)

    def _deliver(self, ids: tuple[str, ...], hidden: int) -> None:
        self._send(bridge.PinsFound(ids, hidden))

    def fetch_for_yamori(self, ids: tuple[str, ...]) -> None:
        """Yamori asks for these pins' pages; they are fetched one by one in the background."""
        self._fetcher.add(ids)

    def scan_for_yamori(self, url: str) -> None:
        """Yamori asks for the pins of a followed board."""
        self._scanner.add(url)

    def _fetch_progress_text(self, text: str) -> None:
        self._status.progress(text)

    def _follow_board(self) -> None:
        url = board_url(self._page.url().toString())
        if url is None:
            return

        def named(title: object) -> None:
            name = " ".join(str(title or "").split())
            if not name:
                self._say("This page does not look like a board.")
                return
            self._send(bridge.FollowBoard(url, name[:60]))
            self._say(
                f"Following “{name}”. Yamori saves its pins into a folder of the same name "
                "and checks it for new pins every few hours."
            )

        self._page.runJavaScript(_BOARD_TITLE, WORLD, named)

    def _fetch_progress(self, done: int, total: int) -> None:
        text = f"Downloading pin details for Yamori: {done} of {total}" if total else ""
        self._status.progress(text)


def _profile(storage: Path, guard: _Guard, parent: QWidget, label: str) -> QWebEngineProfile:
    storage.mkdir(mode=0o700, parents=True, exist_ok=True)
    profile = QWebEngineProfile(label, parent)
    profile.setPersistentStoragePath(str(storage / "profile"))
    profile.setCachePath(str(storage / "cache"))
    profile.setHttpCacheMaximumSize(256 << 20)
    profile.setPersistentCookiesPolicy(
        QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies
    )
    profile.setSpellCheckEnabled(False)
    # Look like the Chrome it is, minus the QtWebEngine token, which some sign-in pages refuse.
    profile.setHttpUserAgent(_QT_TOKEN.sub("", profile.httpUserAgent()))
    profile.setUrlRequestInterceptor(guard)
    profile.downloadRequested.connect(_refuse_download)
    settings = profile.settings()
    attribute = QWebEngineSettings.WebAttribute
    for name, value in (
        (attribute.JavascriptCanOpenWindows, True),  # sign-in windows
        (attribute.JavascriptCanAccessClipboard, False),
        (attribute.JavascriptCanPaste, False),
        (attribute.LocalContentCanAccessRemoteUrls, False),
        (attribute.LocalContentCanAccessFileUrls, False),
        (attribute.PluginsEnabled, False),
        (attribute.PdfViewerEnabled, False),
        (attribute.ScreenCaptureEnabled, False),
        (attribute.WebRTCPublicInterfacesOnly, True),
        (attribute.DnsPrefetchEnabled, False),
        (attribute.AllowRunningInsecureContent, False),
        (attribute.NavigateOnDropEnabled, False),
        (attribute.FullScreenSupportEnabled, False),
    ):
        settings.setAttribute(name, value)
    return profile


def button_style(place: str = "left:12px;top:50%;transform:translateY(-50%);") -> str:
    """Looks of the Save to Yamori button; `place` positions it on the card (CSS)."""
    t = TOKENS
    return (
        ":host{all:initial;position:absolute;z-index:2147483000;"
        f"opacity:0;transition:opacity .16s ease;pointer-events:auto;{place}}}"
        f"button{{font:600 13px/1 {skin.FONT_STACK};letter-spacing:.01em;border:0;"
        "border-radius:999px;padding:9px 14px;cursor:pointer;"
        f"color:{t.accent_ink};background:linear-gradient(135deg,{t.accent_from},"
        f"{t.accent_mid} 55%,{t.accent_to});"
        "box-shadow:0 4px 14px rgba(0,0,0,.35),inset 0 0 0 1px rgba(255,255,255,.12)}"
        f"button:hover{{filter:brightness(1.08)}}"
        f"button.done{{background:{t.surface};color:{t.success};cursor:default;"
        f"box-shadow:0 4px 14px rgba(0,0,0,.35),inset 0 0 0 1px {t.border_strong}}}"
        "button.done:hover{filter:none}"
    )


def _skin() -> QWebEngineScript:
    script = QWebEngineScript()
    script.setName("yamori-skin")
    script.setSourceCode(skin.injection_script())
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(WORLD)
    script.setRunsOnSubFrames(False)
    return script


def _save_buttons() -> QWebEngineScript:
    script = QWebEngineScript()
    script.setName("yamori-save-buttons")
    script.setSourceCode(_SAVE_BUTTONS_TEMPLATE.replace("__STYLE__", json.dumps(button_style())))
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
    script.setWorldId(WORLD)
    script.setRunsOnSubFrames(False)
    return script


def _refuse_download(download: QWebEngineDownloadRequest) -> None:
    download.cancel()
