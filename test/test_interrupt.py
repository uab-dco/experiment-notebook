#!/usr/bin/env python3
"""Tests for the behavior of enb when it receives Ctrl-C (SIGINT): a single one stops a running table computation
cleanly (see enb/parallel/_interrupt.py). They run small scripts in subprocesses, bounded by timeouts.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import glob
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import uuid

import enb

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__)))

SLOW_TABLE_SCRIPT = textwrap.dedent('''
    import os, sys, time
    import enb
    from enb import tables
    from enb.tools import get_status_output_time

    WORK_DIR = {work_dir!r}
    MARKER = {marker!r}

    class SlowTable(tables.Table):
        @tables.column_function("value", label="value")
        def set_value(self, index, row):
            if {use_tcall!r}:
                get_status_output_time(f"sleep 120; : {{MARKER}}")  # two commands: the shell (with the marker) stays
            else:
                time.sleep({row_seconds!r})
            with open(os.path.join(WORK_DIR, "calls.txt"), "a") as f:
                f.write(f"{{index}}\\n")
            row["value"] = 1

    if __name__ == "__main__":
        table = SlowTable(index="i", csv_support_path=os.path.join(WORK_DIR, "persistence", "SlowTable.csv"))
        df = table.get_df(target_indices=list(range({rows!r})))
        print("FINISHED", len(df))
''')

TIMEOUT = 30


def marker_processes(marker):
    """Return the pids of live processes (not zombies) with the marker in their command line."""
    output = subprocess.run(["ps", "-wweo", "pid,stat,args"], capture_output=True, text=True).stdout
    pids = []
    for line in output.splitlines():
        fields = line.split(None, 2)
        if len(fields) == 3 and marker in fields[2] and not fields[1].startswith("Z") \
                and "ps -wweo" not in fields[2] and str(os.getpid()) != fields[0]:
            pids.append(int(fields[0]))
    return pids


# Windows has no SIGINT to send to a process or its group, nor ps and pgrep
posix_only = unittest.skipIf(os.name == "nt", "sends SIGINT and looks for processes with ps and pgrep: POSIX only")


class TestInterrupt(unittest.TestCase):
    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="enb_test_interrupt_")
        self.tmp_dir = os.path.join(self.work_dir, "tmp")
        os.mkdir(self.tmp_dir)
        self.marker = f"enbinterrupt{uuid.uuid4().hex}"
        self.process = None

    def tearDown(self):
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        if os.name != "nt":
            subprocess.run(["pkill", "-9", "-f", self.marker], check=False)

    def start(self, rows=64, row_seconds=1.0, use_tcall=False):
        script_path = os.path.join(self.work_dir, "script.py")
        with open(script_path, "w") as script_file:
            script_file.write(SLOW_TABLE_SCRIPT.format(
                work_dir=self.work_dir, marker=self.marker, rows=rows,
                row_seconds=row_seconds, use_tcall=use_tcall))
        env = dict(os.environ, PYTHONPATH=ENB_ROOT)
        # A new session, so that SIGINT sent to its process group behaves like the Ctrl-C of a terminal
        self.process = subprocess.Popen(
            [sys.executable, script_path, "--cpu_limit", "4", "--save_period", "1", "--base_tmp_dir", self.tmp_dir],
            env=env, cwd=self.work_dir, start_new_session=True, preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return script_path

    def wait_until_running(self, expected_processes=3):
        """Wait until the pool is busy."""
        deadline = time.time() + TIMEOUT
        while time.time() < deadline:
            if self.process.poll() is not None:
                self.fail(f"The script ended too early: {self.process.communicate()[0]}")
            children = subprocess.run(["pgrep", "-P", str(self.process.pid)],
                                      capture_output=True, text=True).stdout.split()
            if len(children) >= expected_processes:
                time.sleep(1)
                return
            time.sleep(0.1)
        self.fail("The workers did not start")

    def interrupt_and_collect(self, whole_group):
        started = time.time()
        if whole_group:
            os.killpg(self.process.pid, signal.SIGINT)
        else:
            os.kill(self.process.pid, signal.SIGINT)
        try:
            output = self.process.communicate(timeout=TIMEOUT)[0]
        except subprocess.TimeoutExpired:
            self.fail(f"The process did not stop after a single SIGINT in {TIMEOUT}s")
        return output, time.time() - started

    def check_clean_stop(self, output, elapsed):
        self.assertEqual(self.process.returncode, -signal.SIGINT, output)
        self.assertLess(elapsed, 15)
        self.assertNotIn("Traceback", output)
        self.assertNotIn("FINISHED", output)
        self.assertEqual(1, output.count("interrupted"), output)
        self.assertEqual([], marker_processes(self.marker))
        self.assertEqual([], glob.glob(os.path.join(self.work_dir, "persistence", "*.lock*")))
        self.assertEqual([], os.listdir(self.tmp_dir))
        # No process of the session (workers, shells, commands) survives
        survivors = subprocess.run(["ps", "-o", "pid,stat,args", "-g", str(self.process.pid), "--no-headers"],
                                   capture_output=True, text=True).stdout.splitlines()
        self.assertEqual([], [line for line in survivors if " Z" not in line[:14]], survivors)

    @posix_only
    def test_single_sigint_to_the_group_stops_workers(self):
        self.start()
        self.wait_until_running()
        output, elapsed = self.interrupt_and_collect(whole_group=True)
        self.check_clean_stop(output, elapsed)

    @posix_only
    def test_single_sigint_to_main_process_stops_workers(self):
        self.start()
        self.wait_until_running()
        output, elapsed = self.interrupt_and_collect(whole_group=False)
        self.check_clean_stop(output, elapsed)

    @posix_only
    def test_external_commands_are_killed_by_group_sigint(self):
        self.start(use_tcall=True)
        self.wait_until_running(expected_processes=4)
        self.assertTrue(marker_processes(self.marker))
        output, elapsed = self.interrupt_and_collect(whole_group=True)
        self.check_clean_stop(output, elapsed)

    @posix_only
    def test_external_commands_are_killed_by_main_sigint(self):
        # Only the main process is signaled (e.g., `kill -INT <pid>`): the workers must not leave
        # their external commands behind
        self.start(use_tcall=True)
        self.wait_until_running(expected_processes=4)
        self.assertTrue(marker_processes(self.marker))
        output, elapsed = self.interrupt_and_collect(whole_group=False)
        self.check_clean_stop(output, elapsed)

    @posix_only
    def test_rows_checkpointed_before_sigint_are_kept(self):
        calls_path = os.path.join(self.work_dir, "calls.txt")
        rows = 120
        self.start(rows=rows, row_seconds=0.25)
        deadline = time.time() + TIMEOUT
        while time.time() < deadline and not (
                glob.glob(os.path.join(self.work_dir, "persistence", "SlowTable.parquet", "block_*"))):
            time.sleep(0.1)
        self.assertTrue(glob.glob(os.path.join(self.work_dir, "persistence", "SlowTable.parquet", "block_*")),
                        "Nothing was checkpointed")
        output, elapsed = self.interrupt_and_collect(whole_group=True)
        self.check_clean_stop(output, elapsed)
        with open(calls_path) as calls_file:
            first_calls = len(calls_file.read().split())
        os.remove(calls_path)

        # The second run only computes what is missing
        script_path = os.path.join(self.work_dir, "script.py")
        env = dict(os.environ, PYTHONPATH=ENB_ROOT)
        second = subprocess.run([sys.executable, script_path, "--cpu_limit", "4", "--save_period", "1",
                                 "--base_tmp_dir", self.tmp_dir], env=env, cwd=self.work_dir, capture_output=True, text=True, timeout=120)
        self.assertIn(f"FINISHED {rows}", second.stdout + second.stderr)
        with open(calls_path) as calls_file:
            second_calls = len(calls_file.read().split())
        self.assertLess(second_calls, rows)
        self.assertGreaterEqual(first_calls + second_calls, rows)

    def test_pool_workers_ignore_sigint(self):
        @enb.parallel.parallel()
        def sigint_disposition():
            return signal.getsignal(signal.SIGINT) == signal.SIG_IGN

        enb.parallel.init()
        try:
            self.assertTrue(all(enb.parallel.get([sigint_disposition.start() for _ in range(8)])))
        finally:
            enb.parallel.shutdown_pool()

    def test_shutdown_pool_is_idempotent_and_pool_can_be_recreated(self):
        @enb.parallel.parallel()
        def one():
            return 1

        enb.parallel.init()
        self.assertEqual([1], enb.parallel.get([one.start()]))
        enb.parallel.shutdown_pool()
        enb.parallel.shutdown_pool()
        enb.parallel.init()
        self.assertEqual([1], enb.parallel.get([one.start()]))
        enb.parallel.shutdown_pool()


if __name__ == '__main__':
    unittest.main()
