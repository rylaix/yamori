# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""How the browser process sets up Chromium and the look of Pinterest's site."""

from __future__ import annotations

import os

import pytest

from yamori.browser import bridge, main, skin


def test_fedcm_is_off_so_google_sign_in_opens_its_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QTWEBENGINE_CHROMIUM_FLAGS", raising=False)
    main._harden_environment()
    assert "--disable-features=FedCm" in os.environ["QTWEBENGINE_CHROMIUM_FLAGS"].split()


def test_fedcm_joins_features_that_are_already_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-features=Foo --no-sandbox")
    main._harden_environment()
    flags = os.environ["QTWEBENGINE_CHROMIUM_FLAGS"].split()
    assert [f for f in flags if f.startswith("--disable-features=")] == [
        "--disable-features=Foo,FedCm"
    ]
    assert "--no-sandbox" not in flags


def test_window_follows_yamoris_animation_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    from yamori.ui import motion
    from yamori.ui.pinterest import _environment

    monkeypatch.setattr(motion, "_state", {"enabled": False, "depth": 0})
    assert _environment().value(bridge.ANIMATIONS_VARIABLE) == "0"
    monkeypatch.setattr(motion, "_state", {"enabled": True, "depth": 0})
    assert _environment().value(bridge.ANIMATIONS_VARIABLE) == "1"


def test_sign_in_code_stays_dark_on_white_on_a_themed_panel() -> None:
    css = skin.stylesheet()
    assert 'div:has(> [data-test-id="qr-code-image"]){background-color:#ffffff!important}' in css
    panel = '[style*="background-color: rgb(246, 246, 243)"]{background-color:'
    assert panel in css
