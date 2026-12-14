#!/usr/bin/env python3
"""What a column may return: numpy arrays, and values whose type would change after being stored."""
import os
import shutil
import tempfile
import unittest

import numpy as np

import test_all
import enb
from enb.config import options

options.cpu_limit = 2


class TestCellTypes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_cell_types_")
        self.saved = options.persistence_dir
        options.persistence_dir = self.tmp
        enb.tables.forget_failed_rows()

    def tearDown(self):
        options.persistence_dir = self.saved
        enb.tables.forget_failed_rows()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_numpy_array_in_plain_column_is_refused_with_a_clear_message(self):
        class ArrayTable(enb.Table):
            def column_x(self, sample, row):
                return np.arange(3) * sample

        with self.assertRaises(ValueError) as cm:
            ArrayTable(dataset=range(3)).get_df()
        message = str(cm.exception)
        for part in ("ArrayTable", "'x'", "numpy array", "has_iterable_values"):
            self.assertIn(part, message)

    def test_numpy_array_in_declared_column_is_refused_and_says_tolist(self):
        class DeclaredArrayTable(enb.Table):
            @enb.tables.column_function(enb.tables.ColumnProperties("x", has_iterable_values=True))
            def set_x(self, sample, row):
                row["x"] = np.arange(3) * sample

        with self.assertRaises(ValueError) as cm:
            DeclaredArrayTable(dataset=range(3)).get_df()
        for part in ("'x'", "ndarray", "tolist()"):
            self.assertIn(part, str(cm.exception))

    def test_list_in_declared_column_round_trips(self):
        class DeclaredListTable(enb.Table):
            @enb.tables.column_function(enb.tables.ColumnProperties("x", has_iterable_values=True))
            def set_x(self, sample, row):
                row["x"] = (np.arange(3) * sample).tolist()

        first = DeclaredListTable(dataset=range(3)).get_df()
        second = DeclaredListTable(dataset=range(3)).get_df()
        self.assertEqual(list(first["x"]), list(second["x"]))

    def test_int_and_str_in_one_column_fails_the_rows_of_the_other_type(self):
        class MixedTable(enb.Table):
            def column_x(self, sample, row):
                return sample if sample % 4 else str(sample)

        df = MixedTable(dataset=range(4)).get_df()
        self.assertEqual(list(df["x"]), [1, 2, 3])
        failed = enb.tables.failed_rows()
        self.assertEqual([0], [f.index for f in failed])
        for part in ("'x'", "str '0'", "a number"):
            self.assertIn(part, failed[0].reason)

    def test_bool_and_int_in_one_column_fails_the_rows_of_the_other_type(self):
        class BoolIntTable(enb.Table):
            def column_x(self, sample, row):
                return True if sample == 2 else 3

        df = BoolIntTable(dataset=range(4)).get_df()
        self.assertEqual(list(df["x"]), [3, 3, 3])
        self.assertIn("bool True", enb.tables.failed_rows()[0].reason)

    def test_int_and_float_are_the_same_before_and_after_storing(self):
        class NumbersTable(enb.Table):
            def column_x(self, sample, row):
                return 2 if sample % 2 else 2.5

        first = NumbersTable(dataset=range(4)).get_df()
        second = NumbersTable(dataset=range(4)).get_df()
        self.assertEqual(list(first["x"]), list(second["x"]))
        self.assertEqual([type(v) for v in first["x"]], [type(v) for v in second["x"]])

    def test_numpy_and_python_scalars_of_one_type_are_fine(self):
        class ScalarsTable(enb.Table):
            def column_x(self, sample, row):
                return np.int64(sample) if sample % 2 else sample

        first = ScalarsTable(dataset=range(4)).get_df()
        second = ScalarsTable(dataset=range(4)).get_df()
        self.assertEqual(list(first["x"]), list(second["x"]))

    def test_none_in_some_rows_fails_those_rows(self):
        class SomeNoneTable(enb.Table):
            def column_x(self, sample, row):
                return None if sample % 2 else sample

        df = SomeNoneTable(dataset=range(4)).get_df()
        self.assertEqual(list(df["x"]), [0, 2])
        self.assertEqual(sorted(f.index for f in enb.tables.failed_rows()), [1, 3])

    def test_none_in_all_rows_fails_all_rows_and_names_the_column(self):
        class AllNoneTable(enb.Table):
            def column_x(self, sample, row):
                return None

        df = AllNoneTable(dataset=range(3)).get_df()
        self.assertEqual(len(df), 0)
        failed = enb.tables.failed_rows()
        self.assertEqual(len(failed), 3)
        self.assertEqual({f.table for f in failed}, {"AllNoneTable"})
        self.assertTrue(all("'x'" in f.reason for f in failed))
        self.assertEqual(sorted(failed[0].__dataclass_fields__), ["index", "reason", "table"])


if __name__ == '__main__':
    unittest.main()
