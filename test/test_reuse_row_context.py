#!/usr/bin/env python3
"""Tests for the `reuse_row_context` option: enb's own tables and experiments must give the same results whether
the rows computed by a worker share one table object (default) or each receive an isolated copy.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import os
import re
import tempfile
import unittest

import numpy as np
import pandas as pd

import enb
import enb.atable as atable
import enb.experiment
import enb.sets
from enb import icompression
from enb.config import options
from enb.isets import dump_array_bsq
from codec_implementations import trivial_codecs

#: Columns that legitimately differ between runs
_NOISY = re.compile(r"time|memory|_kb|row_created|row_updated")


class OptionContext(unittest.TestCase):
    """Temporary dirs and options restored afterwards (two CPUs, so that workers process several rows)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = os.path.realpath(self._tmp.name)
        self.dataset_dir = os.path.join(self.tmp, "dataset")
        os.makedirs(self.dataset_dir)
        self._old = (options.persistence_dir, options.base_dataset_dir, options.cpu_limit,
                     options.base_tmp_dir, options.reuse_row_context)
        options.persistence_dir = os.path.join(self.tmp, "persistence")
        options.base_dataset_dir = self.dataset_dir
        options.cpu_limit = 2
        options.base_tmp_dir = self.tmp

    def tearDown(self):
        (options.persistence_dir, options.base_dataset_dir, options.cpu_limit,
         options.base_tmp_dir, options.reuse_row_context) = self._old
        self._tmp.cleanup()

    def make_images(self, count=6):
        rng = np.random.default_rng(1)
        paths = []
        for i in range(count):
            path = os.path.join(self.dataset_dir, f"img{i}-u8be-1x12x{10 + i}.raw")
            dump_array_bsq(rng.integers(0, 256, (10 + i, 12, 1), dtype=np.uint8), path)
            paths.append(path)
        return paths

    @staticmethod
    def stable(df):
        return df[[c for c in df.columns if not _NOISY.search(c)]]

    def assert_same(self, df_off, df_on):
        self.assertGreater(len(df_off), 1)
        self.assertEqual(list(df_off.index), list(df_on.index))
        pd.testing.assert_frame_equal(self.stable(df_off), self.stable(df_on))


class PlainExperiment(enb.experiment.Experiment):
    @atable.column_function("path_len", "task_param")
    def set_both(self, index, row):
        self.scratch = [index]  # reassigned in every call before being read
        row["path_len"] = len(self.scratch[0][0] if isinstance(self.scratch[0], tuple) else self.scratch[0])
        row["task_param"] = self.tasks_by_name[index[1]].param_dict["p"]


def experiment_class(base, reuse):
    return type(f"{base.__name__}_{reuse}", (base,), {"reuse_row_context": reuse})


class TestReuseGivesSameResults(OptionContext):
    def run_both(self, make):
        dfs = []
        for reuse in (False, True):
            dfs.append(make(reuse, os.path.join(self.tmp, f"p_{reuse}")))
        self.assert_same(*dfs)

    def test_plain_experiment(self):
        paths = self.make_images()
        tasks = [enb.experiment.ExperimentTask(param_dict=dict(p=p)) for p in (1, 2, 3)]

        def make(reuse, persistence):
            os.makedirs(persistence)
            return experiment_class(PlainExperiment, reuse)(
                tasks=tasks, dataset_paths=paths,
                csv_experiment_path=os.path.join(persistence, "e.csv"),
                csv_dataset_path=os.path.join(persistence, "d.csv")).get_df()
        self.run_both(make)

    def test_lossless_experiment_with_wrapper_codec(self):
        paths = self.make_images()

        def make(reuse, persistence):
            os.makedirs(persistence)
            codecs = [trivial_codecs.TrivialLosslessCodec(), trivial_codecs.TrivialCpWrapper()]
            return experiment_class(icompression.LosslessCompressionExperiment, reuse)(
                codecs=codecs, dataset_paths=paths,
                csv_experiment_path=os.path.join(persistence, "e.csv"),
                csv_dataset_path=os.path.join(persistence, "d.csv")).get_df()
        self.run_both(make)

    def test_lossy_experiment(self):
        paths = self.make_images()

        def make(reuse, persistence):
            os.makedirs(persistence)
            codecs = [trivial_codecs.OffsetLossyCodec(c) for c in (0, 1, 5)]
            return experiment_class(icompression.LossyCompressionExperiment, reuse)(
                codecs=codecs, dataset_paths=paths,
                csv_experiment_path=os.path.join(persistence, "e.csv"),
                csv_dataset_path=os.path.join(persistence, "d.csv")).get_df()
        self.run_both(make)

    def test_file_version_table(self):
        paths = [enb.atable.get_canonical_path(p) for p in self.make_images()]

        class VersionTable(enb.sets.FileVersionTable):
            def version(self, input_path, output_path, row):
                with open(input_path, "rb") as input_file, open(output_path, "wb") as output_file:
                    output_file.write(input_file.read()[::-1])

        def make(reuse, persistence):
            os.makedirs(persistence)
            table = type(f"VersionTable{reuse}", (VersionTable,), {"reuse_row_context": reuse})(
                version_base_dir=os.path.join(self.tmp, f"versioned_{reuse}"),
                original_base_dir=self.dataset_dir,
                csv_support_path=os.path.join(persistence, "v.csv"))
            return table.get_df(target_indices=paths)
        self.run_both(make)


class LeakyTable(atable.ATable):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.previous = []

    def column_seen_before(self, index, row):
        seen = len(self.previous)
        self.previous.append(index)
        return seen


class TestDocumentedDifference(OptionContext):
    def seen(self, reuse):
        table = type(f"Leaky{reuse}", (LeakyTable,), {"reuse_row_context": reuse})(index="i")
        return list(table.get_df(target_indices=list(range(8)), chunk_size=8)["seen_before"])

    def test_leaky_column_function(self):
        self.assertEqual(self.seen(False), [0] * 8)
        self.assertGreater(max(self.seen(True)), 0)


class TestOptionPrecedence(OptionContext):
    def table(self, class_value):
        return type("T", (LeakyTable,), {"reuse_row_context": class_value})(index="i")

    def test_default_is_true(self):
        self.assertIs(enb.config.options.reuse_row_context, True)
        self.assertTrue(LeakyTable(index="i").get_reuse_row_context())

    def test_option_used_when_class_does_not_set_it(self):
        for value in (True, False):
            options.reuse_row_context = value
            self.assertEqual(self.table(None).get_reuse_row_context(), value)

    def test_class_attribute_overrides_option(self):
        for option_value in (True, False):
            options.reuse_row_context = option_value
            self.assertTrue(self.table(True).get_reuse_row_context())
            self.assertFalse(self.table(False).get_reuse_row_context())

    def test_option_accepts_strings_and_isolates_rows(self):
        options.reuse_row_context = "False"
        self.assertIs(options.reuse_row_context, False)
        table = LeakyTable(index="i")
        self.assertEqual(list(table.get_df(target_indices=list(range(6)), chunk_size=6)["seen_before"]), [0] * 6)
        options.reuse_row_context = "true"
        self.assertIs(options.reuse_row_context, True)


if __name__ == '__main__':
    unittest.main()
