#!/usr/bin/env python3
"""Timed calls to subprocess, so that real execution times can be obtained.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2020/05/23"

import os
import subprocess
import re
import time
import platform

from enb import _platform
from enb._platform import timing
from enb.config import options
from enb._console.log import logger
from enb._misc import (get_all_subclasses, class_to_fqn, get_defining_class_name, get_node_ip,
                       get_node_name)

class InvocationError(Exception):
    """Raised when an invocation fails.
    """
    pass


# Process groups of the calls currently running in this process (see kill_running_calls)
_running_groups = set()


def _check_output_group(invocation: str, timeout: float | None = None) -> bytes:
    """Same as subprocess.check_output(invocation, shell=True, timeout=timeout), but on POSIX the call
    runs in its own process group, which is killed as a whole when the call times out or is interrupted
    (e.g., by Ctrl-C or by kill_running_calls). Otherwise, only the shell would be killed and the actual
    command (e.g., an external codec) would be left running.
    """
    # pylint: disable=consider-using-with
    process = subprocess.Popen(invocation, shell=True, stdout=subprocess.PIPE, **_platform.new_group_options())
    _running_groups.add(process.pid)
    try:
        try:
            output, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as ex:
            _platform.kill_group(process.pid)
            ex.output, _ = process.communicate()
            raise
        except BaseException:
            _platform.kill_group(process.pid)
            process.wait()
            raise
    finally:
        _running_groups.discard(process.pid)
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, invocation, output=output)
    return output


def kill_running_calls() -> None:
    """Kill all the process groups of the calls being run by this process. It is meant to be
    called from signal handlers and shutdown code, and it is safe to call at any time."""
    for pgid in list(_running_groups):
        _platform.kill_group(pgid)


def get_status_output_time_memory(invocation: str, expected_status_value: int | None = 0, wall: bool | None = None,
                                  timeout: float | None = None) -> tuple[int, str, float, int | None]:
    """Run invocation, and return its status, output, and total (wall or
    user+system) time in seconds.

    :param expected_status_value: if not None, status must be equal to this
      value or an InvocationError is raised.
    :param wall: if True, execution wall time is returned. If False,
      user+system CPU time is returned. (both in seconds). If None, the value
      of enb.config.options.report_wall_time is used.
    :param timeout: if not None and not 0, an exception is raised if the
      execution exceeds this value

    :return: status, output, time, used_memory_kb
    """
    timeout = None if timeout == 0 else timeout

    if wall is None:
        wall = options.report_wall_time

    if "darwin" in platform.system().lower():
        time_command = "/usr/local/bin/gtime"
    else:
        time_command = "/usr/bin/time"

    if not _platform.WINDOWS and os.path.isfile(time_command):
        invocation = f"{time_command} -f 'u%U@s%S@m%M' {invocation} 2>&1"
        memory_available = True
    else:
        memory_available = False
        if _platform.WINDOWS or _platform.MACOS:
            return _measure_without_time_command(invocation, expected_status_value, wall, timeout)
        wall = True

    wall_time_before = time.time()
    try:
        output = _check_output_group(invocation, timeout=timeout).decode("utf-8")
        status = 0
    except subprocess.CalledProcessError as ex:
        output = ex.output
        status = ex.returncode
    except subprocess.TimeoutExpired as ex:
        output = ex.output if ex.output is not None and ex.output != "None" \
            else f"Timeout exceeded ({timeout})"
        status = -1
    try:
        output = output.decode("utf-8")
    except Exception as ex:
        if not isinstance(output, str):
            logger.debug(f"Error decoding output ({type(output)}) to utf-8:\n"
                         f"{repr(ex)}")
    wall_time_after = time.time()

    output_lines = output.splitlines()
    output = "\n".join(output_lines[:-1]
                       if not wall and len(output_lines) > 1 else output_lines)

    if expected_status_value is not None and status != expected_status_value:
        raise InvocationError(
            f"status={status} != {expected_status_value}.\nInput=[{invocation}].\nOutput=[{output}]")

    measured_memory_kb = None
    if memory_available:
        try:
            m = re.fullmatch(r"u(\d+\.\d+)@s(\d+\.\d+)@m(\d+)", output_lines[-1])
        except IndexError:
            m = None
        if m is not None:
            measured_time = float(m.group(1)) + float(m.group(2))
            measured_memory_kb = int(m.group(3))
        else:
            raise InvocationError(f"Output {output_lines} did not contain "
                                  f"a valid time signature")
    if wall:
        measured_time = wall_time_after - wall_time_before

    return status, output, measured_time, measured_memory_kb


def _measure_without_time_command(invocation: str, expected_status_value: int | None, wall: bool,
                                  timeout: float | None) -> tuple[int, str, float, int | None]:
    """get_status_output_time_memory where there is no GNU time (Windows, and macOS without gtime), measured with
    :mod:`enb._platform.timing`."""
    before = time.time()
    try:
        result = timing.run(invocation if _platform.WINDOWS else f"{invocation} 2>&1", timeout=timeout,
                            on_start=_running_groups.add, on_end=_running_groups.discard)
        status, output, cpu_seconds, peak_kb = result.status, result.output, result.cpu_seconds, result.peak_kb
    except subprocess.TimeoutExpired as ex:
        status, output, cpu_seconds, peak_kb = -1, ex.output or f"Timeout exceeded ({timeout})", None, None
    wall_seconds = time.time() - before
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")
    output = "\n".join(output.splitlines())
    if expected_status_value is not None and status != expected_status_value:
        raise InvocationError(
            f"status={status} != {expected_status_value}.\nInput=[{invocation}].\nOutput=[{output}]")
    return status, output, wall_seconds if wall or cpu_seconds is None else cpu_seconds, peak_kb


def get_status_output_time(invocation: str, expected_status_value: int | None = 0, wall: bool | None = None,
                           timeout: float | None = None) -> tuple[int, str, float]:
    """Run invocation, and return its status, output, and total (wall or
    user+system) time in seconds.

    :param expected_status_value: if not None, status must be equal to this
      value or an InvocationError is raised.
    :param wall: if True, execution wall time is returned. If False,
      user+system CPU time is returned. (both in seconds). If None, the value
      of enb.config.options.report_wall_time is used.
    :param timeout: if not None and not 0, an exception is raised if the
      execution exceeds this value

    :return: status, output, time
    """
    return get_status_output_time_memory(
        invocation=invocation, expected_status_value=expected_status_value,
        wall=wall,timeout=timeout)[:3]
