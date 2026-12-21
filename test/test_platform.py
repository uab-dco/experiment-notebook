#!/usr/bin/env python3
"""Unit tests for enb._platform: what differs between the operating systems. They run on all of them."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from test_all import options  # pylint: disable=unused-import

import enb
from enb import _platform
from enb._platform import timing

PYTHON = f'"{sys.executable}"'


class TestPlatform(unittest.TestCase):
    def test_processes_and_files_of_the_user(self):
        self.assertTrue(_platform.user_id())
        self.assertTrue(_platform.pid_alive(os.getpid()))
        with tempfile.TemporaryDirectory() as folder:
            self.assertTrue(_platform.owned_by_user(os.stat(folder)))
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        self.assertFalse(_platform.pid_alive(process.pid))

    def test_asking_if_a_process_is_alive_does_not_disturb_it(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                   **_platform.new_group_options())
        try:
            for _ in range(3):
                self.assertTrue(_platform.pid_alive(process.pid))
            time.sleep(0.5)
            self.assertIsNone(process.poll())
        finally:
            _platform.kill_group(process.pid)
            process.wait(10)

    def test_swap_is_zero_if_the_system_does_not_tell(self):
        with mock.patch("psutil.swap_memory", side_effect=RuntimeError("no performance counters")):
            self.assertEqual((0, 0), (_platform.swap_memory().total, _platform.swap_memory().free))


class TestMeasuredRun(unittest.TestCase):
    """The measurement used where there is no GNU time."""

    def test_status_and_output(self):
        result = timing.run(f'{PYTHON} -c "print(12345)"')
        self.assertEqual((0, b"12345"), (result.status, result.output.strip()))
        self.assertEqual(3, timing.run(f'{PYTHON} -c "raise SystemExit(3)"').status)

    def test_the_cpu_time_counts_what_is_computed_not_what_is_waited(self):
        # One line each: Windows' shell ends a command at its first line break
        computing = timing.run(f'{PYTHON} -c "sum(range(3 * 10 ** 7))"')
        waiting = timing.run(f'{PYTHON} -c "import time; time.sleep(1.5)"')
        self.assertEqual((0, 0), (computing.status, waiting.status))
        if computing.cpu_seconds is not None:  # else the system does not account it, and enb takes the wall time
            self.assertGreater(computing.cpu_seconds, 0.1)
            self.assertGreater(computing.cpu_seconds, waiting.cpu_seconds)

    def test_a_command_that_takes_too_long_is_killed(self):
        started = time.time()
        with self.assertRaises(subprocess.TimeoutExpired):
            timing.run(f'{PYTHON} -c "import time; time.sleep(30)"', timeout=1)
        self.assertLess(time.time() - started, 20)

    def test_the_running_commands_are_told(self):
        running = []
        timing.run(f'{PYTHON} -c "pass"', on_start=running.append, on_end=running.remove)
        self.assertEqual([], running)

    def test_enb_tools_measures_without_the_time_command(self):
        with mock.patch.object(_platform, "MACOS", True), mock.patch("os.path.isfile", return_value=False):
            status, output, seconds, peak_kb = enb.tools.get_status_output_time_memory(
                f'{PYTHON} -c "x = bytearray(2 * 10**7); print(len(x))"', wall=False)
        self.assertEqual((0, "20000000"), (status, output))
        self.assertGreater(seconds, 0)
        if not _platform.WINDOWS:
            self.assertGreater(peak_kb, 10000)


if __name__ == "__main__":
    unittest.main()
