#!/usr/bin/env python3
"""Run a command and measure its CPU time and peak memory without GNU `time`: with a job object on Windows, and with
`os.wait4` elsewhere (macOS has no GNU time unless `gtime` is installed).

The CPU time is the user plus system time of the command and of all the processes that it starts. The peak memory is that
of its largest process: the resident memory, or on Windows the committed memory.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import subprocess
import threading

from . import MACOS, WINDOWS, kill_group, new_group_options


class Result:
    """What a measured command did. The CPU time and the peak memory are None if the system does not tell them."""

    def __init__(self, status: int, output: bytes, cpu_seconds: float | None, peak_kb: int | None) -> None:
        self.status, self.output, self.cpu_seconds, self.peak_kb = status, output, cpu_seconds, peak_kb


def run(invocation: str, timeout: float | None = None, on_start=None, on_end=None) -> Result:
    """Run `invocation` in the shell, capturing its standard output, and measure it. On timeout it is killed, with the
    processes that it started, and subprocess.TimeoutExpired is raised with what it wrote. `on_start` and `on_end` are
    called with the id of its process, so that a caller can keep track of the commands that are running."""
    measure = _run_windows if WINDOWS else _run_wait4
    return measure(invocation, timeout, on_start or (lambda pid: None), on_end or (lambda pid: None))


class _Deadline:
    """Kill the group of a process if it is still running after `timeout` seconds."""

    def __init__(self, pid: int, timeout: float | None) -> None:
        self.expired = False
        self._timer = None
        if timeout:
            self._timer = threading.Timer(timeout, self._expire, (pid,))
            self._timer.daemon = True
            self._timer.start()

    def _expire(self, pid: int) -> None:
        self.expired = True
        kill_group(pid)

    def cancel(self) -> None:
        if self._timer is not None:
            self._timer.cancel()


def _run_wait4(invocation: str, timeout: float | None, on_start, on_end) -> Result:
    import os  # pylint: disable=import-outside-toplevel
    # pylint: disable=consider-using-with
    process = subprocess.Popen(invocation, shell=True, stdout=subprocess.PIPE, **new_group_options())
    on_start(process.pid)
    deadline = _Deadline(process.pid, timeout)
    try:
        try:
            output = process.stdout.read()
            _, status, usage = os.wait4(process.pid, 0)
        except BaseException:
            kill_group(process.pid)
            process.wait()
            raise
    finally:
        deadline.cancel()
        on_end(process.pid)
        process.stdout.close()
    process.returncode = os.waitstatus_to_exitcode(status)  # it was waited for here, not by Popen
    if deadline.expired:
        raise subprocess.TimeoutExpired(invocation, timeout, output=output)
    peak = usage.ru_maxrss // 1024 if MACOS else usage.ru_maxrss  # macOS gives bytes, Linux KiB
    return Result(process.returncode, output, usage.ru_utime + usage.ru_stime, peak)


def _run_windows(invocation: str, timeout: float | None, on_start, on_end) -> Result:
    # pylint: disable=import-outside-toplevel,invalid-name,too-few-public-methods,protected-access
    import ctypes
    from ctypes import wintypes

    class BasicAccounting(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                    ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                    ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                    ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]

    class BasicLimit(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class ExtendedLimit(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimit), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    ACCOUNTING, EXTENDED, KILL_ON_JOB_CLOSE, CREATE_SUSPENDED = 1, 9, 0x2000, 0x4
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                 ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]

    def check(ok):
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())

    job = kernel.CreateJobObjectW(None, None)
    check(job)
    try:
        limits = ExtendedLimit()
        limits.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE  # nothing that the command starts outlives it
        check(kernel.SetInformationJobObject(job, EXTENDED, ctypes.byref(limits), ctypes.sizeof(limits)))
        # Suspended until it is in the job, so that all that it starts is in the job too
        process = subprocess.Popen(invocation, shell=True, stdout=subprocess.PIPE,  # pylint: disable=consider-using-with
                                   creationflags=CREATE_SUSPENDED)
        try:
            handle = int(process._handle)
            check(kernel.AssignProcessToJobObject(job, handle))
            ntdll.NtResumeProcess(handle)
            on_start(process.pid)
            try:
                output, _ = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as ex:
                kill_group(process.pid)
                ex.output, _ = process.communicate()
                raise
        except BaseException:
            kill_group(process.pid)
            process.wait()
            raise
        finally:
            on_end(process.pid)
        accounting, limits = BasicAccounting(), ExtendedLimit()
        check(kernel.QueryInformationJobObject(job, ACCOUNTING, ctypes.byref(accounting), ctypes.sizeof(accounting), None))
        check(kernel.QueryInformationJobObject(job, EXTENDED, ctypes.byref(limits), ctypes.sizeof(limits), None))
    finally:
        kernel.CloseHandle(job)
    cpu_seconds = (accounting.TotalUserTime + accounting.TotalKernelTime) / 1e7  # in units of 100 ns
    peak_kb = limits.PeakProcessMemoryUsed // 1024 or None
    if not cpu_seconds and peak_kb is None:
        cpu_seconds = None  # nothing was accounted (e.g., under Wine): the caller takes the wall time
    return Result(process.returncode, output, cpu_seconds, peak_kb)
