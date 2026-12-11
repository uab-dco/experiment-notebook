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
import signal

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
    own_group = os.name == "posix"
    process = subprocess.Popen(invocation, shell=True, stdout=subprocess.PIPE, start_new_session=own_group)
    if own_group:
        _running_groups.add(process.pid)
    try:
        try:
            output, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as ex:
            _kill_group(process, signal.SIGKILL)
            ex.output, _ = process.communicate()
            raise
        except BaseException:
            _kill_group(process, signal.SIGKILL)
            process.wait()
            raise
    finally:
        _running_groups.discard(process.pid)
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, invocation, output=output)
    return output


def _kill_group(process: subprocess.Popen, sig: int) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, sig)
        else:
            process.kill()
    except OSError:
        pass


def kill_running_calls() -> None:
    """Kill (SIGKILL) all the process groups of the calls being run by this process. It is meant to be
    called from signal handlers and shutdown code, and it is safe to call at any time."""
    for pgid in list(_running_groups):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (OSError, AttributeError):
            pass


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

    if os.path.isfile(time_command):
        invocation = f"{time_command} -f 'u%U@s%S@m%M' {invocation} 2>&1"
        memory_available = True
    else:
        invocation = f"{invocation}"
        wall = True
        memory_available = False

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
