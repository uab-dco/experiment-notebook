#!/usr/bin/env python3
"""Tests for `dataset=` in the compression experiments: it behaves exactly as passing the same files as
`dataset_paths`, giving both is an error, cohorts and filters work, and `enb check` reports the dataset.

Each case runs a script in a temporary project folder (enb fixes the project root, the persistence folder and
the command-line options when it is imported).
"""
__author__ = "Miguel Hernández-Cabronero"

import glob
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

import numpy as np

import enb
from main_guard import guard

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_DIR = os.path.dirname(os.path.abspath(__file__))

EXPERIMENT_CLASSES = ["enb.compression.LosslessCompressionExperiment",
                      "enb.compression.GeneralLosslessExperiment",
                      "enb.compression.experiments.LossyCompressionExperiment"]

# The script is parametrized with the class, how the files are given, and where to store the table (JSON)
SCRIPT = """
import json
import sys
import enb
from codec_implementations import trivial_codecs

experiment_class = {experiment_class}
data = enb.Dataset("datasets", cohorts={{"scenes": "scenes/*.raw", "masks": "masks/*.raw"}})
codecs = [trivial_codecs.TrivialLosslessCodec(), trivial_codecs.OffsetLossyCodec(1)]
if "Lossless" in experiment_class.__name__:
    codecs = codecs[:1]
{body}
"""

SAME_TABLE_BODY = """
route = sys.argv[1]
if route == "dataset":
    experiment = experiment_class(codecs=codecs, dataset=data["scenes"])
    assert experiment.dataset_info_table.dataset is not None, "the properties table did not get the dataset"
else:
    experiment = experiment_class(codecs=codecs, dataset_paths=data["scenes"].files())
df = experiment.get_df()
columns = [c for c in ("file_path", "task_name", "corpus", "size_bytes", "width", "height", "component_count",
                       "bytes_per_sample", "compressed_size_bytes", "lossless_reconstruction")
           if c in df.columns]
df[columns].reset_index(drop=True).to_json("table.json")
json.dump(dict(indices=[[str(a), str(b)] for a, b in zip(df["file_path"], df["task_name"])],
               expected=[[str(a), str(b)] for a, b in experiment.expected_indices()],
               targets=sorted(experiment.target_file_paths)),
          open("meta.json", "w"))
"""


def make_project(folder, scenes=3, masks=2):
    """Create `datasets/scenes` and `datasets/masks` with raw images named with their geometry."""
    rng = np.random.default_rng(0)
    for subdir, count in (("scenes", scenes), ("masks", masks)):
        os.makedirs(os.path.join(folder, "datasets", subdir), exist_ok=True)
        for i in range(count):
            array = rng.integers(0, 256, size=(4 + i, 5, 2), dtype=np.uint8)  # (x, y, z) as dump_array_bsq expects
            name = f"{subdir[:2]}{i}-2x5x{4 + i}_u8be.raw"
            enb.datasets.dump_array_bsq(array=array, file_or_path=os.path.join(folder, "datasets", subdir, name))


def run_script(folder, text, *args, env=None):
    path = os.path.join(folder, "script.py")
    with open(path, "w", encoding="utf-8") as file:
        file.write(guard(text))
    return subprocess.run([sys.executable, path, *args], cwd=folder, capture_output=True, text=True, timeout=900,
                          env=dict(os.environ, PYTHONPATH=os.pathsep.join([ENB_ROOT, TEST_DIR]), **(env or {})),
                          check=False)


def persistence_listing(folder):
    """Names of what the persistence folder holds (the tables stored, not their contents)."""
    root = os.path.join(folder, "persistence")
    return sorted(os.path.relpath(p, root) for p in glob.glob(os.path.join(root, "*")))


