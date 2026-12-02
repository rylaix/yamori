#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
# Build dist/Yamori-<version>-x86_64.AppImage, and its .zsync delta file when zsyncmake is
# installed. With --pinterest, build dist/Yamori-<version>-x86_64-pinterest.AppImage instead:
# the same app plus QtWebEngine for the Pinterest window, about 195 MB larger. Each edition
# updates only to its own kind; the default name stays the same as in earlier releases.
#
# Nothing downloaded is executed while building. The Python runtime and the AppImage runtime
# come from pinned URLs and are checked against SHA-256 hashes. The Python image is unpacked
# with the system's unsquashfs, dependencies are installed from requirements.lock (hash-checked,
# wheels only, by the host's pip), and the AppImage is assembled with the system's mksquashfs.
# Every file is stamped with the commit date, so the same commit gives the same AppImage.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$ROOT"

PYTHON_URL="https://github.com/niess/python-appimage/releases/download/python3.13/python3.13.17-cp313-cp313-manylinux2014_x86_64.AppImage"
PYTHON_SHA256="79b23d803d18bc6c9bca94accfa4022541dc1dfad064dceaa92ad20776ab3cb4"
RUNTIME_URL="https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64"
RUNTIME_SHA256="2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"
PYTHON_VERSION="3.13"
HOST_PYTHON="${HOST_PYTHON:-python3}"

EDITION=""
case "${1:-}" in
    "") ;;
    --pinterest) EDITION="-pinterest" ;;
    *) echo "usage: $0 [--pinterest]" >&2; exit 2 ;;
esac
UPDATE_INFO="gh-releases-zsync|rylaix|yamori|latest|Yamori-*-x86_64$EDITION.AppImage.zsync"

for tool in curl sha256sum unsquashfs mksquashfs "$HOST_PYTHON"; do
    command -v "$tool" >/dev/null || { echo "missing build tool: $tool" >&2; exit 1; }
done

VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/yamori/__init__.py)"
[[ -n "$VERSION" ]] || { echo "cannot determine version" >&2; exit 1; }
EPOCH="${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || echo 0)}"
CACHE="$ROOT/.cache/appimage"
WORK="$CACHE/build"
APPDIR="$WORK/AppDir"
NAME="Yamori-$VERSION-x86_64$EDITION.AppImage"
OUT="$ROOT/dist/$NAME"
HELPER=(env PYTHONDONTWRITEBYTECODE=1 "$HOST_PYTHON" -I "$ROOT/packaging/appimage/appimage.py")

fetch() {  # URL SHA256 DESTINATION: download once, then always verify
    local url="$1" sha="$2" destination="$3"
    if [[ ! -f "$destination" ]]; then
        curl --fail --location --silent --show-error --proto '=https' --tlsv1.2 \
            --output "$destination.part" "$url"
        mv "$destination.part" "$destination"
    fi
    echo "$sha  $destination" | sha256sum --check --quiet - || {
        echo "checksum mismatch for $url" >&2
        rm -f "$destination"
        exit 1
    }
}

mkdir -p "$CACHE" "$ROOT/dist"
fetch "$PYTHON_URL" "$PYTHON_SHA256" "$CACHE/python.AppImage"
fetch "$RUNTIME_URL" "$RUNTIME_SHA256" "$CACHE/runtime-x86_64"

echo "Unpacking Python $PYTHON_VERSION"
rm -rf "$WORK"
mkdir -p "$WORK"
offset="$("${HELPER[@]}" offset "$CACHE/python.AppImage")"
unsquashfs -quiet -no-progress -no-xattrs -offset "$offset" -dest "$APPDIR" "$CACHE/python.AppImage" >/dev/null
PREFIX="opt/python$PYTHON_VERSION"
PYTHON_REL="$PREFIX/bin/python$PYTHON_VERSION"
[[ -e "$APPDIR/$PYTHON_REL" ]] || { echo "unexpected Python image layout" >&2; exit 1; }
STDLIB="$APPDIR/$PREFIX/lib/python$PYTHON_VERSION"
SITE="$STDLIB/site-packages"

