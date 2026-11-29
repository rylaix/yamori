# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Process bootstrap: environment confinement and logging.

Runs before any Qt import. Per-user locations (XDG dirs, TMPDIR, the Mesa shader cache) are
pointed into the project so the GUI stack writes nothing outside it. Loader variables that
could make Qt pull in native code from elsewhere are dropped.
"""

from __future__ import annotations

import logging
import os
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from types import MappingProxyType
from typing import Final

from yamori.paths import AppPaths

SANDBOX_MARKER_VAR: Final = "YAMORI_SANDBOX"

_XDG_REDIRECTS: Final = {
    "XDG_CONFIG_HOME": "config",
    "XDG_CACHE_HOME": "cache",
    "XDG_DATA_HOME": "share",
    "XDG_STATE_HOME": "state",
}
# Variables that make Qt load plugins/QML from arbitrary locations: never trust them.
_UNTRUSTED_LOADER_VARS: Final = (
    "QT_PLUGIN_PATH",
    "QT_QPA_PLATFORM_PLUGIN_PATH",
    "QML_IMPORT_PATH",
    "QML2_IMPORT_PATH",
    "QT_STYLE_OVERRIDE",
)
# Our own variables, stripped from the environment handed to the user's browser.
_PRIVATE_VAR_PREFIXES: Final = ("YAMORI_", "PYTHON", "PIP_", "VIRTUAL_ENV")


@dataclass(frozen=True, slots=True)
class BootContext:
    paths: AppPaths
    host_environment: Mapping[str, str]
    """Environment as it was before confinement, for handing URLs to the desktop's browser."""
    sandboxed: bool


def bootstrap() -> BootContext:
    paths = AppPaths.discover()
    host_environment = MappingProxyType(
        {k: v for k, v in os.environ.items() if not k.startswith(_PRIVATE_VAR_PREFIXES)}
    )
    paths.ensure()
    confine_environment(paths)
    configure_logging(paths)
    return BootContext(
        paths=paths,
        host_environment=host_environment,
        sandboxed=os.environ.get(SANDBOX_MARKER_VAR) == "1",
    )


def confine_environment(paths: AppPaths) -> None:
    for variable, subdir in _XDG_REDIRECTS.items():
        target = paths.runtime / subdir
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.environ[variable] = str(target)

    os.environ["TMPDIR"] = str(paths.tmp)
    os.environ["MESA_SHADER_CACHE_DIR"] = str(paths.runtime / "cache" / "mesa")
    tempfile.tempdir = str(paths.tmp)

    for variable in _UNTRUSTED_LOADER_VARS:
        os.environ.pop(variable, None)

    # Silence expected, non-actionable noise: the theme D-Bus probe (D-Bus is deliberately
    # absent in the sandbox) and FFmpeg's per-file stream dumps.
    os.environ["QT_LOGGING_RULES"] = ";".join(
        ("*.debug=false", "qt.qpa.theme.dbus=false", "qt.multimedia.ffmpeg*=false",
         "qt.multimedia.playbackengine.codec=false")
    )  # fmt: skip


def configure_logging(paths: AppPaths) -> None:
    formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    file_handler = RotatingFileHandler(
        paths.logs / "yamori.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(logging.WARNING)
    console_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if os.environ.get("YAMORI_TRACE_INPUT") == "1":  # input diagnostics, opt-in
        logging.getLogger("yamori.ui.motion").setLevel(logging.DEBUG)
    root.handlers[:] = [file_handler, console_handler]

    # httpx logs every request URL at INFO; that is noise and leaks browsing history to disk.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
