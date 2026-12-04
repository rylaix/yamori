# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""How the browser process sets up Chromium and the look of Pinterest's site."""

from __future__ import annotations

import os

import pytest

from yamori.browser import main, skin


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


def test_sign_in_code_panel_keeps_pinterests_light_colors() -> None:
    css = skin.stylesheet()
    rule = css[css.index('div:has([data-test-id="qr-code-image"])') :]
    assert "--sema-color-text-default:#211922" in rule
    assert "--sema-color-background-default:#ffffff" in rule
