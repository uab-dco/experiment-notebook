#!/usr/bin/env python3
"""Tests for the way rows are sent to the parallel workers: the table and its column functions
are serialized once per chunk, each row receives only its own data, and the results are the
same as when everything was serialized once per row.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/03/01"

import os
import tempfile
import unittest

import numpy as np
import pandas as pd

import enb
import enb.atable as atable

#: A module-level global modified in the main process between get_df calls.
#: Workers must see its current value, as they did when each row was serialized separately.
GLOBAL_OFFSET = 0


class DispatchTable(atable.ATable):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mutations = 0
        self.payload = list(range(1000))

    def column_square(self, index, row):
        return index * index

    def column_offset(self, index, row):
        return index + GLOBAL_OFFSET

    def column_mutations(self, index, row):
        # Every row must receive a fresh copy of the table: mutations must not leak between rows
        self.mutations += 1
        return self.mutations

    def column_payload_sum(self, index, row):
        return sum(self.payload)


class SecondColumnTable(DispatchTable):
    def column_uses_square(self, index, row):
        # Reads a value that is already stored in persistence for this row
        return row["square"] + 1


class TestDispatch(unittest.TestCase):
    def test_serialized_context_flag(self):
        # ray is not enabled in the test battery, so the local engine path is used
        self.assertEqual(atable._SERIALIZE_ROW_CONTEXT_ONCE, not enb.parallel_ray.is_ray_enabled())

    def test_rows_and_fresh_copies(self):
        global GLOBAL_OFFSET
        with tempfile.TemporaryDirectory() as tmp_dir:
            csv_path = os.path.join(tmp_dir, "persistence.csv")
            for chunk_size in (None, 1, 7):
                GLOBAL_OFFSET = 100
                if os.path.exists(csv_path):
                    os.remove(csv_path)
                table = DispatchTable(index="i", csv_support_path=csv_path)
                df = table.get_df(target_indices=list(range(20)), chunk_size=chunk_size)
                self.assertEqual(list(df["square"]), [i * i for i in range(20)])
                self.assertEqual(list(df["offset"]), [i + 100 for i in range(20)])
                self.assertEqual(set(df["mutations"]), {1})
                self.assertEqual(set(df["payload_sum"]), {sum(range(1000))})
                self.assertEqual(table.mutations, 0)

                # The current value of module globals is seen by the workers
                GLOBAL_OFFSET = 1000
                df = table.get_df(target_indices=list(range(20, 25)), chunk_size=chunk_size)
                self.assertEqual(list(df["offset"]), [i + 1000 for i in range(20, 25)])

    def test_reuse_row_context(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            old_tmp_dir = enb.config.options.base_tmp_dir
            old_cpu_limit = enb.config.options.cpu_limit
            enb.config.options.base_tmp_dir = tmp_dir
            enb.config.options.cpu_limit = 2
            try:
                table = DispatchTable(index="i")
                table.reuse_row_context = True
                df = table.get_df(target_indices=list(range(40)), chunk_size=20)
                self.assertEqual(list(df["square"]), [i * i for i in range(40)])
                # Some worker computed more than one row with the same table copy
                self.assertGreater(df["mutations"].max(), 1)
                # The context files are removed after each chunk
                self.assertEqual([f for f in os.listdir(tmp_dir) if f.startswith("enb_row_context_")], [])
                table = DispatchTable(index="i")
                df = table.get_df(target_indices=list(range(40)), chunk_size=20)
                self.assertEqual(set(df["mutations"]), {1})
            finally:
                enb.config.options.base_tmp_dir = old_tmp_dir
                enb.config.options.cpu_limit = old_cpu_limit

    def test_existing_row_data_is_received(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            csv_path = os.path.join(tmp_dir, "persistence.csv")
            DispatchTable(index="i", csv_support_path=csv_path).get_df(target_indices=list(range(10)))
            for chunk_size in (None, 3):
                df = SecondColumnTable(index="i", csv_support_path=csv_path).get_df(
                    target_indices=list(range(12)), chunk_size=chunk_size)
                self.assertEqual(list(df["uses_square"]), [i * i + 1 for i in range(12)])
                # Stored values are not recomputed
                self.assertEqual(set(df["mutations"]), {1})

    def test_failures_are_reported(self):
        class FailingTable(atable.ATable):
            def column_fails(self, index, row):
                if index == 3:
                    raise ValueError("expected failure")
                return index

        verbose = enb.config.options.verbose
        enb.config.options.verbose = -1
        try:
            with self.assertRaises(atable.ColumnFailedError):
                FailingTable(index="i").get_df(target_indices=list(range(6)))
        finally:
            enb.config.options.verbose = verbose


class TestSelectLoadedRows(unittest.TestCase):
    """_select_loaded_rows returns exactly what the inner merge on the index returned."""

    @staticmethod
    def merge(locs, loaded):
        target_df = pd.DataFrame(locs, columns=["__atable_index"])
        target_df.set_index("__atable_index", drop=True, inplace=True)
        return target_df.merge(right=loaded, how="inner", left_index=True, right_index=True, copy=False)

    def test_same_as_merge(self):
        def make(n):
            df = pd.DataFrame({"__atable_index": [f"({i},)" for i in range(n)], "i": np.arange(n),
                               "f": np.arange(n) / 3, "s": [f"s{i}" for i in range(n)],
                               "b": np.arange(n) % 2 == 0, "o": [None] * n, "l": [[i] for i in range(n)]})
            return df.set_index("__atable_index")

        empty = pd.DataFrame(columns=["i", "x", "__atable_index"]).set_index("__atable_index")
        duplicated = pd.concat([make(3), make(3)])
        for loaded, locs in [(make(0), ["(1,)"]), (make(0), []), (make(10), []),
                             (make(10), ["(3,)", "(1,)", "(99,)", "(0,)"]), (make(10), ["(99,)"]),
                             (empty, ["(1,)"]), (duplicated, ["(1,)", "(2,)"])]:
            expected = self.merge(locs, loaded)
            got = atable._select_loaded_rows(loaded, locs, "__atable_index")
            pd.testing.assert_frame_equal(expected, got, check_exact=True)
            self.assertEqual(expected.index.name, got.index.name)
            self.assertEqual(list(expected.dtypes), list(got.dtypes))


if __name__ == '__main__':
    unittest.main()