# The Python image's own launcher and desktop files, and the parts of the standard library a
# Qt app never uses (tests, Tk, IDLE).
rm -rf "$APPDIR/AppRun" "$APPDIR"/*.desktop "$APPDIR"/*.png "$APPDIR/.DirIcon" \
    "$APPDIR/usr/share/metainfo" "$APPDIR/usr/share/tcltk" \
    "$STDLIB"/{test,idlelib,turtledemo,tkinter,ensurepip} "$STDLIB"/lib-dynload/_tkinter*

echo "Installing dependencies from requirements.lock"
if [[ -n "$EDITION" ]]; then
    "${HELPER[@]}" filter-lock requirements.lock "$WORK/runtime.lock" pyside6 pyside6-pdf
else
    "${HELPER[@]}" filter-lock requirements.lock "$WORK/runtime.lock" pyside6 pyside6-webengine pyside6-pdf
fi
platforms=()
for tag in manylinux2014 manylinux_2_17 manylinux_2_28 manylinux_2_31 manylinux_2_34 manylinux_2_35 manylinux_2_39; do
    platforms+=(--platform "${tag}_x86_64")
done
PIP_CONFIG_FILE=/dev/null PIP_DISABLE_PIP_VERSION_CHECK=1 "$HOST_PYTHON" -m pip install --quiet \
    --no-deps --require-hashes --only-binary=:all: --no-compile --upgrade \
    --target "$SITE" --python-version "$PYTHON_VERSION" --implementation cp \
    --abi "cp${PYTHON_VERSION/./}" --abi abi3 --abi none "${platforms[@]}" \
    --requirement "$WORK/runtime.lock"
if [[ -n "$EDITION" ]]; then
    "${HELPER[@]}" prune "$SITE" --pinterest
else
    "${HELPER[@]}" prune "$SITE"
fi

echo "Adding Yamori $VERSION"
mkdir -p "$APPDIR/opt/yamori" "$APPDIR/usr/share/doc/yamori" \
    "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -r src/yamori "$APPDIR/opt/yamori/"
find "$APPDIR/opt/yamori" -name __pycache__ -prune -exec rm -rf {} +
cp packaging/sandbox.bash "$APPDIR/opt/yamori/"
cp LICENSE NOTICE BRAND-LICENSE.md README.md "$APPDIR/usr/share/doc/yamori/"
sed "s|@PYTHON@|$PYTHON_REL|" packaging/appimage/AppRun > "$APPDIR/AppRun"
chmod 755 "$APPDIR/AppRun"
{ cat packaging/appimage/yamori.desktop; echo "X-AppImage-Version=$VERSION"; } > "$APPDIR/yamori.desktop"
cp "$APPDIR/yamori.desktop" "$APPDIR/usr/share/applications/yamori.desktop"
cp docs/branding/icon-256.png "$APPDIR/yamori.png"
cp docs/branding/icon-256.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/yamori.png"
ln -s yamori.png "$APPDIR/.DirIcon"

echo "Packing"
env -u SOURCE_DATE_EPOCH mksquashfs "$APPDIR" "$WORK/image.squashfs" -quiet -no-progress \
    -noappend -all-root -no-xattrs -comp zstd -Xcompression-level 19 -b 1M \
    -mkfs-time "$EPOCH" -all-time "$EPOCH"
cp "$CACHE/runtime-x86_64" "$WORK/runtime"
"${HELPER[@]}" update-info "$WORK/runtime" "$UPDATE_INFO"
cat "$WORK/runtime" "$WORK/image.squashfs" > "$OUT.part"
chmod 755 "$OUT.part"
touch --date "@$EPOCH" "$OUT.part"
mv "$OUT.part" "$OUT"

if command -v zsyncmake >/dev/null; then
    (cd "$ROOT/dist" && zsyncmake -u "$NAME" -o "$NAME.zsync" "$NAME" >/dev/null)
else
    echo "zsyncmake is not installed: no .zsync delta file this time"
fi
echo "Built $OUT ($(du -h "$OUT" | cut -f1))"
sha256sum "$OUT"
