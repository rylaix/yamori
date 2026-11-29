#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
# Portable launcher. Everything (virtualenv, pip cache, data, Qt caches) stays inside this
# folder; nothing is written to $HOME or system locations.
#
# Dependencies are installed from requirements.lock with --require-hashes (every artifact is
# verified against a pinned SHA-256) and --only-binary (no setup.py / build scripts are ever
# executed during installation).
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
VENV="$ROOT/.venv"
LOCK="$ROOT/requirements.lock"
STAMP="$VENV/.yamori-lock.sha256"
PYTHON="${YAMORI_PYTHON:-python3}"

export YAMORI_HOME="$ROOT"
export PYTHONNOUSERSITE=1                       # ignore ~/.local/lib/python*/site-packages
export PYTHONPYCACHEPREFIX="$ROOT/.cache/pycache"
export PIP_CACHE_DIR="$ROOT/.cache/pip"
export PIP_CONFIG_FILE=/dev/null                # ignore user/global pip configuration
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_NO_INPUT=1

if [[ ! -x "$VENV/bin/python" ]]; then
    "$PYTHON" - <<'PY' || { echo "Yamori needs Python >= 3.12" >&2; exit 1; }
import sys
raise SystemExit(sys.version_info < (3, 12))
PY
    echo "Creating local environment in $VENV"
    "$PYTHON" -m venv "$VENV"
fi

wanted="$(sha256sum "$LOCK" | cut -d' ' -f1)"
if [[ "$(cat "$STAMP" 2>/dev/null || true)" != "$wanted" ]]; then
    echo "Installing pinned dependencies (hash-verified)…"
    "$VENV/bin/python" -m pip install --quiet --require-hashes --only-binary=:all: --no-deps -r "$LOCK"
    printf '%s\n' "$wanted" > "$STAMP"
fi

[[ "${1:-}" == "--prepare-only" ]] && exit 0

export PYTHONPATH="$ROOT/src"
exec "$VENV/bin/python" -s -m yamori "$@"
