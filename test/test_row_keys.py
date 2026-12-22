#!/usr/bin/env python3
"""Row keys: path fields, the index of the returned tables, the sample of the column functions and the arguments of
get_df. See also test_key_compatibility.py (results stored by previous versions).
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/11"

import os
import pathlib
import pickle
import tempfile
import unittest
from unittest import mock

import dill
import numpy as np
import pandas as pd

import enb
from enb.config import options


class ProjectCase(unittest.TestCase):
    """A temporary project (root, dataset and persistence), options restored afterwards."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # on Windows, the workers keep the folder
        self.root = os.path.join(os.path.realpath(self._tmp.name), "project")
        os.makedirs(os.path.join(self.root, "datasets"))
        self._old = (options.project_root, options.persistence_dir, options.base_dataset_dir, os.getcwd())
        options.project_root = self.root
        options.persistence_dir = os.path.join(self.root, "persistence")
        options.base_dataset_dir = os.path.join(self.root, "datasets")
        os.chdir(self.root)
        for name, contents in (("a.raw", b"a"), ("b.raw", b"bb")):
            with open(os.path.join("datasets", name), "wb") as output_file:
                output_file.write(contents)

    def tearDown(self):
        os.chdir(self._old[3])
        options.project_root, options.persistence_dir, options.base_dataset_dir = self._old[:3]
        self._tmp.cleanup()


class Length(enb.Table):
    def column_length(self, sample, row):
        return len(str(sample))


class Pair(enb.Table):
    def column_description(self, sample, row):
        a, b = sample
        assert sample == (a, b) and hash(sample) == hash((a, b)) and sample[0] == a and isinstance(sample, tuple)
        assert (sample.image, sample.index) == (a, b)  # a field called as a tuple method gives the field
        copy = dill.loads(dill.dumps(sample))
        assert copy == sample and copy.image == a and pickle.loads(pickle.dumps(sample)).index == b
        return f"{a}|{b}"

    @enb.tables.column_function(enb.tables.ColumnProperties("key", has_iterable_values=True))
    def set_key(self, sample, row):
        row["key"] = sample


class TestPathFields(ProjectCase):
    def test_path_fields_are_canonical_whether_or_not_the_file_exists(self):
        table = Length(path_fields=True)
        for name in ("a.raw", "nothing.raw"):
            absolute = os.path.join(self.root, "datasets", name)
            relative = f"datasets/{name}"  # the canonical key is the same on every system
            for target in (absolute, relative, "./" + relative, pathlib.Path(relative)):
                df = table.get_df(target_indices=[target])
                self.assertEqual(list(df.index), [relative])
                self.assertEqual(list(df["index"]), [relative])
                self.assertEqual(df.loc[relative, "length"], len(relative))
        self.assertEqual(len(table.load_saved_df()), 2)

    def test_two_names_of_a_file_are_duplicated_indices(self):
        with self.assertRaises(ValueError):
            Length(path_fields=True).get_df(target_indices=["datasets/a.raw", "./datasets/a.raw"])

    def test_undeclared_fields_are_never_rewritten(self):
        targets = [os.path.join(self.root, "datasets", "a.raw"), "./datasets/b.raw", "/etc"]
        df = Length().get_df(target_indices=targets)
        self.assertEqual(list(df.index), targets)
        self.assertEqual(list(df["index"]), targets)
        stored = Length().load_saved_df()
        self.assertEqual(sorted(stored.index), sorted(targets))

    def test_text_keys_do_not_take_the_row_of_a_similar_text(self):
        table = Length()
        table.get_df(target_indices=["nothing"])
        df = table.get_df(target_indices=["./nothing"])
        self.assertEqual(df.loc["./nothing", "length"], len("./nothing"))
        self.assertEqual(len(table.load_saved_df()), 2)

    def test_declarations(self):
        class Declared(Length):
            path_fields = "index"

        self.assertEqual(Declared().path_fields, ("index",))
        self.assertEqual(Length().path_fields, ())
        self.assertEqual(Length(dataset=enb.Dataset("datasets")).path_fields, ("index",))
        self.assertEqual(Declared(path_fields=False).path_fields, ())
        self.assertEqual(enb.datasets.FilePropertiesTable().path_fields, ("file_path",))
        with self.assertRaises(ValueError):
            Length(path_fields="other")

    def test_experiment_file_field_is_a_path(self):
        exp = enb.Experiment(tasks=[enb.experiments.ExperimentTask()])
        self.assertEqual(exp.path_fields, ("file_path",))

    def test_canonical_key_path_can_be_applied_again(self):
        for path in (os.path.join(self.root, "x", "y"), "/outside/z", "../outside", "./a//b/", "."):
            once = enb.tables.get_canonical_key_path(path)
            self.assertEqual(enb.tables.get_canonical_key_path(once), once)
            self.assertFalse(os.path.isabs(once))


