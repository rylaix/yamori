# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Parsing and decoding of untrusted data in separate, locked-down worker processes.

Everything that comes from the network or from an export file is read by a worker: the JSON
and HTML of post providers, the update check, Telegram exports, and every image. A worker
loads all the code it needs, then gives up the ability to open files, create sockets or
start programs (Landlock and seccomp, where the kernel has them) before it reads any input.
The app only ever sees the worker's replies, and checks each one before using it: posts
against the strict domain models, images as raw pixels whose size must match exactly.
"""

from yamori.isolation.contract import IsolationError, Parser, Reply, TaskFailedError
from yamori.isolation.pool import WorkerPool

__all__ = ["IsolationError", "Parser", "Reply", "TaskFailedError", "WorkerPool"]
