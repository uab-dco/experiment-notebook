#!/usr/bin/env python3
"""Tests for the automatic `cohort` column of the tables built from an enb.Dataset with named cohorts.

Each case runs a script in a temporary project folder (enb fixes the project root, the persistence folder and the
command-line options when it is imported).
"""
__author__ = "Miguel Hernández-Cabronero"

import glob
import json
import os
import subprocess
import sys
import tempfile
import unittest

import enb
from main_guard import guard

from test_compression_dataset import make_project as make_compression_project

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_DIR = os.path.dirname(os.path.abspath(__file__))

# argv[1]: the cohorts (JSON dict, or "none"), argv[2]: how the table is given the dataset
TABLE_SCRIPT = """
import json
import os
import sys
import enb

class T(enb.Table):
    def column_size(self, index, row):
        with open("counter.txt", "a") as file:
            file.write("x")
        return os.path.getsize(index)
%(extra_columns)s
cohorts = None if sys.argv[1] == "none" else json.loads(sys.argv[1])
data = enb.Dataset("datasets", cohorts=cohorts)
dataset = data[sys.argv[2]] if sys.argv[2] not in ("dataset", "no_dataset") else data
table = T(dataset=None if sys.argv[2] == "no_dataset" else dataset)
df = table.get_df()
stored = table.load_saved_df(run_sanity_checks=False)
json.dump(dict(
    columns=list(df.columns),
    by_file={os.path.basename(f): c for f, c in zip(df["index"], df["cohort"])} if "cohort" in df else None,
    stored={os.path.basename(str(i[0] if isinstance(i, tuple) else i)): c
            for i, c in zip(stored["index"], stored["cohort"])} if "cohort" in stored else None,
    row_created=dict(zip([os.path.basename(f) for f in df["index"]], df["row_created"])),
    declared=list(table.column_to_properties),
    class_declared=list(T.column_to_properties)), open("result.json", "w"))
%(tail)s
"""

SCENES = {"scenes": "scenes/*.raw"}
TWO = {"scenes": "scenes/*.raw", "small": "*/[am].raw"}  # a.raw is in both cohorts
SWAPPED = {"small": "*/[am].raw", "scenes": "scenes/*.raw"}


class CohortColumnCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name
        for name in ("scenes/a.raw", "scenes/b.raw", "masks/m.raw"):
            path = os.path.join(self.folder, "datasets", name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as file:
                file.write(os.urandom(100 + 10 * len(name)))

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, text, *args):
        path = os.path.join(self.folder, "script.py")
        with open(path, "w", encoding="utf-8") as file:
            file.write(guard(text))
        result = subprocess.run([sys.executable, path, *args], cwd=self.folder, capture_output=True, text=True,
                                timeout=900, check=False,
                                env=dict(os.environ, PYTHONPATH=os.pathsep.join([ENB_ROOT, TEST_DIR])))
        self.assertEqual(0, result.returncode, result.stdout[-2000:] + result.stderr[-2000:])
        return result

    def table_run(self, cohorts, how="dataset", extra_columns="", tail="", *options):
        self.run_script(TABLE_SCRIPT % dict(extra_columns=extra_columns, tail=tail),
                        "none" if cohorts is None else json.dumps(cohorts), how, *options)
        with open(os.path.join(self.folder, "result.json"), encoding="utf-8") as file:
            return json.load(file)

    def counter(self):
        try:
            with open(os.path.join(self.folder, "counter.txt"), encoding="utf-8") as file:
                return len(file.read())
        except FileNotFoundError:
            return 0

    def figures(self):
        found = []
        for base, _, names in os.walk(os.path.join(self.folder, "output")):
            found += [os.path.join(base, n) for n in names if n.endswith(".png")]
        return sorted(found)