class TestReturnedIndex(ProjectCase):
    def test_single_key_of_several_types(self):
        for name, targets in (("text", ["x", "y"]), ("integers", [3, 7]), ("numpy", list(np.arange(2))),
                              ("tuples", [(1, 2), (3, 4)])):
            table = Length(csv_support_path=os.path.join("persistence", f"persistence_{name}.csv"))
            expected = [v.item() if isinstance(v, np.generic) else v for v in targets]
            for df in (table.get_df(target_indices=targets), table.get_df(fill=False, all=True),
                       table.load_saved_df(), table.get_df(target_indices=targets, fill=False)):
                self.assertEqual(list(df.index), expected, name)
                self.assertIsNone(df.index.name)

    def test_several_keys_give_a_multiindex_with_unnamed_levels(self):
        table = Pair(index=["image", "index"])
        targets = [("x", 1), ("x", 2), ("y", 1)]
        for df in (table.get_df(target_indices=targets), table.get_df(fill=False, all=True), table.load_saved_df()):
            self.assertIsInstance(df.index, pd.MultiIndex)
            self.assertEqual(list(df.index.names), [None, None])
            self.assertEqual(sorted(df.index), targets)
            self.assertEqual(df.loc[("x", 2), "description"], "x|2")
            self.assertEqual(df.loc[("x", 2), "key"], ("x", 2))
            self.assertEqual(len(df.loc["x"]), 2)
            self.assertEqual(df.groupby("image").size().to_dict(), {"x": 2, "y": 1})
            self.assertEqual(len(df.merge(df[["image", "index"]], on=["image", "index"])), 3)

    def test_empty_results_have_the_same_kind_of_index(self):
        table = Pair(index=["image", "index"])
        for df in (table.get_df(target_indices=[("x", 1)], fill=False), table.load_saved_df()):
            self.assertEqual(len(df), 0)
            self.assertEqual(df.index.nlevels, 2)

    def test_summaries_are_indexed_by_the_group_label(self):
        df = pd.DataFrame(dict(group=["a", "a", "b"]))
        summary = enb.tables.SummaryTable(full_df=df, group_by="group").get_df()
        self.assertEqual(summary.loc["a", "group_size"], 2)


class Sizes(enb.Experiment):
    def column_check(self, sample, row):
        path, task = self.index_to_path_task(sample)
        assert (sample.file_path, sample.task_name) == (path, task.name) == tuple(sample)
        assert sample.task is task
        copy = dill.loads(dill.dumps(sample))
        assert copy == sample and copy.task == task and copy.file["size_bytes"] == sample.file["size_bytes"]
        return int(sample.file["size_bytes"])


class RecordingTask(enb.experiments.ExperimentTask):
    def apply(self, experiment, sample, row):
        row["applied_to"] = f"{sample.file_path}:{sample.task.param_dict['q']}"


class Applied(enb.Experiment):
    @enb.tables.column_function("applied_to")
    def set_applied_to(self, sample, row):
        assert row["applied_to"] is not None  # set by task.apply


