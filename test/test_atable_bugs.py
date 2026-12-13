#!/usr/bin/env python3
"""Regression tests for bugs found in enb.tables.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import dataclasses
import os
import shutil
import tempfile
import unittest

import numpy as np
import pandas as pd

import enb
from enb.config import options


class QuietErrors:
    """Context manager that hides the expected column error logs."""

    def __enter__(self):
        self.old_verbose = options.verbose
        options.verbose = -1

    def __exit__(self, *args):
        options.verbose = self.old_verbose


class TestColumnFunctionClassmethod(unittest.TestCase):
    def test_classmethod_decorator_adds_columns(self):
        """Table.column_function used to raise TypeError for any argument."""

        class T(enb.Table):
            def column_a(self, index, row):
                return 1

        @T.column_function("b", label="B label")
        def set_b(self, index, row):
            row["b"] = row["a"] + 1

        @T.column_function(enb.tables.ColumnProperties("c"), "d")
        def set_cd(self, index, row):
            row["c"] = 3
            return None

        # Assignment through the return value, like column_ methods
        @T.column_function("e")
        def set_e(self, index, row):
            return 5

        self.assertIs(set_b.__name__, "set_b")
        self.assertEqual(T.column_to_properties["b"].label, "B label")
        self.addCleanup(enb.tables.forget_failed_rows)
        with QuietErrors():
            # d is never set
            self.assertEqual(0, len(T(index="i", persist=False).get_df(target_indices=["x"])))
        self.assertTrue(enb.tables.has_failed_rows())
        enb.tables.forget_failed_rows()
        del T.column_to_properties["d"]
        df = T(index="i").get_df(target_indices=["x", "y"])
        self.assertEqual(list(df["b"]), [2, 2])
        self.assertEqual(list(df["c"]), [3, 3])
        self.assertEqual(list(df["e"]), [5, 5])


class IgnoredTable(enb.Table):
    ignored_columns = ["b"]

    def column_a(self, index, row):
        return 1

    def column_b(self, index, row):
        return 2

    def column_c(self, index, row):
        return 3


class TestIgnoredColumns(unittest.TestCase):
    def test_ignored_columns_without_target_columns(self):
        """Ignored columns used to raise KeyError unless target_columns was passed (a parameter that no longer exists)."""
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "t.csv")
            for _ in range(2):
                df = IgnoredTable(index="i", csv_support_path=csv_path).get_df(
                    target_indices=["x", "y"])
                self.assertNotIn("b", df.columns)
                self.assertEqual(list(df["a"]), [1, 1])
                self.assertEqual(list(df["c"]), [3, 3])
                IgnoredTable(index="i", csv_support_path=csv_path).export_csv()
                self.assertNotIn("b", pd.read_csv(csv_path).columns)


class TestColumnFailedErrorMessage(unittest.TestCase):
    def test_column_failed_error_message(self):
        """The message used to be stored as the error's atable attribute."""

        class T(enb.Table):
            def column_a(self, index, row):
                raise RuntimeError("boom")

        self.addCleanup(enb.tables.forget_failed_rows)
        with QuietErrors():
            T(index="i", persist=False).get_df(target_indices=["x"])
        row, = enb.tables.failed_rows()
        self.assertEqual(("T", "x", "column 'a': RuntimeError('boom')"), (row.table, row.index, row.reason))


class TestCheckUniqueIndices(unittest.TestCase):
    def test_check_unique_indices(self):
        """Duplicated indices used to raise AttributeError instead of CorruptedTableError."""
        enb.tables.check_unique_indices(pd.DataFrame({"a": [1, 2]}, index=["('x',)", "('y',)"]))
        df = pd.DataFrame({"a": [1, 2, 3]}, index=["('x',)", "('y',)", "('x',)"])
        with self.assertRaises(enb.tables.CorruptedTableError) as cm:
            enb.tables.check_unique_indices(df)
        self.assertIn("('x',)", cm.exception.msg)


class TestUnfilledColumnError(unittest.TestCase):
    def test_unfilled_column_of_already_called_function(self):
        """A column function already called that left its column empty used to
        raise AttributeError (typo in the error message code)."""

        class T(enb.Table):
            @enb.tables.column_function("a", "b")
            def set_ab(self, index, row):
                row["a"] = 1

        table = T(index="i")
        table._was_get_df_called = True
        fun = T.column_to_properties["a"].fun
        with self.assertRaises(ValueError):
            table.compute_one_row(
                filtered_df=pd.DataFrame(), index="x", loc=enb.tables.indices_to_internal_loc("x"),
                column_fun_tuples=[("a", fun), ("b", fun)], overwrite=False)