class TestCohortColumnTable(CohortColumnCase):
    def test_values_per_cohort_and_the_first_cohort_of_a_shared_file(self):
        result = self.table_run(TWO)
        # One row per file: a.raw is in two cohorts, it gets the first one (in declaration order)
        self.assertEqual(dict(zip(("a.raw", "b.raw"), ("scenes", "scenes")), **{"m.raw": "small"}),
                         result["by_file"])
        self.assertEqual(result["by_file"], result["stored"])
        self.assertEqual(3, len(result["by_file"]))
        self.assertIn("cohort", result["declared"])

    def test_no_explicit_cohorts_adds_no_column(self):
        for cohorts in (None,):
            result = self.table_run(cohorts)
            self.assertNotIn("cohort", result["columns"])
            self.assertNotIn("cohort", result["declared"])
        result = self.table_run(SCENES, "no_dataset")
        self.assertNotIn("cohort", result["columns"])

    def test_the_column_belongs_to_the_instance_not_to_the_class(self):
        result = self.table_run(SCENES)
        self.assertIn("cohort", result["declared"])
        self.assertNotIn("cohort", result["class_declared"])

    def test_a_user_column_named_cohort_wins(self):
        extra = """
    def column_cohort(self, index, row):
        return "mine"
"""
        result = self.table_run(TWO, extra_columns=extra)
        self.assertEqual({"mine"}, set(result["by_file"].values()))
        self.assertEqual(1, result["declared"].count("cohort"))

    def test_a_cohort_object_gives_its_name_to_all_rows(self):
        result = self.table_run(TWO, how="small")
        self.assertEqual({"m.raw": "small", "a.raw": "small"}, result["by_file"])
        result = self.table_run(TWO, how="scenes")
        self.assertEqual({"a.raw": "scenes", "b.raw": "scenes"}, result["by_file"])

    def test_the_cohort_option(self):
        result = self.table_run(TWO)
        self.assertEqual("scenes", result["by_file"]["a.raw"])
        # --cohort small: only its files, and the first of the selected cohorts is the cohort of a file
        self.run_script(TABLE_SCRIPT % dict(extra_columns="", tail=""), json.dumps(TWO), "dataset",
                        "--cohort", "small")
        with open(os.path.join(self.folder, "result.json"), encoding="utf-8") as file:
            result = json.load(file)
        self.assertEqual({"a.raw": "small", "m.raw": "small"}, result["by_file"])
        self.run_script(TABLE_SCRIPT % dict(extra_columns="", tail=""), json.dumps(TWO), "dataset",
                        "--cohort", "scenes,small")
        with open(os.path.join(self.folder, "result.json"), encoding="utf-8") as file:
            result = json.load(file)
        self.assertEqual({"a.raw": "scenes", "b.raw": "scenes", "m.raw": "small"}, result["by_file"])

    def test_the_column_is_stored_and_added_to_an_old_store_without_computing_the_rest(self):
        result = self.table_run(None)
        self.assertNotIn("cohort", result["columns"])
        self.assertEqual(3, self.counter())
        created = result["row_created"]
        # The same table, now from a dataset with cohorts: only the new column is computed for the stored rows
        result = self.table_run(TWO)
        self.assertEqual(3, self.counter())
        self.assertEqual(created, result["row_created"])
        self.assertEqual("scenes", result["stored"]["a.raw"])
        self.assertEqual(result["by_file"], result["stored"])
        # And nothing is computed in the next run
        result = self.table_run(TWO)
        self.assertEqual(3, self.counter())
        self.assertEqual(created, result["row_created"])
        self.assertEqual("small", result["by_file"]["m.raw"])


