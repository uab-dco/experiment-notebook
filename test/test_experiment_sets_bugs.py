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


class WriteXVersionTable(enb.sets.FileVersionTable):
    def version(self, input_path, output_path, row):
        with open(output_path, "wb") as output_file:
            output_file.write(b"x")


class TestVersionSubdirs(TmpDatasetCase):
    def test_version_creates_subdirs(self):
        """Versioning files in subdirs of the dataset failed with FileNotFoundError
        unless version() created the output dir itself."""
        paths = [self.make_file("a.raw"), self.make_file(os.path.join("sub", "b.raw"))]
        version_dir = os.path.join(self.tmp, "versioned")
        table = WriteXVersionTable(
            version_base_dir=version_dir, original_base_dir=self.dataset_dir,
            csv_support_path=os.path.join(self.persistence_dir, "v.csv"))
        df = table.get_df(target_indices=[enb.atable.get_canonical_path(p) for p in paths])
        self.assertEqual(len(df), 2)
        for relative_path in ("a.raw", os.path.join("sub", "b.raw")):
            with open(os.path.join(version_dir, relative_path), "rb") as versioned_file:
                self.assertEqual(versioned_file.read(), b"x")


class NoOutputVersionTable(enb.sets.FileVersionTable):
    def version(self, input_path, output_path, row):
        pass


class TestCheckGeneratedFiles(TmpDatasetCase):
    def table(self, cls, **kwargs):
        return cls(version_base_dir=os.path.join(self.tmp, "versioned"), original_base_dir=self.dataset_dir,
                   csv_support_path=os.path.join(self.persistence_dir, f"{cls.__name__}.csv"), **kwargs)

    def test_missing_output_fails_by_default(self):
        """check_generated_files (True by default) was stored but never checked."""
        path = enb.atable.get_canonical_path(self.make_file("a.raw"))
        old_verbose = options.verbose
        options.verbose = -1
        try:
            with self.assertRaises(enb.atable.ColumnFailedError):
                self.table(NoOutputVersionTable).get_df(target_indices=[path])
        finally:
            options.verbose = old_verbose

    def test_missing_output_is_accepted_when_not_checking(self):
        path = enb.atable.get_canonical_path(self.make_file("a.raw"))
        df = self.table(NoOutputVersionTable, check_generated_files=False).get_df(target_indices=[path])
        self.assertEqual(len(df), 1)

    def test_produced_output_passes_the_check(self):
        path = enb.atable.get_canonical_path(self.make_file("a.raw"))
        df = self.table(WriteXVersionTable).get_df(target_indices=[path])
        self.assertEqual(len(df), 1)


if __name__ == '__main__':
    unittest.main()
