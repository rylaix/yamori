# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The X window: X's own site, with a Save to Yamori button on every post."""

from __future__ import annotations

import json
from typing import Final

from PySide6.QtWebEngineCore import QWebEngineScript

from yamori.browser import bridge
from yamori.browser.policy import X_HOME, Purpose, classify_x, is_x_page
from yamori.browser.window import WORLD, SiteWindow, button_style

_BOOKMARKS: Final = "https://x.com/i/bookmarks"
_EXPLORE: Final = "https://x.com/explore"
_INTRO: Final = (
    "This is X's own site, loaded straight from X. Signing in is up to you. If you do, your "
    "password and session stay between this window and X: Yamori never reads them, and "
    "nothing is sent anywhere else. Yamori only gets the posts you choose to save, with the "
    "violet Save to Yamori button on each post, or with Save all here in the sidebar. Saved "
    "posts are then downloaded like pasted links, without your account, so posts from "
    "protected accounts can't be saved."
)

# Finds the posts on the page and the ID of each. X's page comes in more than one shape (the
# signed-out site has plain <article> elements without X's usual test markers), so this only
# relies on what both have: one <article> per post, holding links to the post. A quoted post's
# links sit inside the quote's own clickable box (role="link") within the article and are
# skipped. Signed in, X gives every link role="link" itself, so the quote's box is looked for
# from the link's parent up. The post opened on its own page falls back to the page's address.
_POST_OF: Final = r"""
  const STATUS = /^\/[A-Za-z0-9_]{1,15}\/status\/([0-9]{1,19})(?:\/(?:photo|video)\/[0-9]+)?\/?$/;
  const postsIn = (root) => [...root.querySelectorAll('article')]
    .filter((article) => !article.parentElement || !article.parentElement.closest('article'));
  const mainColumn = () => document.querySelector('[data-testid="primaryColumn"]')
    || document.querySelector('main') || document;
  const postOf = (article) => {
    for (const link of article.querySelectorAll('a[href*="/status/"]')) {
      const box = link.parentElement && link.parentElement.closest('[role="link"]');
      if (box && box !== article && article.contains(box)) continue;
      if (link.closest('article') !== article) continue;
      try {
        const m = STATUS.exec(new URL(link.getAttribute('href') || '', location.href).pathname);
        if (m) return m[1];
      } catch (error) {}
    }
    const m = STATUS.exec(location.pathname);
    return m && postsIn(mainColumn())[0] === article ? m[1] : null;
  };
"""

# Reads the posts in the main column, then scrolls on. X only keeps the posts near the screen
# on the page, so they are gathered at every step rather than at the end.
_COLLECT_STEP: Final = (
    "(() => {"
    + _POST_OF
    + r"""
  const ids = [];
  for (const article of postsIn(mainColumn())) {
    const id = postOf(article);
    if (id) ids.push(id);
  }
  const end = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 4;
  window.scrollBy(0, Math.round(window.innerHeight * 0.85));
  return JSON.stringify({ids, hidden: 0, end});
})()"""
)

# Adds a Save to Yamori button to every post, shown while the pointer is over it. Like the
# Pinterest buttons it lives in Yamori's own script world and in a closed shadow root, so X's
# scripts and styles can't see or reach it; clicks only queue the post ID in this world.
_SAVE_BUTTONS: Final = (
    "(() => {"
    + r"""
  if (!/(^|\.)(x|twitter)\.com$/.test(location.hostname) || window.__yamoriButtons) return;
  window.__yamoriButtons = true;
  window.__yamoriQueue = [];
  const queued = new Set();
  const posts = new Set();
  const STYLE = __STYLE__;
"""
    + _POST_OF
    + r"""
  const attach = (article) => {
    if (article.__yamori) {
      // X redraws posts as you scroll and drops what it didn't put there: put it back.
      if (article.__yamori.parentNode !== article) article.appendChild(article.__yamori);
      return;
    }
    if (!postOf(article)) return;
    posts.add(article);
    const host = document.createElement('div');
    article.__yamori = host;
    const root = host.attachShadow({mode: 'closed'});
    root.innerHTML = '<style>' + STYLE + '</style><button type="button"></button>';
    const button = root.querySelector('button');
    const refresh = () => {
      const id = postOf(article);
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
    article.addEventListener('pointerenter', () => {
      hovering = true;
      if (!button.classList.contains('saved')) refresh();
      host.style.opacity = '1';
    });
    article.addEventListener('pointerleave', () => {
      hovering = false;
      if (!button.classList.contains('saved')) host.style.opacity = '';
    });
    if (getComputedStyle(article).position === 'static') article.style.position = 'relative';
    article.appendChild(host);
    refresh();
  };
  let pending = false;
  const scan = () => {
    pending = false;
    for (const article of postsIn(document)) attach(article);
  };
  window.__yamoriCount = () => {
    let count = 0;
    for (const article of posts) {
      if (article.isConnected) count++;
      else posts.delete(article);
    }
    return count;
  };
  setInterval(scan, 2000);
  new MutationObserver(() => {
    if (!pending) { pending = true; setTimeout(scan, 150); }
  }).observe(document.documentElement, {childList: true, subtree: true});
  scan();
})()"""
)
# Top right of the post, left of X's own buttons there (Grok and the "more" menu). It stays
# low in the page's stacking order, so X's menus, dialogs and banners cover it.
_BUTTON_PLACE: Final = "top:10px;right:92px;z-index:1;"


class XWindow(SiteWindow):
    SITE = "X"
    HOME = X_HOME
    INTRO = _INTRO
    PROFILE = "x"
    NOUN = "post"
    OWN = frozenset({Purpose.X, Purpose.X_MEDIA})
    LINKS = (
        ("library", "Home", X_HOME),
        ("bookmark", "Bookmarks", _BOOKMARKS),
        ("search", "Explore", _EXPLORE),
    )
    SAVE_ALL_TIP = "Scroll through this timeline, profile\nor list and save its posts"
    COLLECT_STEP = _COLLECT_STEP

    @staticmethod
    def rules(url: str) -> Purpose | None:
        return classify_x(url)

    def _scripts(self) -> list[QWebEngineScript]:
        script = QWebEngineScript()
        script.setName("yamori-save-buttons")
        style = json.dumps(button_style(_BUTTON_PLACE))
        script.setSourceCode(_SAVE_BUTTONS.replace("__STYLE__", style))
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setWorldId(WORLD)
        script.setRunsOnSubFrames(False)
        return [script]

    def _can_collect(self, url: str) -> bool:
        return is_x_page(url)

    def _deliver(self, ids: tuple[str, ...], hidden: int) -> None:
        if ids:
            self._send(bridge.PostsFound(ids))
