# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Entry point: `python -m yamori`."""

from __future__ import annotations

import sys

from yamori.bootstrap import bootstrap


def main() -> int:
    # Confinement must happen before Qt is imported: Qt, fontconfig and Mesa read their
    # per-user locations from the environment exactly once, at load time.
    context = bootstrap()

    from yamori.app import run  # deliberately late import, see above

    return run(context, sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
