#!/usr/bin/env python3
"""Tests for ColumnProperties(nan_is_valid=True): NaN is a computed value in the columns that declare it."""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import math
import os
import tempfile
import unittest

import numpy as np
import pandas as pd

import enb
from enb.config import options

def log_path():
    """In a folder taken from the options, which the workers also see on Windows (unlike globals of this module)."""
    return os.path.join(options.base_tmp_dir, "calls.log")


def log_call(name, index):
    with open(log_path(), "a") as log_file:
        log_file.write(f"{name} {index}\n")


class NanTable(enb.Table):
    def column_plain(self, index, row):
        log_call("plain", index)
        return float("nan") if index % 2 else float(index)

    @enb.tables.column_function("valid", nan_is_valid=True)
    def set_valid(self, index, row):
        log_call("valid", index)
        row["valid"] = float("nan") if index % 2 else float(index)


class NanTableWithExtra(NanTable):
    @enb.tables.column_function("late", nan_is_valid=True)
    def set_late(self, index, row):
        log_call("late", index)
        row["late"] = float("nan")


class NanCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = os.path.realpath(self._tmp.name)
        self.csv = os.path.join(self.tmp, "persistence_NanTable.csv")
        self._old = (options.cpu_limit, options.base_tmp_dir)
        options.cpu_limit = 2
        options.base_tmp_dir = self.tmp

    def tearDown(self):
        options.cpu_limit, options.base_tmp_dir = self._old
        self._tmp.cleanup()

    def calls(self, name):
        if not os.path.exists(log_path()):
            return 0
        with open(log_path()) as log_file:
            return sum(1 for line in log_file if line.startswith(name + " "))

    def get(self, table_class=NanTable, n=6):
        return table_class(index="i", csv_support_path=self.csv).get_df(target_indices=list(range(n)))


class TestNanIsValid(NanCase):
    def test_nan_is_a_computed_value(self):
        df = self.get()
        self.assertEqual(self.calls("valid"), 6)
        self.assertEqual(df["valid"].dtype, np.float64)
        self.assertEqual([math.isnan(v) for v in df["valid"]], [False, True] * 3)
        self.assertEqual(list(df["valid"].iloc[::2]), [0.0, 2.0, 4.0])
        # Second run: nothing is computed again for the nan_is_valid column, the regular one is (as before)
        df2 = self.get()
        self.assertEqual(self.calls("valid"), 6)
        self.assertEqual(self.calls("plain"), 6 + 3)
        pd.testing.assert_series_equal(df["valid"], df2["valid"].sort_index())

    def test_round_trip_parquet_and_dtype_of_loaded_df(self):
        self.get()
        table = NanTable(index="i", csv_support_path=self.csv)
        loaded = table.load_saved_df()
        self.assertEqual(loaded["valid"].dtype, np.float64)
        self.assertEqual(int(loaded["valid"].isna().sum()), 3)
        self.assertEqual(self.get().shape[0], 6)
        self.assertEqual(self.calls("valid"), 6)

    def test_new_column_and_new_rows_are_still_computed(self):
        self.get(NanTable, n=4)
        df = self.get(NanTableWithExtra, n=6)
        # the new column is missing for the old rows, and NaN is valid afterwards
        self.assertEqual(self.calls("late"), 6)
        self.assertEqual(self.calls("valid"), 6)
        self.assertTrue(df["late"].isna().all())
        self.get(NanTableWithExtra, n=6)
        self.assertEqual(self.calls("late"), 6)

    def test_csv_export_and_import_round_trip(self):
        df = self.get()
        table = NanTable(index="i", csv_support_path=self.csv)
        self.assertTrue(table.export_csv(force=True))
        text = pd.read_csv(self.csv, dtype=str, keep_default_na=False)
        self.assertEqual(text["valid"].tolist(), ["0.0", "nan", "2.0", "nan", "4.0", "nan"])
        # Importing the CSV in a fresh persistence keeps the NaN values as computed
        table.remove_persistence()
        pd.DataFrame({"__atable_index": text["__atable_index"]}).to_csv(os.path.join(self.tmp, "x.csv"))
        text.to_csv(self.csv, index=False)
        self.assertFalse(os.path.isdir(table.persistence_folder))
        df2 = self.get()
        self.assertEqual(self.calls("valid"), 6)
        pd.testing.assert_series_equal(df["valid"], df2["valid"].reindex(df.index))

    def test_csv_empty_cell_is_missing(self):
        self.get()
        table = NanTable(index="i", csv_support_path=self.csv)
        table.export_csv(force=True)
        text = pd.read_csv(self.csv, dtype=str, keep_default_na=False)
        text.loc[1, "valid"] = ""
        text.to_csv(self.csv, index=False)
        table.remove_persistence()
        text.to_csv(self.csv, index=False)
        df = self.get().sort_index()
        self.assertEqual(self.calls("valid"), 7)
        self.assertEqual([math.isnan(v) for v in df["valid"]], [False, True] * 3)


class TestDefaultUnchanged(NanCase):
    def test_flag_defaults_to_false(self):
        self.assertFalse(NanTable.column_to_properties["plain"].nan_is_valid)
        self.assertTrue(NanTable.column_to_properties["valid"].nan_is_valid)

    def test_regular_nan_columns_are_computed_again(self):
        self.get()
        self.get()
        self.get()
        self.assertEqual(self.calls("plain"), 6 + 3 + 3)


class TestStoreLevel(unittest.TestCase):
    def test_nan_columns_in_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = enb.tables._storage.ParquetStore(os.path.join(tmp, "s"), "k")
            frame = pd.DataFrame(index=pd.Index(["w", "x", "y", "z"], name="k"))
            frame["a"] = pd.Series([1.0, np.nan, None, 4.0], index=frame.index, dtype=object)
            frame["b"] = pd.Series([np.nan, np.nan, None, None], index=frame.index, dtype=object)
            store.commit(["a", "b"], appends=frame, nan_columns=["a", "b"])
            got = store.read_all(nan_columns=["a", "b"])
            self.assertEqual([v is None for v in got["a"]], [False, False, True, False])
            self.assertEqual([isinstance(v, float) and math.isnan(v) for v in got["a"]], [False, True, False, False])
            self.assertEqual([v is None for v in got["b"]], [False, False, True, True])
            self.assertEqual(store.nulls["a"], 1)
            self.assertEqual(store.nulls["b"], 2)
            self.assertEqual(list(store.read_rows(["y", "x"], nan_columns=["a"])["a"].map(lambda v: v is None)), [True, False])
            # Without the flag, NaN and None are both empty cells
            frame2 = frame.copy()
            store2 = enb.tables._storage.ParquetStore(os.path.join(tmp, "s2"), "k")
            store2.commit(["a", "b"], appends=frame2)
            self.assertEqual(store2.read_all()["a"].isna().tolist(), [False, True, True, False])


if __name__ == '__main__':
    unittest.main()
