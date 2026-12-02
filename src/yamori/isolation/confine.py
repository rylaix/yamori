# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Lock down the current process before it reads untrusted input. Linux only.

Three independent layers, each applied when the system supports it:

* resource limits: no core dumps, no writing to files, a cap on memory;
* Landlock: no access of any kind to the filesystem, no TCP, no signals or abstract
  sockets outside the process;
* seccomp: the system calls that open, create, change or delete files, create sockets,
  start programs, or reach into other processes fail with EPERM.

None of this can be undone by the process itself, and it is inherited by every thread.
"""

from __future__ import annotations

import ctypes
import errno
import platform
import resource
import struct
import sys
from typing import Final

_PR_SET_NO_NEW_PRIVS: Final = 38
_PR_SET_SECCOMP: Final = 22
_SECCOMP_MODE_FILTER: Final = 2

_MEMORY_LIMIT: Final = 2 << 30

# -- Landlock ------------------------------------------------------------------------------

_SYS_LANDLOCK_CREATE_RULESET: Final = 444  # the same number on every architecture
_SYS_LANDLOCK_RESTRICT_SELF: Final = 446
_LANDLOCK_CREATE_RULESET_VERSION: Final = 1
_FS_ACCESS_BY_ABI: Final = {1: (1 << 13) - 1, 2: (1 << 14) - 1, 3: (1 << 15) - 1, 5: (1 << 16) - 1}
_NET_BIND_CONNECT_TCP: Final = 0b11
_SCOPE_ABSTRACT_UNIX_SOCKET_AND_SIGNAL: Final = 0b11


class _RulesetAttr(ctypes.Structure):
    _fields_ = (
        ("handled_access_fs", ctypes.c_uint64),
        ("handled_access_net", ctypes.c_uint64),
        ("scoped", ctypes.c_uint64),
    )


# -- seccomp -------------------------------------------------------------------------------

_AUDIT_ARCH: Final = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}
_X32_SYSCALL_BIT: Final = 0x40000000
_BPF_LD_W_ABS: Final = 0x20
_BPF_JEQ_K: Final = 0x15
_BPF_JGE_K: Final = 0x35
_BPF_RET_K: Final = 0x06
_SECCOMP_RET_KILL_PROCESS: Final = 0x80000000
_SECCOMP_RET_ERRNO: Final = 0x00050000
_SECCOMP_RET_ALLOW: Final = 0x7FFF0000

# Denied system calls by name, then their numbers per architecture. aarch64 has only the
# *at variants of the path calls.
_DENIED: Final = {
    # files: open, create, change, delete
    "open": (2, None), "creat": (85, None), "openat": (257, 56), "openat2": (437, 437),
    "open_by_handle_at": (304, 265), "name_to_handle_at": (303, 264),
    "truncate": (76, 45), "rename": (82, None), "renameat": (264, 38), "renameat2": (316, 276),
    "mkdir": (83, None), "mkdirat": (258, 34), "rmdir": (84, None), "unlink": (87, None),
    "unlinkat": (263, 35), "link": (86, None), "linkat": (265, 37), "symlink": (88, None),
    "symlinkat": (266, 36), "mknod": (133, None), "mknodat": (259, 33), "chmod": (90, None),
    "fchmodat": (268, 53), "fchmodat2": (452, 452), "chown": (92, None), "lchown": (94, None),
    "fchownat": (260, 54), "utime": (132, None), "utimes": (235, None),
    "futimesat": (261, None), "utimensat": (280, 88), "setxattr": (188, 5),
    "lsetxattr": (189, 6), "removexattr": (197, 14), "lremovexattr": (198, 15),
    "mount": (165, 40), "umount2": (166, 39), "pivot_root": (155, 41), "chroot": (161, 51),
    "open_tree": (428, 428), "move_mount": (429, 429), "fsopen": (430, 430),
    "fsconfig": (431, 431), "fsmount": (432, 432), "fspick": (433, 433),
    # network
    "socket": (41, 198), "socketpair": (53, 199), "connect": (42, 203), "bind": (49, 200),
    "listen": (50, 201), "accept": (43, 202), "accept4": (288, 242),
    # other programs and processes
    "execve": (59, 221), "execveat": (322, 281), "ptrace": (101, 117),
    "process_vm_readv": (310, 270), "process_vm_writev": (311, 271),
    "pidfd_open": (434, 434), "pidfd_getfd": (438, 438),
    # kernel interfaces a parser never needs
    "io_uring_setup": (425, 425), "io_uring_enter": (426, 426),
    "io_uring_register": (427, 427), "unshare": (272, 97), "setns": (308, 268),
    "bpf": (321, 280), "userfaultfd": (323, 282), "perf_event_open": (298, 241),
    "add_key": (248, 217), "request_key": (249, 218), "keyctl": (250, 219),
}  # fmt: skip


class _SockFilter(ctypes.Structure):
    _fields_ = (
        ("code", ctypes.c_uint16),
        ("jt", ctypes.c_uint8),
        ("jf", ctypes.c_uint8),
        ("k", ctypes.c_uint32),
    )


class _SockFprog(ctypes.Structure):
    _fields_ = (("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter)))


def confine() -> tuple[str, ...]:
    """Apply every layer this system supports; return the names of those now in force."""
    applied = ["resource limits"]
    _limit_resources()
    if not sys.platform.startswith("linux"):
        return tuple(applied)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, ctypes.c_ulong(1), 0, 0, 0) != 0:
        return tuple(applied)  # neither Landlock nor seccomp can be used without it
    abi = _landlock(libc)
    if abi:
        applied.append(f"Landlock ABI {abi}")
    if _seccomp(libc):
        applied.append("seccomp")
    return tuple(applied)


def _limit_resources() -> None:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    _, hard = resource.getrlimit(resource.RLIMIT_DATA)
    limit = _MEMORY_LIMIT if hard == resource.RLIM_INFINITY else min(hard, _MEMORY_LIMIT)
    resource.setrlimit(resource.RLIMIT_DATA, (limit, limit))


def _landlock(libc: ctypes.CDLL) -> int:
    abi = int(
        libc.syscall(
            ctypes.c_long(_SYS_LANDLOCK_CREATE_RULESET),
            None,
            ctypes.c_size_t(0),
            ctypes.c_uint32(_LANDLOCK_CREATE_RULESET_VERSION),
        )
    )
    if abi < 1:
        return 0  # not built into the kernel, or not enabled at boot
    attr = _RulesetAttr(
        handled_access_fs=_FS_ACCESS_BY_ABI[max(v for v in _FS_ACCESS_BY_ABI if v <= abi)],
        handled_access_net=_NET_BIND_CONNECT_TCP if abi >= 4 else 0,
        scoped=_SCOPE_ABSTRACT_UNIX_SOCKET_AND_SIGNAL if abi >= 6 else 0,
    )
    size = 8 if abi < 4 else 16 if abi < 6 else 24
    # Every handled access with no rule granting it is denied everywhere.
    ruleset = int(
        libc.syscall(
            ctypes.c_long(_SYS_LANDLOCK_CREATE_RULESET),
            ctypes.byref(attr),
            ctypes.c_size_t(size),
            ctypes.c_uint32(0),
        )
    )
    if ruleset < 0:
        return 0
    try:
        status = libc.syscall(
            ctypes.c_long(_SYS_LANDLOCK_RESTRICT_SELF), ctypes.c_int(ruleset), ctypes.c_uint32(0)
        )
    finally:
        libc.close(ruleset)
    return abi if status == 0 else 0


def _seccomp(libc: ctypes.CDLL) -> bool:
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(
        platform.machine().lower(), platform.machine().lower()
    )
    arch = _AUDIT_ARCH.get(machine)
    if arch is None or struct.calcsize("P") != 8:
        return False  # numbers are only known for 64-bit x86 and ARM
    column = 0 if machine == "x86_64" else 1
    denied = sorted({n for numbers in _DENIED.values() if (n := numbers[column]) is not None})
    deny = _SECCOMP_RET_ERRNO | errno.EPERM

    program = [
        _SockFilter(_BPF_LD_W_ABS, 0, 0, 4),  # seccomp_data.arch
        _SockFilter(_BPF_JEQ_K, 1, 0, arch),
        _SockFilter(_BPF_RET_K, 0, 0, _SECCOMP_RET_KILL_PROCESS),  # another ABI: never ours
        _SockFilter(_BPF_LD_W_ABS, 0, 0, 0),  # seccomp_data.nr
    ]
    if machine == "x86_64":  # x32 system calls carry the same numbers with a high bit set
        program += [
            _SockFilter(_BPF_JGE_K, 0, 1, _X32_SYSCALL_BIT),
            _SockFilter(_BPF_RET_K, 0, 0, deny),
        ]
    for number in denied:
        program += [_SockFilter(_BPF_JEQ_K, 0, 1, number), _SockFilter(_BPF_RET_K, 0, 0, deny)]
    program.append(_SockFilter(_BPF_RET_K, 0, 0, _SECCOMP_RET_ALLOW))

    filters = (_SockFilter * len(program))(*program)
    fprog = _SockFprog(len(program), filters)
    status = libc.prctl(_PR_SET_SECCOMP, ctypes.c_ulong(_SECCOMP_MODE_FILTER), ctypes.byref(fprog))
    return bool(status == 0)
