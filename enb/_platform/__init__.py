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
import signal
import subprocess
import sys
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
