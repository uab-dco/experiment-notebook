#!/usr/bin/env python3
"""What differs between the operating systems, in one place: the rest of enb calls these functions instead of those of
`os` and `signal` that do not exist, or do something else, outside Linux. What each system supports is described in the
"Platforms" section of the documentation.

- :mod:`enb._platform.timing`: how long a command takes, and its memory, where there is no GNU `time`.

It imports nothing of enb, so that any module can use it.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import contextlib
import getpass
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from typing import Any

WINDOWS = os.name == "nt"
MACOS = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")


def user_id() -> str:
    """A text that tells the users of this computer apart, to name their temporary folders: the user id, or on Windows
    the user name."""
    if hasattr(os, "getuid"):
        return str(os.getuid())
    try:
        name = getpass.getuser()
    except Exception:  # pylint: disable=broad-except  # KeyError or OSError, depending on the version of Python
        name = "user"
    return re.sub(r"\W", "_", name)


def owned_by_user(status: os.stat_result) -> bool:
    """True if the file of `status` (see os.stat) belongs to the user. Windows does not tell it this way, and its
    temporary folder is private to each user, so there it is always True."""
    return not hasattr(os, "getuid") or status.st_uid == os.getuid()


def relpath(path: str | os.PathLike, start: str | os.PathLike = os.curdir) -> str:
    """os.path.relpath(), but a path with no relative form (on Windows, one on another drive than `start`) is returned
    absolute instead of raising."""
    try:
        return os.path.relpath(path, start)
    except ValueError:
        if not os.fspath(path):
            raise
        return os.path.abspath(path)


def slashes(path: str) -> str:
    """`path` with '/' between folders, which is how paths are stored (all systems take it). A backslash is part of
    the name of a file outside Windows, where the path is returned as it is."""
    return path.replace(os.sep, "/") if WINDOWS else path


def native(path: str) -> str:
    """The inverse of :func:`slashes`: `path` with the separator of the system, to compare it with other paths."""
    return path.replace("/", os.sep) if WINDOWS else path


def familiar_path(real_path: str) -> str:
    """`real_path` (see os.path.realpath) as the users know it: macOS keeps folders such as /var, /tmp and /home
    elsewhere and links them, and the link is returned."""
    if MACOS:
        for prefix in ("/private", "/System/Volumes/Data"):
            short = real_path.removeprefix(prefix)
            if short != real_path and os.path.realpath(short) == real_path:
                return short
    return real_path


class _NoSwap:
    total = used = free = sin = sout = 0
    percent = 0.0


def swap_memory() -> Any:
    """psutil.swap_memory(), or a swap of size 0 if the system does not tell (on Windows psutil needs the performance
    counters, which may be disabled, and then it raises)."""
    import psutil  # pylint: disable=import-outside-toplevel
    try:
        return psutil.swap_memory()
    except (OSError, RuntimeError):
        return _NoSwap


def pid_alive(pid: int) -> bool:
    """True if there is a process with this id. (`os.kill(pid, 0)` cannot be used on Windows: there it sends Ctrl-C.)"""
    if WINDOWS:
        import psutil  # pylint: disable=import-outside-toplevel
        return psutil.pid_exists(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def kill_now(pid: int) -> None:
    """Kill a process at once (SIGKILL; on Windows, any signal but Ctrl-C and Ctrl-Break ends the process at once)."""
    os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))


#: Byte of a file that :func:`lock_file` locks on Windows, far beyond its contents: locked bytes cannot be read there
_LOCKED_BYTE = 1 << 30


def lock_file(descriptor: int, blocking: bool = True) -> bool:
    """Lock the open file of `descriptor` for this opening of it, until it is closed or the process dies. If another
    holds it, wait for it, or return False if not `blocking`. It does not keep others from reading or writing the file."""
    if not WINDOWS:
        import fcntl  # pylint: disable=import-outside-toplevel
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            return False
        return True
    import msvcrt  # pylint: disable=import-outside-toplevel
    while True:
        position = os.lseek(descriptor, 0, os.SEEK_CUR)
        try:
            os.lseek(descriptor, _LOCKED_BYTE, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            if not blocking:
                return False
        finally:
            os.lseek(descriptor, position, os.SEEK_SET)
        time.sleep(0.01)


def quote(argument: str) -> str:
    """`argument` as one word of a command that goes through the shell (shlex.quote does it for a POSIX shell only)."""
    if not WINDOWS:
        return shlex.quote(argument)
    return '"' + argument.replace('"', '\\"') + '"'


class _TemporaryFile:
    def __init__(self, name: str) -> None:
        self.name = name


@contextlib.contextmanager
def temporary_file(suffix: str = "", dir: str | None = None) -> Iterator[_TemporaryFile]:  # pylint: disable=redefined-builtin
    """Like tempfile.NamedTemporaryFile() for a file that is used by its `name`: it is empty and closed, because Windows
    does not let an open temporary file be opened again. It is removed at the end, unless the block already did."""
    descriptor, name = tempfile.mkstemp(suffix=suffix, dir=dir)
    os.close(descriptor)
    try:
        yield _TemporaryFile(name)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(name)


def new_group_options() -> dict[str, Any]:
    """Options of subprocess.Popen for a command that is to be killed with all the processes that it starts (see
    :func:`kill_group`)."""
    return {} if WINDOWS else dict(start_new_session=True)


def kill_group(pid: int) -> None:
    """Kill a process started with :func:`new_group_options` and all those that it started."""
    if WINDOWS:
        import psutil  # pylint: disable=import-outside-toplevel
        with contextlib.suppress(psutil.Error):
            parent = psutil.Process(pid)
            for process in [*parent.children(recursive=True), parent]:
                with contextlib.suppress(psutil.Error):
                    process.kill()
        return
    with contextlib.suppress(OSError):
        os.killpg(pid, signal.SIGKILL)
