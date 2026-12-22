#!/usr/bin/env python3
"""SIGTERM ends a process that used tables normally (exit status 128 + SIGTERM), and the CSV files are built on demand
with `enb csv`."""
import enb
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import os
import re
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

import pandas as pd

PRELUDE = """
import os, sys, signal, time
import enb, enb.tables as tables, enb.tables._storage as ps
CSV = {csv!r}
MARK = CSV + ".exports"
_original = ps.ParquetStore.export_csv
def counting(self, *a, **k):
    with open(MARK, "a") as f:
        f.write("x")
    return _original(self, *a, **k)
ps.ParquetStore.export_csv = counting
class T(tables.Table):
    def column_square(self, index, row):
        return index * index
def run(rows, **kw):
    return T(index="i", csv_support_path=CSV).get_df(target_indices=list(range(rows)), **kw)
"""


@unittest.skipIf(os.name == "nt", "SIGTERM does not end a process with 128 + SIGTERM on Windows: it terminates it")
class TestSigtermAndCsv(unittest.TestCase):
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

    def test_sigterm_exits_normally(self):
        process = self.popen("run(6)\nsys.stdout.write('READY\\n'); sys.stdout.flush()\ntime.sleep(60)")
        self.wait_ready(process)
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=60)
        self.assertEqual(process.returncode, 128 + signal.SIGTERM)

    def test_sigterm_in_the_middle_of_fill_and_get_df(self):
        """SIGTERM while rows are being computed ends the process with 128 + SIGTERM and leaves the stored chunks
        complete."""
        import enb  # pylint: disable=import-outside-toplevel
        for method in ("fill", "get_df"):
            with self.subTest(method=method):
                marker = os.path.join(self.tmp.name, f"started_{method}")
                process = self.popen(f"""
                    class S(tables.Table):
                        def column_slow(self, index, row):
                            open({marker!r}, "a").write("x")
                            time.sleep(0.2)
                            return index
                    S(index="i", csv_support_path=CSV).{method}(target_indices=list(range(60)), chunk_size=2)
                """)
                for _ in range(600):
                    if os.path.exists(marker) or process.poll() is not None:
                        break
                    time.sleep(0.1)
                self.assertTrue(os.path.exists(marker), "the computation did not start")
                process.send_signal(signal.SIGTERM)
                process.communicate(timeout=60)
                self.assertEqual(process.returncode, 128 + signal.SIGTERM)
                store = enb.tables._storage.ParquetStore(os.path.join(self.tmp.name, "T.parquet"), "__atable_index")
                self.assertLess(store.row_count, 60)
                self.assertEqual(store.row_count % 2, 0, "only complete chunks are stored")

    def test_existing_sigterm_handler_is_respected(self):
        code, out, _ = self.run_script("""
            def mine(*a): pass
            signal.signal(signal.SIGTERM, mine)
            run(4)
            print("MINE", signal.getsignal(signal.SIGTERM) is mine)
        """)
        self.assertIn("MINE True", out)

    def test_cli_csv(self):
        code, _, err = self.run_script("T(index='i', csv_support_path=CSV).get_df(target_indices=[5, 3, 1])\nrun(8)")
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(self.csv), "a run does not write the CSV")
        self.assertEqual(self.exports(), 0)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
        for _ in range(2):
            result = subprocess.run([sys.executable, "-m", "enb", "csv", os.path.join(self.tmp.name, "T.parquet")],
                                    capture_output=True, text=True, env=env, cwd=self.tmp.name, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            text = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.stdout).split())
            self.assertRegex(text, r"\[block_\w+\.parquet(, block_\w+\.parquet)*\] -> \S*persistence_T\.csv \(8 rows\)")
            self.assertEqual(sorted(pd.read_csv(self.csv)["i"]), list(range(8)))
            with open(self.csv, "w") as csv_file:
                csv_file.write("stale")  # always created again
        result = subprocess.run([sys.executable, "-m", "enb", "csv", os.path.join(self.tmp.name, "nope")],
                                capture_output=True, text=True, env=env, cwd=self.tmp.name, check=False)
        self.assertEqual(result.returncode, 1)

    def test_cli_csv_writes_what_export_csv_writes(self):
        """`enb csv` does not know the column properties, but its CSV text is that of export_csv(): the NaN values
        of nan_is_valid columns are `nan` (not empty cells), and dict columns are their repr."""
        code, _, err = self.run_script("""
            class N(tables.Table):
                @tables.column_function("v", nan_is_valid=True)
                def set_v(self, index, row):
                    row[_column_name] = float("nan") if index % 2 else index / 3
                @tables.column_function("d", has_dict_values=True)
                def set_d(self, index, row):
                    row[_column_name] = {index: float("nan") if index % 2 else 0.5}
            table = N(index="i", csv_support_path=CSV)
            table.get_df(target_indices=[2, 1, 3, 0])
            table.export_csv()
            os.rename(CSV, CSV + ".expected")
        """)
        self.assertEqual(code, 0, err)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
        result = subprocess.run([sys.executable, "-m", "enb", "csv", os.path.join(self.tmp.name, "T.parquet")],
                                capture_output=True, text=True, env=env, cwd=self.tmp.name, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with open(self.csv + ".expected") as expected, open(self.csv) as built:
            expected_text, built_text = expected.read(), built.read()
        self.assertEqual(built_text, expected_text)
        self.assertIn(",nan,", built_text)
        self.assertEqual(sorted(pd.read_csv(self.csv)["i"]), [0, 1, 2, 3])


if __name__ == "__main__":
    unittest.main()
