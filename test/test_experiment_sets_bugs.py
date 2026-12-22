#!/usr/bin/env python3
"""Regression tests for bugs found in enb.experiments and enb.datasets.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import os
import tempfile
import unittest

import enb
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
        table = enb.datasets.FilePropertiesTable(
            csv_support_path=os.path.join(self.persistence_dir, "shared.csv"))
        for name in ("e1", "e2"):
            exp = enb.Experiment(
                tasks=[enb.experiments.ExperimentTask()], dataset_paths=[path],
                csv_experiment_path=os.path.join(self.persistence_dir, f"{name}.csv"),
                dataset_info_table=table)
            df = exp.get_df()
            self.assertEqual(len(df), 1)
            self.assertEqual(df["size_bytes"].iloc[0], 3)


class WriteXVersionTable(enb.datasets.FileVersionTable):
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
        df = table.get_df(target_indices=[enb.tables.get_canonical_path(p) for p in paths])
        self.assertEqual(len(df), 2)
        for relative_path in ("a.raw", os.path.join("sub", "b.raw")):
            with open(os.path.join(version_dir, relative_path), "rb") as versioned_file:
                self.assertEqual(versioned_file.read(), b"x")


class NoOutputVersionTable(enb.datasets.FileVersionTable):
    def version(self, input_path, output_path, row):
        pass


class TestCheckGeneratedFiles(TmpDatasetCase):
    def table(self, cls, **kwargs):
        return cls(version_base_dir=os.path.join(self.tmp, "versioned"), original_base_dir=self.dataset_dir,
                   csv_support_path=os.path.join(self.persistence_dir, f"{cls.__name__}.csv"), **kwargs)

    def test_missing_output_fails_by_default(self):
        """check_generated_files (True by default) was stored but never checked."""
        path = enb.tables.get_canonical_path(self.make_file("a.raw"))
        self.addCleanup(enb.tables.forget_failed_rows)
        old_verbose = options.verbose
        options.verbose = -1
        try:
            self.assertEqual(0, len(self.table(NoOutputVersionTable).get_df(target_indices=[path])))
        finally:
            options.verbose = old_verbose
        self.assertEqual([path], [row.index for row in enb.tables.failed_rows()])

    def test_missing_output_is_accepted_when_not_checking(self):
        path = enb.tables.get_canonical_path(self.make_file("a.raw"))
        df = self.table(NoOutputVersionTable, check_generated_files=False).get_df(target_indices=[path])
        self.assertEqual(len(df), 1)

    def test_produced_output_passes_the_check(self):
        path = enb.tables.get_canonical_path(self.make_file("a.raw"))
        df = self.table(WriteXVersionTable).get_df(target_indices=[path])
        self.assertEqual(len(df), 1)


class TestVersionedPaths(TmpDatasetCase):
    """Base directories are replaced only as leading directories (not as arbitrary substrings)."""

    def make_table(self, original, version):
        os.makedirs(original, exist_ok=True)
        return WriteXVersionTable(
            version_base_dir=version, original_base_dir=original,
            csv_support_path=os.path.join(self.persistence_dir, "paths.csv"))

    def test_regular_paths(self):
        original, version = os.path.join(self.tmp, "orig"), os.path.join(self.tmp, "ver")
        table = self.make_table(original, version)
        self.assertEqual(table.original_to_versioned_path(os.path.join(original, "a", "f.raw")),
                         os.path.join(version, "a", "f.raw"))
        self.assertEqual(table.original_to_versioned_path(os.path.join(original, "f.raw")),
                         os.path.join(version, "f.raw"))

    def test_sibling_dir_with_the_same_prefix_is_not_inside_the_base(self):
        """/x/orig2/f used to be versioned to /x/ver2/f, outside the version dir."""
        original, version = os.path.join(self.tmp, "orig"), os.path.join(self.tmp, "ver")
        table = self.make_table(original, version)
        sibling = os.path.join(self.tmp, "orig2", "f.raw")
        os.makedirs(os.path.dirname(sibling))
        with self.assertRaises(Exception):
            table.original_to_versioned_path(sibling)
        # ... unless the same relative path exists in the original dir, which is what is versioned
        with open(os.path.join(original, "f.raw"), "wb") as existing:
            existing.write(b"x")
        self.assertEqual(table.original_to_versioned_path(sibling), os.path.join(version, "f.raw"))

    def test_base_string_repeated_in_the_path_is_replaced_once(self):
        original, version = os.path.join(self.tmp, "a"), os.path.join(self.tmp, "v")
        table = self.make_table(original, version)
        repeated = os.path.splitdrive(original)[1].lstrip(os.sep)  # the path of the base, without the root or the drive
        deep = os.path.join(original, "sub", repeated, "f.raw")
        self.assertEqual(table.original_to_versioned_path(deep),
                         os.path.join(version, "sub", repeated, "f.raw"))

    def test_relative_path_original_path_and_corpus_columns(self):
        original, version = os.path.join(self.tmp, "orig"), os.path.join(self.tmp, "ver")
        table = self.make_table(original, version)
        # Files inside the version dir
        inside = os.path.join(version, "c1", "f.raw")
        self.assertEqual(table.get_relative_path(inside), "c1/f.raw")
        # A sibling dir sharing the prefix used to fail an assertion
        sibling = os.path.join(self.tmp, "ver2", "f.raw")
        self.assertEqual(table.get_relative_path(sibling), os.path.splitdrive(sibling)[1].replace(os.sep, "/")[1:])
        self.assertEqual(enb.datasets.files._replace_base_dir(inside, version, original),
                         os.path.join(original, "c1", "f.raw"))
        self.assertEqual(enb.datasets.files._replace_base_dir(sibling, version, original), sibling)
        self.assertEqual(enb.datasets.files._replace_base_dir(version, version, original), original)


class TestTaskNameCollisions(TmpDatasetCase):
    def experiment(self, tasks):
        return enb.Experiment(
            tasks=tasks, dataset_paths=[self.make_file("a.raw")],
            csv_experiment_path=os.path.join(self.persistence_dir, "e.csv"),
            csv_dataset_path=os.path.join(self.persistence_dir, "d.csv"))

    def test_different_tasks_with_the_same_name_are_rejected(self):
        """dict(a="1_b=2") and dict(a="1", b="2") have the same name: one of them used to be dropped silently."""
        first = enb.experiments.ExperimentTask(param_dict=dict(a="1_b=2"))
        second = enb.experiments.ExperimentTask(param_dict=dict(a="1", b="2"))
        self.assertEqual(first.name, second.name)
        with self.assertRaises(ValueError) as context:
            self.experiment([first, second])
        self.assertIn(first.name, str(context.exception))

    def test_equal_tasks_and_different_names_are_accepted(self):
        equal = [enb.experiments.ExperimentTask(param_dict=dict(a=1)),
                 enb.experiments.ExperimentTask(param_dict=dict(a=1))]
        self.assertEqual(list(self.experiment(equal).tasks_by_name), [equal[0].name])
        different = [enb.experiments.ExperimentTask(param_dict=dict(a=1)),
                     enb.experiments.ExperimentTask(param_dict=dict(a=2))]
        self.assertEqual(len(self.experiment(different).tasks_by_name), 2)


class TestTaskFamilies(TmpDatasetCase):
    def experiment(self, task_families):
        return enb.Experiment(
            tasks=[enb.experiments.ExperimentTask(param_dict=dict(a=1))],
            dataset_paths=[self.make_file("a.raw")],
            task_families=task_families,
            csv_experiment_path=os.path.join(self.persistence_dir, "e.csv"),
            csv_dataset_path=os.path.join(self.persistence_dir, "d.csv"))

    def test_none_and_empty_families_are_accepted(self):
        self.assertEqual(self.experiment(None).task_name_to_family_label, {})
        self.assertEqual(self.experiment([]).task_name_to_family_label, {})

    def test_valid_family_sets_labels(self):
        family = enb.experiments.TaskFamily(label="fam", task_names=["x", "y"])
        self.assertEqual(self.experiment([family]).task_name_to_family_label,
                         {"x": "fam", "y": "fam"})

    def test_malformed_family_raises_its_error(self):
        family = enb.experiments.TaskFamily(label="bad")
        family.task_names = 5
        with self.assertRaises(TypeError):
            self.experiment([family])


class TestAbsoluteTargetIndices(TmpDatasetCase):
    def experiment(self, name, paths):
        return enb.Experiment(
            tasks=[enb.experiments.ExperimentTask(param_dict=dict(a=1))],
            dataset_paths=paths,
            csv_experiment_path=os.path.join(self.persistence_dir, f"{name}.csv"),
            csv_dataset_path=os.path.join(self.persistence_dir, f"{name}_d.csv"))

    def setUp(self):
        super().setUp()
        self.paths = [self.make_file("a.raw", b"abc"), self.make_file("b.raw", b"abcde")]
        self.canonical = [enb.tables.get_canonical_path(p) for p in self.paths]

    def test_absolute_paths_give_the_same_df_as_canonical_ones(self):
        by_canonical = self.experiment("c", self.paths).get_df(target_indices=self.canonical)
        by_absolute = self.experiment("a", self.paths).get_df(target_indices=self.paths)
        self.assertEqual(sorted(by_canonical["size_bytes"]), [3, 5])
        self.assertFalse(by_absolute["size_bytes"].isna().any())
        self.assertEqual(list(by_absolute.index), list(by_canonical.index))
        self.assertEqual(list(by_absolute.columns), list(by_canonical.columns))
        stable = [c for c in by_canonical.columns if c not in ("row_updated", "row_created", "task_apply_time")]
        self.assertTrue(by_absolute[stable].equals(by_canonical[stable]))

    def test_canonical_paths_are_unchanged(self):
        df = self.experiment("c", self.paths).get_df(target_indices=self.canonical)
        self.assertEqual(sorted(df["file_path"].unique()), sorted(self.canonical))

    def test_mixed_paths_give_no_duplicate_rows(self):
        mixed = [self.paths[0], self.canonical[0], self.canonical[1]]
        df = self.experiment("m", self.paths).get_df(target_indices=mixed)
        self.assertEqual(len(df), 2)
        self.assertEqual(sorted(df["file_path"]), sorted(self.canonical))
        self.assertFalse(df["size_bytes"].isna().any())


if __name__ == '__main__':
    unittest.main()
