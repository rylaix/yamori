#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
# Run Yamori inside a bubblewrap sandbox. What the sandbox allows is defined in
# packaging/sandbox.bash (shared with the AppImage): this project folder is the only writable
# place, your home folder is invisible, and the network is the only thing shared.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
command -v bwrap >/dev/null || { echo "bubblewrap (bwrap) is not installed" >&2; exit 1; }

# Create the virtualenv and install dependencies first (outside, needs PyPI access only).
"$ROOT/run.sh" --prepare-only

PY_BASE="$("$ROOT/.venv/bin/python" -c 'import sys; print(sys.base_prefix)')"

# shellcheck source=packaging/sandbox.bash
source "$ROOT/packaging/sandbox.bash"
yamori_sandbox_args "$ROOT"
SANDBOX_ARGS+=(--ro-bind "$PY_BASE" "$PY_BASE")
exec bwrap "${SANDBOX_ARGS[@]}" "$ROOT/run.sh" "$@"