class TestCompressionDataset(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "project")
        os.makedirs(self.folder)
        make_project(self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def script(self, experiment_class, body):
        return SCRIPT.format(experiment_class=experiment_class, body=body)

    def run_ok(self, text, *args, env=None):
        result = run_script(self.folder, text, *args, env=env)
        self.assertEqual(0, result.returncode, result.stdout[-1500:] + result.stderr[-1500:])
        return result

    def test_dataset_is_the_same_as_dataset_paths(self):
        for experiment_class in EXPERIMENT_CLASSES:
            with self.subTest(experiment_class=experiment_class):
                outputs = {}
                for route in ("dataset", "dataset_paths"):
                    folder = os.path.join(self.tmp.name, f"{experiment_class}-{route}")
                    os.makedirs(folder)
                    make_project(folder)
                    self.folder = folder
                    self.run_ok(self.script(experiment_class, SAME_TABLE_BODY), route)
                    with open(os.path.join(folder, "table.json"), encoding="utf-8") as file:
                        table = json.load(file)
                    with open(os.path.join(folder, "meta.json"), encoding="utf-8") as file:
                        meta = json.load(file)
                    outputs[route] = (table, meta, persistence_listing(folder))
                self.assertEqual(outputs["dataset_paths"][0], outputs["dataset"][0])
                self.assertEqual(outputs["dataset_paths"][1], outputs["dataset"][1])
                self.assertEqual(outputs["dataset_paths"][2], outputs["dataset"][2])
                table, meta, _ = outputs["dataset"]
                codec_names = set(task for _, task in meta["indices"])
                self.assertEqual(3, len(meta["targets"]))
                self.assertEqual(3 * len(codec_names), len(meta["indices"]))
                # same index values: paths relative to the project root
                for file_path, _ in meta["indices"]:
                    self.assertTrue(file_path.startswith("datasets/scenes/"), file_path)

    def test_giving_both_is_an_error(self):
        body = """
        for kwargs in (dict(dataset=data, dataset_paths=data.files()), dict(dataset=data["scenes"], dataset_paths=[])):
            try:
                experiment_class(codecs=codecs, **kwargs)
            except ValueError as ex:
                print("BOTH", "not both" in str(ex))
            else:
                print("BOTH no error")
        """
        for experiment_class in EXPERIMENT_CLASSES:
            with self.subTest(experiment_class=experiment_class):
                result = self.run_ok(self.script(experiment_class, textwrap.dedent(body)))
                self.assertEqual(2, result.stdout.count("BOTH True"), result.stdout)

    def test_cohorts_and_filters(self):
        body = """
        for name, given in (("all", data), ("masks", data["masks"]), ("filtered", data.select("scenes/sc1*.raw"))):
            experiment = experiment_class(codecs=codecs, dataset=given)
            df = experiment.get_df()
            print("ROWS", name, len(df), len(experiment.target_file_paths), sorted(set(df["corpus"])))
        """
        result = self.run_ok(self.script("enb.compression.LosslessCompressionExperiment", textwrap.dedent(body)))
        self.assertIn("ROWS all 5 5 ['masks', 'scenes']", result.stdout)
        self.assertIn("ROWS masks 2 2 ['masks']", result.stdout)
        self.assertIn("ROWS filtered 1 1 ['scenes']", result.stdout)

    def test_the_cohort_option_applies_to_the_dataset(self):
        body = """
        experiment = experiment_class(codecs=codecs, dataset=data)
        print("ROWS", len(experiment.get_df()))
        """
        result = self.run_ok(self.script("enb.compression.LosslessCompressionExperiment", textwrap.dedent(body)),
                             "--cohort", "masks")
        self.assertIn("ROWS 2", result.stdout)

    def test_file_properties_table_of_the_experiment_gets_the_dataset(self):
        body = """
        experiment = experiment_class(codecs=codecs, dataset=data["masks"])
        table = experiment.dataset_info_table
        print("TABLE", type(table).__name__, table.dataset is not None, len(table.dataset.files()))
        """
        for experiment_class in ("enb.compression.LosslessCompressionExperiment",
                                 "enb.compression.experiments.LossyCompressionExperiment"):
            result = self.run_ok(self.script(experiment_class, textwrap.dedent(body)))
            self.assertIn("TABLE ImagePropertiesTable True 2", result.stdout)

    def test_a_custom_properties_table_without_dataset_still_works(self):
        body = """
        class Old(enb.datasets.ImagePropertiesTable):
            def __init__(self, csv_support_path=None):  # written before dataset= existed
                super().__init__(csv_support_path=csv_support_path)
        experiment = experiment_class(codecs=codecs, dataset=data["masks"], dataset_info_table=Old())
        experiment_class_instance = experiment_class(codecs=codecs, dataset_paths=data["masks"].files())
        print("ROWS", len(experiment.get_df()), len(experiment_class_instance.get_df()))
        """
        result = self.run_ok(self.script("enb.compression.LosslessCompressionExperiment", textwrap.dedent(body)))
        self.assertIn("ROWS 2 2", result.stdout)

    def test_check_mode_lists_the_dataset_and_computes_nothing(self):
        body = """
        experiment = experiment_class(codecs=codecs, dataset=data)
        df = experiment.get_df()
        open("computed.txt", "w").write("yes")
        """
        for experiment_class in EXPERIMENT_CLASSES:
            with self.subTest(experiment_class=experiment_class):
                result = self.run_ok(self.script(experiment_class, textwrap.dedent(body)),
                                     env={enb._stages.CHECK_ENV: "1"})
                self.assertIn("scenes: 3 files", result.stdout)
                self.assertIn("masks: 2 files", result.stdout)
                self.assertFalse(os.path.exists(os.path.join(self.folder, "computed.txt")))
                self.assertEqual([], glob.glob(os.path.join(self.folder, "persistence", "*.parquet")))

    def test_analysis_of_the_experiment_reports_the_dataset(self):
        body = """
        experiment = experiment_class(codecs=codecs, dataset=data["scenes"])
        df = experiment.get_df()
        analysis = enb.Analysis(experiment)
        analysis.plot(enb.analysis.Histogram("compressed_size_bytes"))
        print("ANALYSIS_ROWS", len(analysis.get_df()))
        """
        result = self.run_ok(self.script("enb.compression.LosslessCompressionExperiment", textwrap.dedent(body)))
        self.assertIn("ANALYSIS_ROWS 3", result.stdout)
        # Under check mode, the script stops at the first computation and the dataset is reported
        result = self.run_ok(self.script("enb.compression.LosslessCompressionExperiment", textwrap.dedent(body)),
                             env={enb._stages.CHECK_ENV: "1"})
        self.assertIn("scenes: 3 files", result.stdout)


if __name__ == '__main__':
    unittest.main()
