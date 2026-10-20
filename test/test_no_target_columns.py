#!/usr/bin/env python3
"""Tests of the removal of target_columns from the table classes' get_df (enb 2.0.0): all columns
are always computed except ignored_columns. The analyzers keep their target_columns parameter.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import glob
import os
import tempfile
import unittest

import pandas as pd

import enb
import enb.aanalysis
import enb.atable as atable
import enb.experiment
import enb.sets
from test_experiment_sets_bugs import TmpDatasetCase


class OneColumn(atable.ATable):
    def column_a(self, index, row):
        return 1


class TwoColumns(OneColumn):
    def column_b(self, index, row):
        return 2


class WithIgnored(TwoColumns):
    ignored_columns = ["b"]

    def column_c(self, index, row):
        return 3


class TestTargetColumnsRemovedFromTables(TmpDatasetCase):
    def test_atable_rejects_target_columns(self):
        table = OneColumn(index="i", csv_support_path=os.path.join(self.tmp, "t.csv"))
        with self.assertRaises(TypeError):
            table.get_df(target_indices=["x"], target_columns=["a"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "t.csv")))

    def test_experiment_rejects_target_columns(self):
        path = self.make_file("a.raw")
        exp = enb.experiment.Experiment(
            tasks=[enb.experiment.ExperimentTask()], dataset_paths=[path],
            csv_experiment_path=os.path.join(self.persistence_dir, "e.csv"),
            csv_dataset_path=os.path.join(self.persistence_dir, "d.csv"))
        with self.assertRaises(TypeError):
            exp.get_df(target_columns=["a"])

    def test_file_properties_table_rejects_target_columns(self):
        path = enb.atable.get_canonical_path(self.make_file("a.raw"))
        table = enb.sets.FilePropertiesTable(csv_support_path=os.path.join(self.persistence_dir, "p.csv"))
        with self.assertRaises(TypeError):
            table.get_df(target_indices=[path], target_columns=["size_bytes"])
        self.assertEqual(len(table.get_df(target_indices=[path])), 1)

    def test_file_version_table_rejects_target_columns(self):
        path = enb.atable.get_canonical_path(self.make_file("a.raw"))
        table = enb.sets.FileVersionTable(
            version_base_dir=os.path.join(self.tmp, "versioned"), original_base_dir=self.dataset_dir,
            csv_support_path=os.path.join(self.persistence_dir, "v.csv"))
        with self.assertRaises(TypeError):
            table.get_df(target_indices=[path], target_columns=["size_bytes"])


class TestAllColumnsComputed(unittest.TestCase):
    def test_ignored_columns_without_target_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "t.csv")
            for _ in range(2):
                df = WithIgnored(index="i", csv_support_path=csv_path).get_df(target_indices=["x", "y"])
                self.assertNotIn("b", df.columns)
                self.assertEqual(list(df["a"]), [1, 1])
                self.assertEqual(list(df["c"]), [3, 3])
                enb.persistence_store.export_registered_csvs()  # the CSV is exported when the process exits
                self.assertNotIn("b", pd.read_csv(csv_path).columns)

    def test_column_added_later_is_computed_for_stored_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "t.csv")
            OneColumn(index="i", csv_support_path=csv_path).get_df(target_indices=["x", "y"])
            df = TwoColumns(index="i", csv_support_path=csv_path).get_df(target_indices=["x", "y"])
            self.assertEqual(list(df["a"]), [1, 1])
            self.assertEqual(list(df["b"]), [2, 2])
            enb.persistence_store.export_registered_csvs()  # the CSV is exported when the process exits
            persisted = pd.read_csv(csv_path)
            self.assertEqual(list(persisted["b"]), [2, 2])
            self.assertFalse(persisted.isnull().any().any())

    def test_column_added_later_only_for_requested_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "t.csv")
            OneColumn(index="i", csv_support_path=csv_path).get_df(target_indices=["x", "y"])
            TwoColumns(index="i", csv_support_path=csv_path).get_df(target_indices=["x"])
            enb.persistence_store.export_registered_csvs()  # the CSV is exported when the process exits
            persisted = pd.read_csv(csv_path).set_index("i")
            self.assertEqual(persisted.loc["x", "b"], 2)
            self.assertTrue(pd.isnull(persisted.loc["y", "b"]))


class TestAnalyzersKeepTargetColumns(unittest.TestCase):
    def test_scalar_analyzer_accepts_target_columns(self):
        df = pd.DataFrame(dict(a=[1., 2., 3.], b=[4., 5., 6.]))
        with tempfile.TemporaryDirectory() as tmp_dir:
            analyzer_df = enb.aanalysis.ScalarNumericAnalyzer().get_df(
                full_df=df, target_columns=["a"],
                column_to_properties={c: atable.ColumnProperties(c) for c in df.columns},
                output_plot_dir=tmp_dir)
            self.assertTrue(glob.glob(os.path.join(tmp_dir, "**", "*.pdf"), recursive=True))
            self.assertTrue(any("a" in str(c) for c in analyzer_df.columns))


if __name__ == "__main__":
    unittest.main()
