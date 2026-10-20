#!/usr/bin/env python3
"""Tests of the overwrite parameter (-f / --force) of ATable.get_df and Experiment.get_df:
it forces the recomputation of all target rows, while partial completion (new columns, empty cells)
works without it.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import os
import tempfile
import time
import unittest

import enb
import enb.atable as atable
import enb.experiment
import enb.sets
from enb.config import options

# Every computation appends a line to the file named in this environment variable
# (rows are computed in worker processes, so a file is the only reliable counter)
COUNT_ENV = "ENB_TEST_OVERWRITE_COUNT_FILE"


def computation_count(path):
    if not os.path.exists(path):
        return 0
    with open(path) as count_file:
        return len(count_file.read().splitlines())


class TimeTable(atable.ATable):
    """Each cell holds the (unique) time at which it was computed."""

    def column_a(self, index, row):
        with open(os.environ[COUNT_ENV], "a") as count_file:
            count_file.write("a\n")
        time.sleep(0.002)
        return time.time_ns()

    def column_b(self, index, row):
        time.sleep(0.002)
        return time.time_ns()


class TimeTableExtended(TimeTable):
    def column_c(self, index, row):
        return time.time_ns()


class TestOverwriteATable(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.csv_path = os.path.join(self.tmp, "t.csv")
        self.count_path = os.path.join(self.tmp, "count.txt")
        os.environ[COUNT_ENV] = self.count_path
        self.indices = list(range(5))

    def tearDown(self):
        os.environ.pop(COUNT_ENV, None)
        self._tmp.cleanup()

    def table(self, cls=TimeTable):
        return cls(index="i", csv_support_path=self.csv_path)

    def test_overwrite_recomputes_complete_rows(self):
        first = self.table().get_df(target_indices=self.indices)
        again = self.table().get_df(target_indices=self.indices)
        self.assertEqual(list(first["a"]), list(again["a"]), "no overwrite must reuse complete rows")
        self.assertEqual(computation_count(self.count_path), 5)

        forced = self.table().get_df(target_indices=self.indices, overwrite=True)
        self.assertEqual(computation_count(self.count_path), 10)
        for column in ("a", "b"):
            self.assertTrue(all(new > old for new, old in zip(forced[column], first[column])), column)
        # The new values are the persisted ones
        reloaded = self.table().get_df(target_indices=self.indices)
        self.assertEqual(list(forced["a"]), list(reloaded["a"]))
        self.assertEqual(list(forced["b"]), list(reloaded["b"]))
        self.assertEqual(computation_count(self.count_path), 10)

    def test_overwrite_with_chunks_computes_each_row_once(self):
        self.table().get_df(target_indices=self.indices, chunk_size=2)
        self.assertEqual(computation_count(self.count_path), 5)
        self.table().get_df(target_indices=self.indices, chunk_size=2, overwrite=True)
        self.assertEqual(computation_count(self.count_path), 10)
        df = self.table().get_df(target_indices=self.indices, chunk_size=2)
        self.assertEqual(len(df), 5)
        self.assertEqual(len(set(df["a"])), 5)
        self.assertEqual(len(open(self.csv_path).read().splitlines()), 6, "no duplicated rows in the CSV")

    def test_overwrite_only_requested_columns(self):
        first = self.table().get_df(target_indices=self.indices)
        forced = self.table().get_df(target_indices=self.indices, target_columns=["a"], overwrite=True)
        self.assertTrue(all(new > old for new, old in zip(forced["a"], first["a"])))
        self.assertEqual(list(forced["b"]), list(first["b"]))
        reloaded = self.table().get_df(target_indices=self.indices)
        self.assertEqual(list(reloaded["b"]), list(first["b"]))

    def test_overwrite_a_subset_of_rows(self):
        first = self.table().get_df(target_indices=self.indices)
        forced = self.table().get_df(target_indices=[1, 3], overwrite=True)
        reloaded = self.table().get_df(target_indices=self.indices)
        for position in range(5):
            if position in (1, 3):
                self.assertGreater(reloaded["a"].iloc[position], first["a"].iloc[position])
            else:
                self.assertEqual(reloaded["a"].iloc[position], first["a"].iloc[position])
        self.assertEqual(len(forced), 2)

    def test_partial_completion_does_not_need_overwrite(self):
        """A column defined later is computed for the stored rows, and the other cells are kept."""
        first = self.table().get_df(target_indices=self.indices)
        extended = self.table(TimeTableExtended).get_df(target_indices=self.indices)
        self.assertEqual(list(extended["a"]), list(first["a"]))
        self.assertEqual(list(extended["b"]), list(first["b"]))
        self.assertEqual(len(set(extended["c"])), 5)
        self.assertEqual(computation_count(self.count_path), 5)


class CountingExperiment(enb.experiment.Experiment):
    def column_stamp(self, index, row):
        with open(os.environ[COUNT_ENV], "a") as count_file:
            count_file.write("x\n")
        time.sleep(0.002)
        return time.time_ns()


class TestOverwriteExperiment(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = os.path.realpath(self._tmp.name)
        self.count_path = os.path.join(self.tmp, "count.txt")
        os.environ[COUNT_ENV] = self.count_path
        self.paths = []
        for name in ("a.raw", "b.raw", "c.raw"):
            path = os.path.join(self.tmp, name)
            with open(path, "wb") as data_file:
                data_file.write(b"abc")
            self.paths.append(path)
        self._old_persistence_dir = options.persistence_dir
        options.persistence_dir = os.path.join(self.tmp, "persistence")

    def tearDown(self):
        options.persistence_dir = self._old_persistence_dir
        os.environ.pop(COUNT_ENV, None)
        self._tmp.cleanup()

    def experiment(self):
        tasks = [enb.experiment.ExperimentTask(param_dict=dict(p=p)) for p in (1, 2)]
        return CountingExperiment(
            tasks=tasks, dataset_paths=self.paths,
            csv_experiment_path=os.path.join(self.tmp, "persistence", "exp.csv"),
            csv_dataset_path=os.path.join(self.tmp, "persistence", "dataset.csv"))

    def test_experiment_overwrite_computes_each_row_once(self):
        first = self.experiment().get_df()
        self.assertEqual(computation_count(self.count_path), 6)
        again = self.experiment().get_df()
        self.assertEqual(list(first["stamp"]), list(again["stamp"]))
        self.assertEqual(computation_count(self.count_path), 6)

        forced = self.experiment().get_df(overwrite=True)
        self.assertEqual(computation_count(self.count_path), 12, "each (file, task) row exactly once more")
        self.assertEqual(len(forced), 6)
        self.assertEqual(len(set(forced["stamp"]) & set(first["stamp"])), 0)


if __name__ == '__main__':
    unittest.main()
