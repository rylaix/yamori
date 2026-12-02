# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Helpers for build.sh that only read and write files; nothing downloaded is ever executed.

appimage.py offset FILE                  where an AppImage's squashfs image starts
appimage.py update-info FILE TEXT        write the update information into .upd_info
appimage.py filter-lock LOCK OUT NAME... a copy of a hashed lockfile without NAME...
appimage.py prune SITE_PACKAGES [--pinterest]
                                         drop the parts of PySide6 that Yamori never loads;
                                         --pinterest keeps QtWebEngine for the Pinterest window
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
from collections import deque
from pathlib import Path
from typing import Final

# Qt modules Yamori imports, and the plugin folders Qt may load at runtime for them.
KEEP_MODULES: Final = frozenset(
    {"QtCore", "QtGui", "QtWidgets", "QtSvg", "QtMultimedia", "QtMultimediaWidgets"}
)
KEEP_PLUGINS: Final = frozenset(
    {
        "egldeviceintegrations",
        "generic",
        "iconengines",
        "imageformats",
        "multimedia",
        "platforminputcontexts",
        "platforms",
        "platformthemes",
        "wayland-decoration-client",
        "wayland-graphics-integration-client",
        "wayland-shell-integration",
        "xcbglintegrations",
    }
)
DROP_QT_DIRS: Final = ("qml", "translations", "resources", "libexec", "metatypes")
# The Pinterest window: QtWebEngine with its helper process, its resource packs and the
# Chromium locales it needs to show pages.
WEBENGINE_MODULES: Final = frozenset({"QtWebEngineCore", "QtWebEngineWidgets"})
WEBENGINE_QT_DIRS: Final = ("resources", "libexec")
WEBENGINE_LOCALES: Final = "qtwebengine_locales"
WEBENGINE_HELPER: Final = "QtWebEngineProcess"
DROP_PYSIDE_DIRS: Final = ("doc", "glue", "include", "typesystems", "scripts", "examples")
_DT_NEEDED: Final = 1
_SHT_DYNAMIC: Final = 6


class ElfError(ValueError):
    pass


def _header(data: bytes) -> tuple[int, int, int, int]:
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ElfError("not a 64-bit little-endian ELF file")
    shoff = struct.unpack_from("<Q", data, 0x28)[0]
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 0x3A)
    return shoff, shentsize, shnum, shstrndx


def _sections(data: bytes) -> list[tuple[str, int, int, int, int]]:
    """(name, type, offset, size, link) for every section header."""
    shoff, shentsize, shnum, shstrndx = _header(data)
    raw = []
    for index in range(shnum):
        base = shoff + index * shentsize
        name, kind = struct.unpack_from("<II", data, base)
        offset, size = struct.unpack_from("<QQ", data, base + 0x18)
        link = struct.unpack_from("<I", data, base + 0x28)[0]
        raw.append((name, kind, offset, size, link))
    names_offset = raw[shstrndx][2]

    def name_at(position: int) -> str:
        end = data.index(b"\0", names_offset + position)
        return data[names_offset + position : end].decode()

    return [(name_at(n), kind, offset, size, link) for n, kind, offset, size, link in raw]


def squashfs_offset(path: Path) -> int:
    """The runtime is an ELF file; the filesystem image starts right after its section table."""
    shoff, shentsize, shnum, _ = _header(path.read_bytes()[:64])
    return shoff + shentsize * shnum


def write_update_info(path: Path, text: str) -> None:
    data = bytearray(path.read_bytes())
    for name, _, offset, size, _ in _sections(bytes(data)):
        if name == ".upd_info":
            encoded = text.encode()
            if len(encoded) >= size:
                raise ElfError(f"update information longer than {size - 1} bytes")
            data[offset : offset + size] = encoded.ljust(size, b"\0")
            path.write_bytes(data)
            return
    raise ElfError("the runtime has no .upd_info section")


def needed_libraries(path: Path) -> list[str]:
    data = path.read_bytes()
    sections = _sections(data)
    result = []
    for _, kind, offset, size, link in sections:
        if kind != _SHT_DYNAMIC:
            continue
        strings = sections[link][2]
        for entry in range(offset, offset + size, 16):
            tag, value = struct.unpack_from("<qQ", data, entry)
            if tag == 0:
                break
            if tag == _DT_NEEDED:
                end = data.index(b"\0", strings + value)
                result.append(data[strings + value : end].decode())
    return result