class TestExperiment(ProjectCase):
    def setUp(self):
        super().setUp()
        self.tasks = [enb.experiments.ExperimentTask(dict(q=1)), enb.experiments.ExperimentTask(dict(q=2))]
        self.names = [t.name for t in self.tasks]

    def test_sample_and_index(self):
        exp = Sizes(tasks=self.tasks)
        df = exp.get_df()
        self.assertEqual(df.loc[("datasets/b.raw", self.names[0]), "check"], 2)
        self.assertEqual(sorted(df.index), [(p, t) for p in ("datasets/a.raw", "datasets/b.raw") for t in self.names])
        self.assertEqual(list(df.index.names), [None, None])
        self.assertEqual(exp.get_dataset_info_row(os.path.abspath("datasets/b.raw"))["size_bytes"], 2)
        self.assertEqual(exp.dataset_table_df.loc["datasets/a.raw", "size_bytes"], 1)

    def test_apply_receives_the_sample(self):
        exp = Applied(tasks=[RecordingTask(dict(q=7))])
        df = exp.get_df()
        self.assertEqual(sorted(df["applied_to"]), ["datasets/a.raw:7", "datasets/b.raw:7"])

    def test_files_and_tasks_select_rows(self):
        exp = Sizes(tasks=self.tasks)
        df = exp.get_df(files=[os.path.abspath("datasets/b.raw")], tasks=[self.tasks[1]])
        self.assertEqual(list(df.index), [("datasets/b.raw", self.names[1])])
        self.assertEqual(len(exp.load_saved_df()), 1)
        self.assertEqual(len(exp.get_df(tasks=self.names[0])), 2)
        self.assertEqual(len(exp.tasks), 2)
        with self.assertRaises(ValueError):
            exp.get_df(tasks=["no such task"])

    def test_target_indices_is_a_deprecated_alias_of_files(self):
        exp = Sizes(tasks=self.tasks)
        messages = []
        # Plain functions (not mocks): the logger is sent to the workers
        with mock.patch.object(enb.experiments, "_target_indices_deprecation_warned", False), \
                mock.patch.object(enb.logger, "warn", new=messages.append):
            for _ in range(2):
                self.assertEqual(len(exp.get_df(target_indices=["datasets/a.raw"])), 2)
            exp.fill(target_indices=["datasets/b.raw"])
        self.assertEqual(sum("target_indices" in str(m) for m in messages), 1)
        self.assertEqual(len(exp.load_saved_df()), 4)
        with self.assertRaises(ValueError):
            exp.get_df(files=["datasets/a.raw"], target_indices=["datasets/a.raw"])

    def test_all_returns_the_stored_rows(self):
        Sizes(tasks=self.tasks).get_df()
        exp = Sizes(tasks=self.tasks[:1])
        df = exp.get_df(fill=False, all=True)
        self.assertEqual(len(df), 4)
        self.assertEqual(df.loc[("datasets/b.raw", self.names[1]), "size_bytes"], 2)
        with self.assertRaises(ValueError):
            exp.get_df(all=True)
        with self.assertRaises(ValueError):
            exp.get_df(fill=False, all=True, tasks=self.names)

    def test_fill_and_overwrite(self):
        exp = Sizes(tasks=self.tasks)
        self.assertEqual(len(exp.get_df(fill=False)), 0)
        self.assertIsNone(exp.fill(tasks=self.tasks[0]))
        before = exp.get_df(fill=False)
        self.assertEqual(len(before), 2)
        after = exp.get_df(tasks=self.tasks[0], overwrite=True)
        self.assertTrue((after["row_updated"] > before["row_updated"]).all())


class TestFileTableArguments(ProjectCase):
    def test_file_tables_do_not_compute_with_render_only(self):
        """fill defaults to None (compute unless no_new_results) in all tables."""
        old = options.no_new_results
        options.no_new_results = True
        try:
            self.assertEqual(len(enb.datasets.FilePropertiesTable().get_df()), 0)
        finally:
            options.no_new_results = old
        self.assertEqual(len(enb.datasets.FilePropertiesTable().get_df()), 2)
        self.assertEqual(len(enb.datasets.FilePropertiesTable().get_df(fill=False, all=True)), 2)


if __name__ == '__main__':
    unittest.main()
