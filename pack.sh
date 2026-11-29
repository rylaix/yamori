#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
# Build a shareable, portable archive: dist/yamori-<version>.tar.gz (+ .sha256).
#
# The archive is built from an explicit ALLOWLIST of source files. Your library (data/),
# Telegram exports (inbox/), virtualenv, caches and logs can never end up in it. The output
# is reproducible: fixed file order, owner and timestamps.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$ROOT"

VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/yamori/__init__.py)"
[[ -n "$VERSION" ]] || { echo "cannot determine version" >&2; exit 1; }
NAME="yamori-$VERSION"
OUT="$ROOT/dist/$NAME.tar.gz"

ALLOWLIST=(
    README.md
    LICENSE
    NOTICE
    BRAND-LICENSE.md
    ROADMAP.md
    SECURITY.md
    packaging
    pyproject.toml
    requirements.lock
    requirements-dev.lock
    run.sh
    run-sandboxed.sh
    pack.sh
    .gitignore
    inbox/README.md
    src
    tests
    docs
)

for entry in "${ALLOWLIST[@]}"; do
    [[ -e "$entry" ]] || { echo "missing: $entry" >&2; exit 1; }
done

mkdir -p "$ROOT/dist"
# Timestamp every file with the release commit's date (or SOURCE_DATE_EPOCH), for reproducible
# output. Local file times would also tell anyone when, and in which time zone, you work.
EPOCH="${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || echo 0)}"

find "${ALLOWLIST[@]}" -type f \
        -not -path '*/__pycache__/*' -not -name '*.pyc' -not -name '.*.swp' -print0 \
    | LC_ALL=C sort -z \
    | tar --create --null --files-from=- \
          --transform "s,^,$NAME/," \
          --owner=0 --group=0 --numeric-owner --mode='u+rwX,go+rX,go-w' \
          --mtime="@$EPOCH" --format=gnu \
    | gzip -n -9 > "$OUT"

(cd "$ROOT/dist" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
echo "Built $OUT ($(du -h "$OUT" | cut -f1))"
cat "$ROOT/dist/$NAME.tar.gz.sha256"
