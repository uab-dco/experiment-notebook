#!/usr/bin/env python3
"""Ctrl-C ends the enb command line with one line, never with a traceback, also while enb is being imported."""
import os
import signal
import subprocess
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_and_interrupt(code: str, delay: float, wait_for_ready: bool = False) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    process = subprocess.Popen([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, cwd=ROOT, preexec_fn=_default_sigint)
    if wait_for_ready:
        process.stdout.readline()  # the code prints a line when it is ready (enb imported)
    time.sleep(delay)
    process.send_signal(signal.SIGINT)
    out, err = process.communicate(timeout=60)
    return subprocess.CompletedProcess(process.args, process.returncode, out, err)


def _default_sigint():
    """In the child: Ctrl-C works as in a terminal even if this process was started in the background of a shell, which
    leaves SIGINT ignored."""
    signal.signal(signal.SIGINT, signal.SIG_DFL)


@unittest.skipIf(os.name == "nt", "a process cannot send Ctrl-C (SIGINT) to another one on Windows")
class TestInterrupt(unittest.TestCase):
    def test_ctrl_c_while_importing_enb_is_one_line(self):
        for delay in (0.3, 0.8, 1.5):  # in different parts of the import
            result = run_and_interrupt("import enb; import time; time.sleep(30)", delay)
            self.assertNotIn("Traceback", result.stderr, result.stderr)
            if result.returncode != 0:  # (a slow machine may interrupt when it is already waiting: also quiet)
                self.assertIn("interrupted", result.stderr)

    def test_ctrl_c_in_the_main_of_the_cli_exits_with_130_and_one_line(self):
        code = ("import sys, enb.__main__ as m\n"
                "def slow(): import time; sys.__stdout__.write('ready\\n'); sys.__stdout__.flush(); time.sleep(30)\n"
                "m._main = slow\nm.main()\n")
        result = run_and_interrupt(code, 0.3, wait_for_ready=True)
        self.assertNotIn("Traceback", result.stderr, result.stderr)
        self.assertEqual(130, result.returncode, result.stderr)
        self.assertIn("interrupted", result.stderr)


if __name__ == "__main__":
    unittest.main()
