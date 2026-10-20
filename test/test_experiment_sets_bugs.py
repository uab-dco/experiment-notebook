#!/usr/bin/env python3
"""Regression tests for bugs found in enb.experiment and enb.sets.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import os
import tempfile
import unittest

import enb
import enb.atable
import enb.sets
import enb.experiment
from enb.config import options


class TmpDatasetCase(unittest.TestCase):
    """Dataset and persistence in a temporary dir, options restored afterwards."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = os.path.realpath(self._tmp.name)
        self.dataset_dir = os.path.join(self.tmp, "dataset")
        os.makedirs(self.dataset_dir)
        self.persistence_dir = os.path.join(self.tmp, "persistence")
        self._old = (options.persistence_dir, options.base_dataset_dir)
        options.persistence_dir = self.persistence_dir
        options.base_dataset_dir = self.dataset_dir

    def tearDown(self):
        options.persistence_dir, options.base_dataset_dir = self._old
        self._tmp.cleanup()

    def make_file(self, relative_path, data=b"abc"):
        path = os.path.join(self.dataset_dir, relative_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as output_file:
            output_file.write(data)
        return path


class TestSharedDatasetInfoTable(TmpDatasetCase):
    def test_two_experiments_share_dataset_info_table(self):
        """The first Experiment turned ignored_columns into a set and the second one
        raised TypeError (set + list)."""
        path = self.make_file("a.raw")
        table = enb.sets.FilePropertiesTable(
            csv_support_path=os.path.join(self.persistence_dir, "shared.csv"))
        for name in ("e1", "e2"):
            exp = enb.experiment.Experiment(
                tasks=[enb.experiment.ExperimentTask()], dataset_paths=[path],
                csv_experiment_path=os.path.join(self.persistence_dir, f"{name}.csv"),
                dataset_info_table=table)
            df = exp.get_df()
            self.assertEqual(len(df), 1)
            self.assertEqual(df["size_bytes"].iloc[0], 3)


if __name__ == '__main__':
    unittest.main()
