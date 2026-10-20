#!/usr/bin/env python3
"""Tests for the (prototype, opt-in) persistence database: get_df must return the same DataFrames
and write the same CSV files with and without it, and the database must follow the CSV files.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/03/01"

import csv
import io
import os
import random
import shutil
import tempfile
import unittest

import numpy as np
import pandas as pd

import enb
import enb.atable as atable
from enb import persistence_db
from enb.persistence_db import ColumnState, PersistenceDB
from helpers_persistence_db import Obj

VOLATILE = ("row_created", "row_updated")


class MixedTable(atable.ATable):
    def column_sq(self, index, row):
        return index * index

    def column_s(self, index, row):
        return f"s,{index}\n\"q\""

    def column_f(self, index, row):
        return index / 7

    def column_b(self, index, row):
        return index % 2 == 0

    def column_mixed(self, index, row):
        return "" if index % 3 == 0 else index

    def column_maybe_bool(self, index, row):
        return "" if index % 4 == 0 else index % 2 == 1

    def column_big(self, index, row):
        return 2 ** 62 + index

    @atable.column_function(atable.ColumnProperties("lst", has_iterable_values=True),
                            atable.ColumnProperties("dct", has_dict_values=True),
                            atable.ColumnProperties("obj", has_object_values=True))
    def set_complex(self, index, row):
        row["lst"] = [index, index + 1.5]
        row["dct"] = {"a": index}
        row["obj"] = Obj(index)


class LaterColumnTable(MixedTable):
    def column_later(self, index, row):
        return 2 * row["sq"]


class MultiIndexTable(atable.ATable):
    def column_total(self, index, row):
        return index[0] + len(index[1])


def csv_fields(path):
    """Rows of a CSV file as lists of raw field strings, without the volatile columns."""
    with open(path, newline="") as csv_file:
        rows = list(csv.reader(csv_file))
    keep = [i for i, c in enumerate(rows[0]) if c not in VOLATILE]
    return [[r[i] for i in keep] for r in rows]


def assert_same_df(test, a, b):
    columns = [c for c in a.columns if c not in VOLATILE]
    test.assertEqual(list(a.columns), list(b.columns))
    pd.testing.assert_frame_equal(a[columns], b[columns], check_exact=True)


class DBTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.old_db_dir = persistence_db.db_dir
        persistence_db.db_dir = os.path.join(self.tmp_dir, "db")
        atable._persistence_dbs.clear()

    def tearDown(self):
        for db in atable._persistence_dbs.values():
            db.close()
        atable._persistence_dbs.clear()
        persistence_db.db_dir = self.old_db_dir
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def path(self, name):
        return os.path.join(self.tmp_dir, name)

    def table(self, cls, name, use_db, index="i"):
        table = cls(index=index, csv_support_path=self.path(name))
        table.use_persistence_db = use_db
        return table

    def db_of(self, name):
        return atable._persistence_dbs[os.path.realpath(self.path(name))]


class TestColumnState(unittest.TestCase):
    """Parsing a subset of rows with the forced dtypes gives the same result as parsing the whole file."""

    FIELDS = ["1", "-7", "2.5", "1e3", "inf", "", "nan", "None", "True", "False", "true", "abc",
              "\"1,2\"", "0", "123456789012", "-0.0", "18446744073709551615",
              "3e2293939291e1e1be76879e845d1808ea99f7de532b2875e2e2f8d26106c1bb", "1E5", ".5", "5.", "+3", "1_0", " 7"]

    def test_hex_digest_columns_do_not_crash_pandas(self):
        """pandas 2.3 segfaults in pd.to_numeric on strings like this sha256 digest: it must not be used.
        Run in a subprocess so that a crash is reported as a failure of this test only."""
        import subprocess
        import sys
        code = ("import pandas as pd\n"
                "from enb.persistence_db import ColumnState\n"
                "s = pd.Series(['3e2293939291e1e1be76879e845d1808ea99f7de532b2875e2e2f8d26106c1bb', None, 'ab'],"
                " dtype=object)\n"
                "assert ColumnState.from_series(s) == ColumnState.OBJECT\n")
        result = subprocess.run([sys.executable, "-c", code], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode()[-500:])

    def test_random_columns(self):
        rng = random.Random(1)
        for trial in range(400):
            alphabet = rng.sample(self.FIELDS, rng.randint(1, 4))
            n = rng.randint(1, 12)
            values = [rng.choice(alphabet) for _ in range(n)]
            header = "loc,v\n"
            records = [f"r{i},{v}\n" for i, v in enumerate(values)]
            full = pd.read_csv(io.StringIO(header + "".join(records)), low_memory=False)
            # States joined over random parts
            cut = sorted(rng.sample(range(n + 1), min(2, n + 1)))
            parts = [records[:cut[0]], records[cut[0]:cut[-1]], records[cut[-1]:]]
            state = None
            for part in parts:
                if part:
                    df = pd.read_csv(io.StringIO(header + "".join(part)), low_memory=False)
                    state = ColumnState.join(state, ColumnState.from_series(df["v"]))
            if state == ColumnState.UNSUPPORTED:
                # Conservative: subsets are then not used
                continue
            self.assertEqual(state, ColumnState.join(None, ColumnState.from_series(full["v"])),
                             (values, full["v"].dtype))
            subset = sorted(rng.sample(range(n), rng.randint(0, n)))
            forced = ColumnState.forced_dtype(state)
            sub = pd.read_csv(io.StringIO(header + "".join(records[i] for i in subset)), low_memory=False,
                              dtype={"v": forced} if forced is not None else None)
            if state == ColumnState.BOOL_NA and sub["v"].dtype != object:
                sub["v"] = sub["v"].astype(object)
            expected = full.iloc[subset].reset_index(drop=True)
            self.assertEqual(sub["v"].dtype, expected["v"].dtype, (values, subset, state))
            self.assertEqual([repr(v) for v in sub["v"]], [repr(v) for v in expected["v"]], (values, subset))
            self.assertEqual([type(v) for v in sub["v"]], [type(v) for v in expected["v"]], (values, subset))


class TestRecords(unittest.TestCase):
    def test_split_records_and_locs(self):
        df = pd.DataFrame({"a": ["x\ny", 'q"z', "plain", " sep"], "b": [1, 2, 3, 4]},
                          index=["(1,)", "('a, b', 'c\"d')", "(3,)", "(4,)"])
        text = df.to_csv(None, header=False)
        records = list(persistence_db.split_records(persistence_db.text_lines(text)))
        self.assertEqual(len(records), 4)
        self.assertEqual([persistence_db.record_loc(r) for r in records], list(df.index))
        self.assertEqual("".join(records), text)
        # An incomplete last record is not returned
        self.assertEqual(len(list(persistence_db.split_records(persistence_db.text_lines(text[:-3])))), 3)

    def test_to_csv_string_matches_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            df = pd.DataFrame({"a": [1.5, np.nan], "b": ["x\ny", None]}, index=["(1,)", "(2,)"])
            path = os.path.join(tmp_dir, "f.csv")
            df.to_csv(path)
            df.to_csv(path, mode="a", header=False)
            with open(path, newline="") as f:
                self.assertEqual(f.read(), df.to_csv(None) + df.to_csv(None, header=False))


class TestEquivalence(DBTestCase):
    """The same sequence of get_df calls with and without the database."""

    def run_steps(self, use_db, name, chunk_size):
        results = []
        t = self.table(MixedTable, name, use_db)
        steps = [(list(range(10)), {}), (list(range(5, 25)), {}), (list(range(5, 25)), {}),
                 ([3, 4, 30], {}), ([3, 4, 5], {"overwrite": True}), (list(range(40)), {"fill": False}),
                 (list(range(40)), {}), ([1, 2], {})]
        for idx, kw in steps:
            results.append(t.get_df(target_indices=idx, chunk_size=chunk_size, **kw))
            results.append(csv_fields(self.path(name)))
        t2 = self.table(LaterColumnTable, name, use_db)
        for idx in ([1, 2, 3], list(range(8)), list(range(50))):
            results.append(t2.get_df(target_indices=idx, chunk_size=chunk_size))
            results.append(csv_fields(self.path(name)))
        return results

    def test_atable_sequence(self):
        for chunk_size in (None, 1, 3):
            a = self.run_steps(False, f"plain_{chunk_size}.csv", chunk_size)
            b = self.run_steps(True, f"db_{chunk_size}.csv", chunk_size)
            self.assertEqual(len(a), len(b))
            for i, (x, y) in enumerate(zip(a, b)):
                if isinstance(x, pd.DataFrame):
                    assert_same_df(self, x, y)
                else:
                    self.assertEqual(x, y, f"CSV differs at step {i // 2}, chunk_size={chunk_size}")

    def test_subset_reads_are_used(self):
        t = self.table(MixedTable, "big.csv", True)
        t.get_df(target_indices=list(range(100)))
        reads = []
        original = PersistenceDB.read_frame

        def counting_read_frame(db, locs=None):
            reads.append(None if locs is None else len(locs))
            return original(db, locs)

        PersistenceDB.read_frame = counting_read_frame
        try:
            df_db = t.get_df(target_indices=list(range(95, 110)), chunk_size=5)
        finally:
            PersistenceDB.read_frame = original
        self.assertTrue(reads and all(r is not None and r <= 15 for r in reads), reads)
        plain = self.table(MixedTable, "big_plain.csv", False)
        plain.get_df(target_indices=list(range(100)))
        assert_same_df(self, df_db, plain.get_df(target_indices=list(range(95, 110)), chunk_size=5))
        self.assertEqual(csv_fields(self.path("big.csv")), csv_fields(self.path("big_plain.csv")))

    def test_multiindex(self):
        idx1 = [(i, "x" * i) for i in range(6)]
        idx2 = [(i, "x" * i) for i in range(3, 12)]
        for use_db in (False, True):
            t = self.table(MultiIndexTable, f"m_{use_db}.csv", use_db, index=["a", "b"])
            t.get_df(target_indices=idx1)
            t.get_df(target_indices=idx2, chunk_size=2)
        self.assertEqual(csv_fields(self.path("m_False.csv")), csv_fields(self.path("m_True.csv")))
        assert_same_df(self, self.table(MultiIndexTable, "m_True.csv", True, ["a", "b"]).get_df(target_indices=idx2[:3]),
                       self.table(MultiIndexTable, "m_False.csv", False, ["a", "b"]).get_df(target_indices=idx2[:3]))


class TestCSVFollowing(DBTestCase):
    def twin_calls(self, name, calls, use_db_steps):
        """Run the same calls on two copies of a CSV file: without the database and with it
        (for the steps in use_db_steps). Compare results and CSV files after every step."""
        for step, call in enumerate(calls):
            results = []
            for copy_name, use_db in ((f"plain_{name}", False), (f"db_{name}", step in use_db_steps)):
                results.append(call(copy_name, use_db))
                results.append(csv_fields(self.path(copy_name)))
            if isinstance(results[0], pd.DataFrame):
                assert_same_df(self, results[0], results[2])
            self.assertEqual(results[1], results[3], f"CSV differs after step {step}")

    def test_old_csv_is_imported(self):
        def get(idx):
            return lambda copy_name, use_db: self.table(MixedTable, copy_name, use_db).get_df(target_indices=idx)

        self.twin_calls("old.csv", [get(list(range(30))), get(list(range(5))), get(list(range(28, 40)))],
                        use_db_steps={1, 2})
        self.assertEqual(self.db_of("db_old.csv").row_count(), 40)

    def test_external_changes_and_deletion(self):
        def get(idx, chunk_size=None):
            return lambda copy_name, use_db: self.table(MixedTable, copy_name, use_db).get_df(
                target_indices=idx, chunk_size=chunk_size)

        def truncate(copy_name, use_db):
            lines = open(self.path(copy_name), newline="").read().split("\n")
            with open(self.path(copy_name), "w", newline="") as f:
                f.write("\n".join(lines[:11]) + "\n")

        def delete_db(copy_name, use_db):
            if use_db:
                self.db_of(copy_name).delete()

        calls = [get(list(range(20))),
                 get(list(range(20, 30))),  # appended by code that does not use the database
                 get(list(range(25, 28)), 2),
                 truncate,  # rows removed by hand: the database is rebuilt
                 get(list(range(3))),
                 delete_db,
                 get(list(range(4)), 1)]
        self.twin_calls("ext.csv", calls, use_db_steps={0, 2, 4, 5, 6})

    def test_write_csv_false(self):
        # The same calls, always with write_csv=True
        plain = self.table(MixedTable, "p.csv", False)
        plain.get_df(target_indices=list(range(10)))
        plain.get_df(target_indices=list(range(25)))
        plain.get_df(target_indices=list(range(25)), fill=False)
        plain_later = self.table(LaterColumnTable, "p.csv", False)
        plain_later.get_df(target_indices=list(range(30)))
        expected_df = plain_later.get_df(target_indices=list(range(30)))

        t = self.table(MixedTable, "w.csv", False)
        t.get_df(target_indices=list(range(10)))
        before = open(self.path("w.csv"), "rb").read()
        df = t.get_df(target_indices=list(range(25)), write_csv=False)
        self.assertEqual(before, open(self.path("w.csv"), "rb").read())
        self.assertEqual(len(df), 25)
        # Pending rows are visible to the next calls, even without the database enabled for the table
        df = t.get_df(target_indices=list(range(25)), write_csv=False, fill=False)
        self.assertEqual(len(df.dropna(subset=["sq"])), 25)
        later = self.table(LaterColumnTable, "w.csv", False)
        later.get_df(target_indices=list(range(30)), write_csv=False)
        self.assertEqual(before, open(self.path("w.csv"), "rb").read())
        # Written by the next call with write_csv=True
        df = later.get_df(target_indices=list(range(30)))
        self.assertEqual(csv_fields(self.path("w.csv")), csv_fields(self.path("p.csv")))
        assert_same_df(self, df, expected_df)

    def test_pending_rows_conflict(self):
        t = self.table(MixedTable, "c.csv", False)
        t.get_df(target_indices=list(range(5)))
        t.get_df(target_indices=list(range(8)), write_csv=False)
        with open(self.path("c.csv"), "a") as f:
            f.write("\"(100,)\",100\n")
        with self.assertRaises(persistence_db.PendingRowsConflictError):
            t.get_df(target_indices=list(range(8)), write_csv=False)

    def test_truncated_csv(self):
        for use_db in (False, True):
            t = self.table(MixedTable, f"t_{use_db}.csv", use_db)
            t.get_df(target_indices=list(range(12)))
            data = open(self.path(f"t_{use_db}.csv"), "rb").read()
            with open(self.path(f"t_{use_db}.csv"), "wb") as f:
                f.write(data[:-5])
            t.get_df(target_indices=list(range(15)), chunk_size=4)
        self.assertEqual(csv_fields(self.path("t_False.csv")), csv_fields(self.path("t_True.csv")))

    def test_database_is_not_corrupting_on_garbage(self):
        t = self.table(MixedTable, "g.csv", True)
        t.get_df(target_indices=list(range(5)))
        db_path = self.db_of("g.csv").db_path
        self.db_of("g.csv").close()
        atable._persistence_dbs.clear()
        with open(db_path, "wb") as f:
            f.write(b"not a database" * 100)
        df = t.get_df(target_indices=list(range(6)))
        self.assertEqual(len(df), 6)


if __name__ == '__main__':
    unittest.main()
