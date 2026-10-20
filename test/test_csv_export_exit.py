#!/usr/bin/env python3
"""The CSV export of the tables happens once, when the process exits (also sys.exit, Ctrl-C and SIGTERM), only if
the table changed, and never in other processes. A hard kill leaves the store intact and the CSV stale."""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

import pandas as pd

import enb.persistence_store as ps

PRELUDE = """
import os, sys, signal, time
import enb, enb.atable as atable, enb.persistence_store as ps
CSV = {csv!r}
MARK = CSV + ".exports"
_original = ps.ParquetStore.export_csv
def counting(self, *a, **k):
    with open(MARK, "a") as f:
        f.write("x")
    return _original(self, *a, **k)
ps.ParquetStore.export_csv = counting
class T(atable.ATable):
    def column_square(self, index, row):
        return index * index
def run(rows, **kw):
    return T(index="i", csv_support_path=CSV).get_df(target_indices=list(range(rows)), **kw)
"""


class TestCsvExportAtExit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.csv = os.path.join(self.tmp.name, "persistence_T.csv")

    def tearDown(self):
        self.tmp.cleanup()

    def popen(self, body):
        code = PRELUDE.format(csv=self.csv) + textwrap.dedent(body)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
        return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=env, cwd=self.tmp.name)

    def run_script(self, body):
        process = self.popen(body)
        out, err = process.communicate(timeout=120)
        return process.returncode, out, err

    @staticmethod
    def wait_ready(process):
        for line in process.stdout:
            if line.strip() == "READY":
                return
        raise AssertionError(process.stderr.read())

    def exports(self):
        mark = self.csv + ".exports"
        return len(open(mark).read()) if os.path.exists(mark) else 0

    def csv_rows(self):
        return len(pd.read_csv(self.csv))

    def test_one_export_for_many_get_df_with_new_tables(self):
        code, out, err = self.run_script("""
            for rows in (4, 8, 12, 12):
                run(rows)
            print("BEFORE", os.path.exists(CSV))
        """)
        self.assertEqual(code, 0, err)
        self.assertIn("BEFORE False", out)
        self.assertEqual(self.exports(), 1)
        self.assertEqual(self.csv_rows(), 12)

    def test_unchanged_table_is_not_exported_again(self):
        self.run_script("run(6)")
        self.assertEqual(self.exports(), 1)
        self.run_script("run(6)")
        self.assertEqual(self.exports(), 1)
        self.run_script("run(9)")
        self.assertEqual(self.exports(), 2)
        self.assertEqual(self.csv_rows(), 9)

    def test_not_with_write_csv_false(self):
        code, _, err = self.run_script("run(6, write_csv=False)")
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(self.csv))
        self.assertEqual(self.exports(), 0)
        code, _, err = self.run_script("enb.config.options.write_csv = False\nrun(6)")
        self.assertFalse(os.path.exists(self.csv))

    def test_sys_exit_and_ctrl_c(self):
        code, _, _ = self.run_script("run(5)\nsys.exit(3)")
        self.assertEqual(code, 3)
        self.assertEqual(self.csv_rows(), 5)
        os.remove(self.csv)
        code, _, _ = self.run_script("run(7)\nraise KeyboardInterrupt")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.csv_rows(), 7)

    def test_sigterm_exits_normally_and_exports(self):
        process = self.popen("run(6)\nsys.stdout.write('READY\\n'); sys.stdout.flush()\ntime.sleep(60)")
        self.wait_ready(process)
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=60)
        self.assertEqual(process.returncode, 128 + signal.SIGTERM)
        self.assertEqual(self.csv_rows(), 6)

    def test_existing_sigterm_handler_is_respected(self):
        code, out, _ = self.run_script("""
            def mine(*a): pass
            signal.signal(signal.SIGTERM, mine)
            run(4)
            print("MINE", signal.getsignal(signal.SIGTERM) is mine)
        """)
        self.assertIn("MINE True", out)

    def test_hard_kill_leaves_the_store_intact_and_the_csv_stale(self):
        self.run_script("run(4)")
        self.assertEqual(self.csv_rows(), 4)
        process = self.popen("run(10)\nsys.stdout.write('READY\\n'); sys.stdout.flush()\nos.kill(os.getpid(), signal.SIGKILL)")
        _, err = process.communicate(timeout=60)
        self.assertEqual(process.returncode, -signal.SIGKILL, err)
        self.assertEqual(self.csv_rows(), 4, "stale")
        folder = os.path.join(self.tmp.name, "T.parquet")
        store = ps.ParquetStore(folder, "__atable_index")
        self.assertEqual(store.row_count, 10, "intact")
        # The next run that touches the table exports it, even if it has nothing to compute
        code, _, err = self.run_script("run(10)")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.csv_rows(), 10, "fresh")

    def test_cli_export_csv(self):
        self.run_script("run(8, write_csv=False)")
        self.assertFalse(os.path.exists(self.csv))
        folder = os.path.join(self.tmp.name, "T.parquet")
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
        result = subprocess.run([sys.executable, "-m", "enb", "export-csv", folder], capture_output=True, text=True,
                                env=env, cwd=self.tmp.name, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.csv_rows(), 8)
        result = subprocess.run([sys.executable, "-m", "enb", "export-csv", self.csv], capture_output=True, text=True,
                                env=env, cwd=self.tmp.name, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = subprocess.run([sys.executable, "-m", "enb", "export-csv", os.path.join(self.tmp.name, "nope")],
                                capture_output=True, text=True, env=env, cwd=self.tmp.name, check=False)
        self.assertEqual(result.returncode, 1)


class TestOnlyTheMainProcessExports(unittest.TestCase):
    def test_other_pid_does_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            import enb.atable as atable  # pylint: disable=import-outside-toplevel

            class T(atable.ATable):
                def column_a(self, index, row):
                    return index

            csv = os.path.join(tmp, "persistence_T.csv")
            ps._csv_exports.clear()  # pylint: disable=protected-access
            T(index="i", csv_support_path=csv).get_df(target_indices=[1, 2])
            ps.export_registered_csvs(owner_pid=os.getpid() + 1)   # as a forked worker would run the exit hook
            self.assertFalse(os.path.exists(csv))
            ps.export_registered_csvs(owner_pid=os.getpid())
            self.assertTrue(os.path.exists(csv))

    def test_workers_never_register_or_export(self):
        """Tables computed in the pool workers (which get a copy of the table) leave no CSV behind."""
        with tempfile.TemporaryDirectory() as tmp:
            import enb.atable as atable  # pylint: disable=import-outside-toplevel
            import copy  # pylint: disable=import-outside-toplevel

            class T(atable.ATable):
                def column_a(self, index, row):
                    return index

            csv = os.path.join(tmp, "persistence_T.csv")
            ps._csv_exports.clear()  # pylint: disable=protected-access
            table = T(index="i", csv_support_path=csv)
            copy.deepcopy(table)
            self.assertEqual(ps._csv_exports, {})  # pylint: disable=protected-access
            table._was_get_df_called = True  # pylint: disable=protected-access


if __name__ == "__main__":
    unittest.main()