class NumpyIndexTable(enb.Table):
    def column_a(self, index, row):
        return int(index) * 2


class NumpyIndexTableExtended(NumpyIndexTable):
    def column_b(self, index, row):
        return int(index) + 100


class TestNumpyIndices(unittest.TestCase):
    def test_numpy_index_rows_with_new_columns(self):
        """Rows indexed by numpy scalars (whose locs are not python literals in numpy>=2)
        used to crash with ValueError when one of their cells had to be computed again."""
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "t.csv")
            indices = list(np.arange(3))
            NumpyIndexTable(index="i", csv_support_path=csv_path).get_df(target_indices=indices)
            df = NumpyIndexTableExtended(index="i", csv_support_path=csv_path).get_df(
                target_indices=indices)
            self.assertEqual(list(df["a"]), [0, 2, 4])
            self.assertEqual(list(df["b"]), [100, 101, 102])
            NumpyIndexTableExtended(index="i", csv_support_path=csv_path).export_csv()
            self.assertEqual(len(pd.read_csv(csv_path)), 3)

    def test_python_index_rows_with_new_columns(self):
        """Same as above with plain python indices (unchanged behaviour)."""
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "t.csv")
            indices = [0, 1, 2]
            NumpyIndexTable(index="i", csv_support_path=csv_path).get_df(target_indices=indices)
            df = NumpyIndexTableExtended(index="i", csv_support_path=csv_path).get_df(
                target_indices=indices)
            self.assertEqual(list(df["b"]), [100, 101, 102])
            self.assertEqual(list(df.index), [0, 1, 2])


GLOBAL_COUNTER = 0


class GlobalsTable(enb.Table):
    @enb.tables.column_function("x")
    def set_x(self, index, row):
        global GLOBAL_COUNTER
        GLOBAL_COUNTER += 1
        row[_column_name] = GLOBAL_COUNTER


class TestColumnFunctionGlobals(unittest.TestCase):
    def test_rebound_globals_are_kept_and_injected_ones_restored(self):
        """The wrapper of decorated column functions used to restore every global of the module after
        each call, silently undoing any global rebound by the function."""
        global GLOBAL_COUNTER
        GLOBAL_COUNTER = 0
        had_column_name = "_column_name" in globals()
        fun = GlobalsTable.column_to_properties["x"].fun
        table = GlobalsTable(index="i", csv_support_path=None)
        row = {}
        fun(table, 0, row)
        fun(table, 1, row)
        self.assertEqual(GLOBAL_COUNTER, 2)
        self.assertEqual(row["x"], 2)
        # The injected names do not leak into the module
        self.assertEqual("_column_name" in globals(), had_column_name)
        self.assertNotIn("_column_properties", globals())


class StampTable(enb.Table):
    def column_stamp(self, index, row):
        import time
        return time.time_ns()