class TestCohortRedefinitions(CohortColumnCase):
    """The cohorts that were stored never stay stale: the new definition is applied in the next run, and only the
    cohort column of the rows that changed is computed again."""

    def check_run(self, cohorts, expected, created):
        result = self.table_run(cohorts)
        self.assertEqual(expected, result["by_file"])
        self.assertEqual(expected, {f: c for f, c in result["stored"].items() if f in expected},
                         "the stored values must follow the new definition")
        self.assertEqual(3, self.counter(), "the other columns must not be computed again")
        self.assertEqual({f: c for f, c in created.items() if f in expected}, result["row_created"])

    def test_redefining_the_cohorts_between_runs(self):
        first = self.table_run(TWO)
        created = first["row_created"]
        self.assertEqual({"a.raw": "scenes", "b.raw": "scenes", "m.raw": "small"}, first["by_file"])
        # a changed glob: m.raw leaves the dataset (its stored row is not part of the table)
        self.check_run({"scenes": "scenes/*.raw", "small": "*/[ab].raw"},
                       {"a.raw": "scenes", "b.raw": "scenes"}, created)
        self.check_run({"scenes": "scenes/a.raw", "small": "*/[bm].raw"},
                       {"a.raw": "scenes", "b.raw": "small", "m.raw": "small"}, created)
        # reordered: the first cohort that has the file wins
        self.check_run({"small": "*/[bm].raw", "scenes": "scenes/*.raw"},
                       {"a.raw": "scenes", "b.raw": "small", "m.raw": "small"}, created)
        self.check_run(SWAPPED, {"a.raw": "small", "b.raw": "scenes", "m.raw": "small"}, created)
        # a renamed cohort
        self.check_run({"tiny": "*/[am].raw", "scenes": "scenes/*.raw"},
                       {"a.raw": "tiny", "b.raw": "scenes", "m.raw": "tiny"}, created)
        # an added cohort, declared first: it takes the files that it has
        self.check_run({"b_only": "*/b.raw", "tiny": "*/[am].raw", "scenes": "scenes/*.raw"},
                       {"a.raw": "tiny", "b.raw": "b_only", "m.raw": "tiny"}, created)
        # and back to the beginning
        self.check_run(TWO, first["by_file"], created)

    def test_unchanged_cohorts_compute_nothing_and_store_the_same(self):
        first = self.table_run(TWO)
        self.check_run(TWO, first["by_file"], first["row_created"])
        self.check_run(TWO, first["by_file"], first["row_created"])

    def test_without_filling_the_rows_show_the_current_cohorts(self):
        self.table_run(TWO)
        text = """
        import json
        import os
        import sys
        import enb

        class T(enb.Table):
            def column_size(self, index, row):
                return os.path.getsize(index)

        data = enb.Dataset("datasets", cohorts=json.loads(sys.argv[1]))
        df = T(dataset=data).get_df(fill=False)
        json.dump({os.path.basename(f): c for f, c in zip(df["index"], df["cohort"])}, open("nofill.json", "w"))
        """
        self.run_script(text, json.dumps(SWAPPED))
        with open(os.path.join(self.folder, "nofill.json"), encoding="utf-8") as file:
            self.assertEqual({"a.raw": "small", "b.raw": "scenes", "m.raw": "small"}, json.load(file))

    def test_the_plots_use_the_new_values(self):
        plot = """
analysis = enb.Analysis(table)
assert "cohort" in analysis.available_columns(), analysis.available_columns()
analysis.plot(enb.analysis.Boxplot("size", group_by="cohort"))
analysis.plot(enb.analysis.Histogram("size", facet_by="cohort", where="cohort != 'ignored'"))
"""
        self.table_run(TWO, tail=plot)
        with open(os.path.join(self.folder, "result.json"), encoding="utf-8") as file:
            self.assertIn("cohort", json.load(file)["columns"])
        first_figures = self.figures()
        self.assertGreaterEqual(len(first_figures), 2, first_figures)
        # The latest table is what is plotted: the group names come from the redefined cohorts
        self.table_run(SWAPPED, tail=plot)
        self.assertGreaterEqual(len(self.figures()), 2)
        result = self.table_run(SWAPPED)
        self.assertEqual({"a.raw": "small", "b.raw": "scenes", "m.raw": "small"}, result["stored"])


EXPERIMENT_SCRIPT = """
import json
import os
import sys
import enb
from codec_implementations import trivial_codecs

cohorts = json.loads(sys.argv[1])
data = enb.Dataset("datasets", cohorts=cohorts)
experiment = enb.compression.LosslessCompressionExperiment(
    codecs=[trivial_codecs.TrivialLosslessCodec()], dataset=data)
df = experiment.get_df()
json.dump(dict(columns=list(df.columns),
               by_file={os.path.basename(f): c for f, c in zip(df["file_path"], df["cohort"])},
               redundant_cohort=list(df.columns).count("cohort"),
               info_table_has_it=bool(experiment.dataset_info_table._auto_cohort_column),
               experiment_table_has_it=bool(experiment._auto_cohort_column),
               joined="cohort" in experiment.joined_column_to_properties,
               stored=sorted(os.listdir(os.path.join("output", "persistence")))), open("result.json", "w"))
"""


