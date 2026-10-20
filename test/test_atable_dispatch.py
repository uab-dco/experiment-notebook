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


if __name__ == '__main__':
    unittest.main()
