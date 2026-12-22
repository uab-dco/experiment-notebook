#!/usr/bin/env python3
"""Tests for the way rows are sent to the parallel workers: the table and its column functions
are serialized once per chunk, each row receives only its own data, and the results are the
same as when everything was serialized once per row.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/03/01"

import os
import tempfile
import threading
import unittest

import numpy as np
import pandas as pd

import enb
import enb.tables._row_context

#: A module-level global modified in the main process between get_df calls.
#: Workers must see its current value, as they did when each row was serialized separately.
GLOBAL_OFFSET = 0


class DispatchTable(enb.Table):
    reuse_row_context = False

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
        self.assertEqual(enb.tables.table._serialize_row_context_once(), not enb.parallel.is_ray_enabled())

    def test_rows_and_fresh_copies(self):
        global GLOBAL_OFFSET
        # On Windows the workers import this module again: they do not see what its globals become while running
        seen = 0 if os.name == "nt" else 1
        with tempfile.TemporaryDirectory() as tmp_dir:
            csv_path = os.path.join(tmp_dir, "persistence.csv")
            for chunk_size in (None, 1, 7):
                GLOBAL_OFFSET = 100
                if os.path.exists(csv_path):
                    os.remove(csv_path)
                table = DispatchTable(index="i", csv_support_path=csv_path)
                df = table.get_df(target_indices=list(range(20)), chunk_size=chunk_size)
                self.assertEqual(list(df["square"]), [i * i for i in range(20)])
                self.assertEqual(list(df["offset"]), [i + 100 * seen for i in range(20)])
                self.assertEqual(set(df["mutations"]), {1})
                self.assertEqual(set(df["payload_sum"]), {sum(range(1000))})
                self.assertEqual(table.mutations, 0)

                # The current value of module globals is seen by the workers
                GLOBAL_OFFSET = 1000
                df = table.get_df(target_indices=list(range(20, 25)), chunk_size=chunk_size)
                self.assertEqual(list(df["offset"]), [i + 1000 * seen for i in range(20, 25)])

    def test_reuse_row_context(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            old_tmp_dir = enb.config.options.base_tmp_dir
            old_cpu_limit = enb.config.options.cpu_limit
            enb.config.options.base_tmp_dir = tmp_dir
            enb.config.options.cpu_limit = 2
            try:
                table = DispatchTable(index="i", persist=False)
                table.reuse_row_context = True
                df = table.get_df(target_indices=list(range(40)), chunk_size=20)
                self.assertEqual(list(df["square"]), [i * i for i in range(40)])
                # Some worker computed more than one row with the same table copy
                self.assertGreater(df["mutations"].max(), 1)
                # The context files are removed after each chunk
                self.assertEqual([f for f in os.listdir(tmp_dir) if f.startswith("enb_row_context_")], [])
                table = DispatchTable(index="i", persist=False)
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
        class FailingTable(enb.Table):
            def column_fails(self, index, row):
                if index == 3:
                    raise ValueError("expected failure")
                return index

        self.addCleanup(enb.tables.forget_failed_rows)
        verbose = enb.config.options.verbose
        enb.config.options.verbose = -1
        try:
            df = FailingTable(index="i", persist=False).get_df(target_indices=list(range(6)))
        finally:
            enb.config.options.verbose = verbose
        self.assertEqual([0, 1, 2, 4, 5], list(df["fails"]))
        self.assertEqual([3], [row.index for row in enb.tables.failed_rows()])


class IsolationTable(enb.Table):
    """Every column function reports what it saw in the table and then mutates it in all possible ways."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.counter = 0
        self.items = []
        self.frame = pd.DataFrame({"v": [0, 0, 0]})
        self.task = enb.experiments.ExperimentTask(param_dict=dict(q=0))
        self.nested = {"k": [0]}

    def column_seen(self, index, row):
        seen = (self.counter, len(self.items), int(self.frame["v"].sum()), self.task.param_dict["q"],
                len(self.nested["k"]))
        self.counter += 1
        self.items.append(index)
        self.frame.loc[0, "v"] += 1
        self.task.param_dict["q"] += 1
        self.nested["k"].append(index)
        return str(seen)


class LockTable(IsolationTable):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lock = threading.Lock()


class TestRowIsolation(unittest.TestCase):
    def get_seen(self, table_class, reuse):
        old = (enb.config.options.cpu_limit, enb.config.options.base_tmp_dir)
        with tempfile.TemporaryDirectory() as tmp_dir:
            enb.config.options.cpu_limit = 1
            enb.config.options.base_tmp_dir = tmp_dir
            try:
                table = table_class(index="i", persist=False)
                table.reuse_row_context = reuse
                df = table.get_df(target_indices=list(range(8)), chunk_size=8)
                self.assertEqual((table.counter, table.items, table.task.param_dict["q"]), (0, [], 0))
                return list(df["seen"])
            finally:
                enb.config.options.cpu_limit, enb.config.options.base_tmp_dir = old

    def test_default_rows_are_isolated(self):
        self.assertEqual(set(self.get_seen(IsolationTable, False)), {"(0, 0, 0, 0, 1)"})

    def test_reuse_rows_share_state(self):
        seen = self.get_seen(IsolationTable, True)
        self.assertEqual(len(set(seen)), 8)
        self.assertIn("(7, 7, 7, 7, 8)", seen)

    def test_non_deepcopyable_context_falls_back_and_is_isolated(self):
        self.assertEqual(set(self.get_seen(LockTable, False)), {"(0, 0, 0, 0, 1)"})

    def test_fallback_warns_once_per_chunk(self):
        import enb
        table = LockTable(index="i", persist=False)
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = os.path.join(tmp_dir, "ctx")
            with open(path, "wb") as f:
                f.write(enb.tables.table._serialize_row_context(atable_instance=table, column_fun_tuples=[],
                                                      empty_df=pd.DataFrame()))
            messages = []
            old_warn = enb.logger.warn
            enb.logger.warn = messages.append
            try:
                first = [enb.tables._row_context.get_context(path, "tok", False)[0] for _ in range(3)]
            finally:
                enb.logger.warn = old_warn
            self.assertEqual(len([m for m in messages if "deep-copied" in str(m)]), 1)
            self.assertEqual(len({id(t) for t in first}), 3)
            self.assertEqual(len({id(t.items) for t in first}), 3)

    def test_default_returns_independent_deep_copies(self):
        import enb
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = os.path.join(tmp_dir, "ctx")
            with open(path, "wb") as f:
                f.write(enb.tables.table._serialize_row_context(atable_instance=IsolationTable(index="i", persist=False),
                                                      column_fun_tuples=[], empty_df=pd.DataFrame()))
            first = enb.tables._row_context.get_context(path, "tok2", False)[0]
            first.items.append(1)
            first.frame.loc[0, "v"] = 9
            second = enb.tables._row_context.get_context(path, "tok2", False)[0]
            self.assertEqual(second.items, [])
            self.assertEqual(int(second.frame["v"].sum()), 0)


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
            got = enb.tables.table._select_loaded_rows(loaded, locs, "__atable_index")
            # the dtype of an empty index (object or str, depending on the pandas version) is not relevant
            pd.testing.assert_frame_equal(expected, got, check_exact=True, check_index_type=False)
            self.assertEqual(expected.index.name, got.index.name)
            self.assertEqual(list(expected.dtypes), list(got.dtypes))


if __name__ == '__main__':
    unittest.main()