class TestCohortColumnExperiments(CohortColumnCase):
    def setUp(self):
        super().setUp()
        # Raw images with their geometry in the name, as the compression experiments need
        for path in glob.glob(os.path.join(self.folder, "datasets", "*", "*")):
            os.remove(path)
        make_compression_project(self.folder, scenes=2, masks=1)

    def experiment_run(self, cohorts):
        self.run_script(EXPERIMENT_SCRIPT, json.dumps(cohorts))
        with open(os.path.join(self.folder, "result.json"), encoding="utf-8") as file:
            return json.load(file)

    def test_compression_experiment_gets_the_column_through_its_file_properties_table(self):
        cohorts = {"scenes": "scenes/*.raw", "everything": "*/*.raw"}
        result = self.experiment_run(cohorts)
        self.assertEqual({"sc0-2x5x4_u8be.raw": "scenes", "sc1-2x5x5_u8be.raw": "scenes",
                          "ma0-2x5x4_u8be.raw": "everything"}, result["by_file"])
        self.assertEqual(1, result["redundant_cohort"])
        self.assertTrue(result["info_table_has_it"])
        self.assertFalse(result["experiment_table_has_it"])
        self.assertTrue(result["joined"])
        # Redefined: the file properties table follows the new definition, the experiment rows are not computed again
        cohorts = {"masks": "masks/*.raw", "scenes": "scenes/*.raw", "everything": "*/*.raw"}
        result = self.experiment_run(cohorts)
        self.assertEqual({"sc0-2x5x4_u8be.raw": "scenes", "sc1-2x5x5_u8be.raw": "scenes",
                          "ma0-2x5x4_u8be.raw": "masks"}, result["by_file"])

    def test_without_cohorts_there_is_no_column(self):
        text = EXPERIMENT_SCRIPT.replace('cohorts = json.loads(sys.argv[1])', 'cohorts = None').replace(
            'by_file={os.path.basename(f): c for f, c in zip(df["file_path"], df["cohort"])},', 'by_file=None,')
        self.run_script(text, "x")
        with open(os.path.join(self.folder, "result.json"), encoding="utf-8") as file:
            result = json.load(file)
        self.assertNotIn("cohort", result["columns"])
        self.assertFalse(result["info_table_has_it"])

    def test_a_properties_table_without_the_dataset_leaves_the_column_to_the_experiment(self):
        text = EXPERIMENT_SCRIPT.replace(
            "dataset=data)", "dataset=data, dataset_info_table=enb.datasets.ImagePropertiesTable())").replace(
            'zip(df["file_path"], df["cohort"])', 'zip(df["file_path"], df["cohort"])')
        self.run_script(text, json.dumps({"scenes": "scenes/*.raw", "masks": "masks/*.raw"}))
        with open(os.path.join(self.folder, "result.json"), encoding="utf-8") as file:
            result = json.load(file)
        self.assertTrue(result["experiment_table_has_it"])
        self.assertEqual({"scenes", "masks"}, set(result["by_file"].values()))
        self.assertEqual(1, result["redundant_cohort"])


class TestCohortColumnInternals(unittest.TestCase):
    def test_dataset_cohort_names(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("x/a.raw", "y/b.raw"):
                os.makedirs(os.path.join(folder, os.path.dirname(name)), exist_ok=True)
                with open(os.path.join(folder, name), "wb") as file:
                    file.write(b"1")
            data = enb.Dataset(folder, cohorts={"first": "x/*.raw", "all": "*/*.raw"})
            names = data.cohort_names()
            self.assertEqual(["first", "all"], [names[enb.tables.get_canonical_path(os.path.join(folder, n))]
                                                for n in ("x/a.raw", "y/b.raw")])
            self.assertEqual({"all"}, set(data["all"].cohort_names().values()))
            self.assertTrue(data["all"].has_cohorts)
            self.assertFalse(enb.Dataset(folder)["all"].has_cohorts)


if __name__ == '__main__':
    unittest.main()