def filter_lock(source: Path, target: Path, drop: set[str]) -> None:
    """Copy a pip-compile style lockfile, leaving out whole requirement blocks."""
    kept: list[str] = []
    skipping = False
    for line in source.read_text(encoding="utf-8").splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            name = line.split("==", 1)[0].strip().lower()
            skipping = name in drop
        if not skipping:
            kept.append(line)
    target.write_text("\n".join(kept) + "\n", encoding="utf-8")


def _is_elf(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(4) == b"\x7fELF"
    except OSError:
        return False


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _unwanted(child: Path, modules: set[str]) -> bool:
    module = child.name.split(".", 1)[0]
    if module.startswith("Qt") and child.suffix in {".so", ".pyi"}:
        return module not in modules
    if child.name in DROP_PYSIDE_DIRS:
        return True
    # designer, linguist, qmlls and the other developer tools
    if not child.is_file() or ".so" in child.name:
        return False
    return os.access(child, os.X_OK) and _is_elf(child)


def _closure(roots: list[Path], by_name: dict[str, Path]) -> set[Path]:
    needed: set[Path] = set()
    queue = deque(p.resolve() for p in roots)
    while queue:
        library = queue.popleft()
        if library in needed:
            continue
        needed.add(library)
        for name in needed_libraries(library):
            if name in by_name:
                queue.append(by_name[name].resolve())
    return needed


def prune(site: Path, *, webengine: bool = False) -> None:
    pyside = site / "PySide6"
    qt = pyside / "Qt"
    for name in DROP_QT_DIRS:
        if webengine and name in WEBENGINE_QT_DIRS:
            continue
        if webengine and name == "translations":
            for child in (qt / name).iterdir():
                if child.name != WEBENGINE_LOCALES:
                    _remove(child)
            continue
        _remove(qt / name)
    for plugin_dir in (qt / "plugins").iterdir():
        if plugin_dir.name not in KEEP_PLUGINS:
            _remove(plugin_dir)

    by_name: dict[str, Path] = {}
    for directory in (qt / "lib", pyside, site / "shiboken6"):
        for candidate in directory.glob("*.so*"):
            by_name.setdefault(candidate.name, candidate)
    bindings = {p.name.split(".", 1)[0]: p for p in pyside.glob("Qt*.abi3.so")}
    base = [p for p in pyside.glob("lib*.so*") if p.is_file()]
    base += [p for p in (site / "shiboken6").glob("*.so*") if p.is_file()]
    base += [p for p in (qt / "plugins").rglob("*.so") if p.is_file()]
    if webengine:
        # libexec also holds Qt's developer tools (rcc, uic, qmlcachegen and so on).
        for child in (qt / "libexec").iterdir():
            if child.name != WEBENGINE_HELPER:
                _remove(child)
        base.append(qt / "libexec" / WEBENGINE_HELPER)

    # A binding module imports the bindings of every Qt library it links against, so keep the
    # binding of each Qt library that ends up needed, until nothing new is pulled in.
    modules = set(KEEP_MODULES) | (WEBENGINE_MODULES if webengine else set())
    while True:
        needed = _closure(base + [bindings[m] for m in modules if m in bindings], by_name)
        names = {p.name for p in needed} | {n for n, p in by_name.items() if p.resolve() in needed}
        linked = {m for m in bindings if f"libQt6{m.removeprefix('Qt')}.so.6" in names}
        if linked <= modules:
            break
        modules |= linked

    for child in pyside.iterdir():
        if _unwanted(child, modules):
            _remove(child)
    removed = 0
    for library in (qt / "lib").glob("*.so*"):
        if library.resolve() not in needed:
            removed += 1
            library.unlink()
    print(
        f"pruned PySide6: {len(modules)} bindings, {len(needed)} libraries kept, {removed} removed"
    )


def main(argv: list[str]) -> int:
    match argv:
        case ["offset", path]:
            print(squashfs_offset(Path(path)))
        case ["update-info", path, text]:
            write_update_info(Path(path), text)
        case ["filter-lock", source, target, *names]:
            filter_lock(Path(source), Path(target), {n.lower() for n in names})
        case ["prune", site]:
            prune(Path(site))
        case ["prune", site, "--pinterest"]:
            prune(Path(site), webengine=True)
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