class TestNumpyScalarLocs(unittest.TestCase):
    def test_numpy_and_python_scalars_share_the_loc(self):
        self.assertEqual(enb.tables.indices_to_internal_loc(np.int64(3)), enb.tables.indices_to_internal_loc(3))
        self.assertEqual(enb.tables.indices_to_internal_loc((np.int32(1), np.float64(2.5), "a")),
                         enb.tables.indices_to_internal_loc((1, 2.5, "a")))
        self.assertEqual(enb.tables.indices_to_internal_loc(np.float64("nan")),
                         enb.tables.indices_to_internal_loc(float("nan")))

    def test_numpy_indices_are_the_same_rows_as_python_indices(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "t.csv")
            first = StampTable(index="i", csv_support_path=csv_path).get_df(target_indices=[0, 1, 2])
            again = StampTable(index="i", csv_support_path=csv_path).get_df(
                target_indices=list(np.arange(3)))
            self.assertEqual(list(first["stamp"]), list(again["stamp"]))
            StampTable(index="i", csv_support_path=csv_path).export_csv()
            self.assertEqual(len(pd.read_csv(csv_path)), 3)

    def test_csv_written_with_numpy_locs_is_still_read(self):
        """Persistence written from numpy indices by numpy>=2 before the locs were normalized has
        locs such as (np.int64(0),). Those rows must not be computed again nor duplicated."""
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "t.csv")
            first = StampTable(index="i", csv_support_path=csv_path).get_df(target_indices=[0, 1, 2])
            StampTable(index="i", csv_support_path=csv_path).export_csv()
            old = pd.read_csv(csv_path)
            old["__atable_index"] = [f"(np.int64({v}),)" for v in range(3)]
            old.to_csv(csv_path, index=False)
            shutil.rmtree(enb.tables.persistence_folder_of(csv_path))   # the old CSV is imported
            enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access
            for indices in ([0, 1, 2], list(np.arange(3))):
                again = StampTable(index="i", csv_support_path=csv_path).get_df(target_indices=indices)
                self.assertEqual(list(first["stamp"]), list(again["stamp"]))
            more = StampTable(index="i", csv_support_path=csv_path).get_df(target_indices=[0, 1, 2, 3])
            self.assertEqual(list(first["stamp"]), list(more["stamp"].iloc[:3]))
            StampTable(index="i", csv_support_path=csv_path).export_csv()
            on_disk = pd.read_csv(csv_path)
            self.assertEqual(len(on_disk), 4)
            self.assertEqual(len(set(on_disk["__atable_index"])), 4)


@dataclasses.dataclass
class ObjectCell:
    a: int
    b: tuple


class NonScalarTable(enb.Table):
    def column_a(self, index, row):
        return 1

    @enb.tables.column_function(enb.tables.ColumnProperties("d", has_dict_values=True))
    def set_d(self, index, row):
        row["d"] = {"k": len(index)}

    @enb.tables.column_function(enb.tables.ColumnProperties("l", has_iterable_values=True))
    def set_l(self, index, row):
        row["l"] = [1, 2]

    @enb.tables.column_function(enb.tables.ColumnProperties("o", object_class=ObjectCell))
    def set_o(self, index, row):
        row["o"] = ObjectCell(a=1, b=(2, 3))


class ScalarOnlyTable(enb.Table):
    def column_a(self, index, row):
        return 1


class TestEmptyNonScalarCells(unittest.TestCase):
    """Empty cells in dict/iterable/object columns used to make the persistence
    file unloadable (ValueError from ast.literal_eval(nan)) for every later call."""

    def test_scalar_columns_then_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "t.csv")
            ScalarOnlyTable(index="i", csv_support_path=csv_path).get_df(
                target_indices=["x"])
            df = NonScalarTable(index="i", csv_support_path=csv_path).get_df(target_indices=["x"])
            self.assertEqual(df["d"].iloc[0], {"k": 1})
            self.assertEqual(df["l"].iloc[0], [1, 2])
            self.assertEqual(df["o"].iloc[0], ObjectCell(a=1, b=(2, 3)))

    def test_new_nonscalar_columns_on_a_subset_of_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "t.csv")
            ScalarOnlyTable(index="i", csv_support_path=csv_path).get_df(
                target_indices=["x", "yy"])
            # The new columns are computed only for x; yy keeps empty cells
            NonScalarTable(index="i", csv_support_path=csv_path).get_df(target_indices=["x"])
            df = NonScalarTable(index="i", csv_support_path=csv_path).get_df(target_indices=["x"])
            self.assertEqual(df["d"].iloc[0], {"k": 1})
            df = NonScalarTable(index="i", csv_support_path=csv_path).get_df(
                target_indices=["x", "yy"])
            self.assertEqual(list(df["d"]), [{"k": 1}, {"k": 2}])
            self.assertEqual(list(df["o"]), [ObjectCell(a=1, b=(2, 3))] * 2)
            df = NonScalarTable(index="i", csv_support_path=csv_path).get_df(
                target_indices=["x", "yy"])
            self.assertEqual(list(df["l"]), [[1, 2], [1, 2]])


class TestChunkSizeOption(unittest.TestCase):
    def test_chunk_size_can_be_reset_to_default(self):
        """options.chunk_size defaults to None, but setting it back to None raised TypeError."""
        original_chunk_size = options.chunk_size
        try:
            options.chunk_size = 3
            self.assertEqual(options.chunk_size, 3)
            options.chunk_size = None
            self.assertIsNone(options.chunk_size)
        finally:
            options.chunk_size = original_chunk_size


if __name__ == '__main__':
    unittest.main()
