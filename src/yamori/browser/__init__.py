# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The Pinterest window: Pinterest's own site in a separate, sandboxed browser process.

It lets people browse their feed and boards, and sign in, without Yamori ever seeing their
password or session. The window only tells Yamori which pins to save. Nothing in this
package except `policy` and `bridge` may be imported by the main app: QtWebEngine is only
ever loaded in the browser process.
"""
