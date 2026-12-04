# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Yamori's look for Pinterest's site, built from the app's own design tokens.

Pinterest's site takes its colors from a set of "semantic" CSS variables (background, text,
border, icon, each with hover and pressed states). Setting those variables repaints the whole
site consistently, without touching its layout. The fixed light and dark variants, used for
text and icons drawn over pictures, stay as Pinterest has them so they remain readable.
"""

from __future__ import annotations

import base64
import json
from functools import cache
from typing import Final

from yamori.ui.theme import FONT_DIR, TOKENS

_FONTS: Final = (("DMSans-Regular.ttf", 400), ("DMSans-Medium.ttf", 500), ("DMSans-Bold.ttf", 700))
FONT_STACK: Final = '"Yamori DM Sans", "DM Sans", system-ui, sans-serif'
# The sign-in QR code. Pinterest puts it on a panel it paints light with an inline style, which
# left the themed text on it unreadable: that panel takes the theme's surface instead. The
# code itself stays dark on white, the way phones read it best, in every layout.
_LIGHT_PANEL: Final = '[style*="background-color: rgb(246, 246, 243)"]'
_QR_FRAME: Final = 'div:has(> [data-test-id="qr-code-image"])'


def _rgba(color: str, alpha: float) -> str:
    red, green, blue = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({red},{green},{blue},{alpha:g})"


def _semantic() -> dict[str, str]:
    t = TOKENS
    states: dict[str, tuple[str, str, str]] = {
        # name: (normal, hover, pressed)
        "background-default": (t.bg, t.surface, t.raised),
        "background-subtle": (t.surface, t.raised, t.hover),
        "background-secondary": (t.raised, t.hover, t.border_strong),
        "background-tertiary": (t.hover, t.border_strong, t.border_strong),
        "background-selected": (t.text, t.text_soft, t.muted),
        "background-inverse": (t.text, t.text_soft, t.muted),
        "background-disabled": (t.raised, t.raised, t.raised),
        "background-elevated-opaque-default": (t.surface, t.raised, t.hover),
        "background-elevated-opaque-subtle": (t.surface, t.raised, t.hover),
        "background-elevated-opaque-secondary": (t.raised, t.hover, t.border_strong),
        "background-elevated-opaque-tertiary": (t.hover, t.border_strong, t.border_strong),
        "background-primary": (t.accent_from, t.accent_mid, t.accent_to),
        "pinterest": (t.accent_from, t.accent_mid, t.accent_to),
        "background-neutral-weak": (t.raised, t.hover, t.border_strong),
        "background-info-weak": (t.accent_soft, t.hover, t.border_strong),
        "background-recommendation-weak": (t.accent_soft, t.hover, t.border_strong),
        "background-success-weak": (t.raised, t.hover, t.border_strong),
        "background-warning-weak": (t.warning_soft, t.warning_soft, t.warning_soft),
        "background-error-weak": (t.danger_soft, t.danger_soft, t.danger_soft),
        "border-decorative": (t.border, t.border_strong, t.border_strong),
        "border-interactive": (t.border_strong, t.faint, t.muted),
        "border-selected": (t.accent, t.accent_hover, t.accent_hover),
        "border-disabled": (t.border, t.border, t.border),
        "border-inverse": (t.bg, t.bg, t.bg),
        "border-focus-outer-default": (t.accent, t.accent, t.accent),
        "border-focus-inner-default": (t.bg, t.bg, t.bg),
        "text-default": (t.text, t.text, t.text_soft),
        "text-neutral": (t.text_soft, t.text, t.text),
        "text-subtle": (t.muted, t.text_soft, t.text_soft),
        "text-disabled": (t.faint, t.faint, t.faint),
        "text-inverse": (t.bg, t.bg, t.bg),
        "text-inverse-subtle": (t.border_strong, t.border_strong, t.border_strong),
        "text-link": (t.accent_hover, t.accent, t.accent),
        "text-primary": (t.accent, t.accent_hover, t.accent_hover),
        "text-recommendation": (t.accent, t.accent_hover, t.accent_hover),
        "text-error": (t.danger, t.danger, t.danger),
        "text-success": (t.success, t.success, t.success),
        "text-warning": (t.warning, t.warning, t.warning),
        "icon-default": (t.text, t.text, t.text_soft),
        "icon-neutral": (t.muted, t.text_soft, t.text_soft),
        "icon-subtle": (t.muted, t.text_soft, t.text_soft),
        "icon-disabled": (t.faint, t.faint, t.faint),
        "icon-inverse": (t.bg, t.bg, t.bg),
        "icon-link": (t.accent_hover, t.accent, t.accent),
        "icon-primary": (t.accent, t.accent_hover, t.accent_hover),
        "icon-verified-pinner": (t.accent, t.accent_hover, t.accent_hover),
        "icon-recommendation": (t.accent, t.accent_hover, t.accent_hover),
    }
    values: dict[str, str] = {}
    for name, (normal, hover, pressed) in states.items():
        values[f"--sema-color-{name}"] = normal
        values[f"--sema-color-hover-{name}"] = hover
        values[f"--sema-color-pressed-{name}"] = pressed
    for level in (50, 60, 70, 80, 90, 95):
        values[f"--sema-color-background-elevated-wash-{level}-default"] = _rgba(
            t.surface, level / 100
        )
        values[f"--sema-color-hover-background-elevated-wash-{level}-default"] = _rgba(
            t.raised, level / 100
        )
    scrim = _rgba(t.bg, 0.8)
    values["--sema-color-background-elevated-scrim-opaque"] = (
        f"linear-gradient(180deg,{scrim},{scrim})"
    )
    values["--sema-color-background-elevated-scrim-translucent"] = _rgba(t.stage, 0.55)
    values["--sema-color-background-elevated-wash-image-tint"] = "rgba(255,255,255,.04)"
    values["--base-font-family-default-latin"] = FONT_STACK
    return values


@cache
def stylesheet() -> str:
    faces = "".join(
        "@font-face{font-family:'Yamori DM Sans';font-style:normal;font-display:swap;"
        f"font-weight:{weight};src:url(data:font/ttf;base64,"
        f"{base64.b64encode((FONT_DIR / name).read_bytes()).decode()}) format('truetype')}}"
        for name, weight in _FONTS
        if (FONT_DIR / name).is_file()
    )
    variables = ";".join(f"{name}:{value}" for name, value in _semantic().items())
    # html:root outranks Pinterest's own :root rule, wherever its stylesheet ends up.
    return (
        f"{faces}html:root{{color-scheme:dark;{variables}}}"
        f"html,body{{background-color:{TOKENS.bg}!important}}"
        f"::selection{{background:{TOKENS.accent_soft};color:{TOKENS.text}}}"
        # Thin lilac scrollbars on a clear track, like the rest of Yamori.
        f"*{{scrollbar-width:thin;scrollbar-color:{TOKENS.border_strong} transparent}}"
        f"html:hover{{scrollbar-color:{TOKENS.faint} transparent}}"
        f"{_LIGHT_PANEL}{{background-color:{TOKENS.surface}!important}}"
        f"{_QR_FRAME}{{background-color:#ffffff!important}}"
    )


def injection_script() -> str:
    """JavaScript that adds the stylesheet to a Pinterest page as soon as it exists."""
    return (
        "(() => {"
        " if (!/(^|\\.)pinterest\\.[a-z.]{2,10}$/.test(location.hostname)) return;"
        f" const css = {json.dumps(stylesheet())};"
        " const add = () => {"
        "  if (document.getElementById('yamori-skin')) return;"
        "  const root = document.head || document.documentElement;"
        "  if (!root) return;"
        "  const style = document.createElement('style');"
        "  style.id = 'yamori-skin';"
        "  style.textContent = css;"
        "  root.appendChild(style);"
        " };"
        " add();"
        # The page may not have a root element yet, and could later drop the style: keep it.
        " new MutationObserver(add).observe(document, {childList: true, subtree: true});"
        "})()"
    )
