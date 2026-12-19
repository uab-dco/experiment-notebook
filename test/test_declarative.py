#!/usr/bin/env python3
"""Tests for enb.analysis: Dataset and cohorts, plot specs, Analysis with transforms, the automatic run at exit, the
tables that were computed by hand are not computed again, and `enb check`."""
__author__ = "Miguel Hernández-Cabronero"

import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

import enb

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Sizes(enb.Table):
    def column_size(self, index, row):
        return os.path.getsize(os.path.join(enb.config.options.project_root, index))


class TestDataset(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "datasets")
        for name in ("raw/a.raw", "raw/b.raw", "raw/sub/c.raw", "mask1/m.raw", "mask2/n.raw", "raw/.hidden.raw"):
            path = os.path.join(self.root, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as file:
                file.write(b"12345")

    def tearDown(self):
        self.tmp.cleanup()

    def names(self, paths):
        return [os.path.relpath(p, self.root) for p in paths]

    def test_no_cohorts_is_everything_but_hidden_files(self):
        data = enb.Dataset(self.root)
        self.assertEqual(["mask1/m.raw", "mask2/n.raw", "raw/a.raw", "raw/b.raw", "raw/sub/c.raw"],
                         self.names(data.abspaths()))
        self.assertEqual(5, len(data))

    def test_cohorts_and_select(self):
        data = enb.Dataset(self.root, cohorts={"scenes": "raw/**/*.raw", "masks": "mask*/**/*.raw"})
        self.assertEqual(["raw/a.raw", "raw/b.raw", "raw/sub/c.raw"], self.names(data["scenes"].abspaths()))
        self.assertEqual(["mask1/m.raw", "mask2/n.raw"], self.names(data.cohort("masks").abspaths()))
        self.assertEqual(["mask2/n.raw"], self.names(data.select("mask2/*").abspaths()))
        self.assertEqual("masks", data.cohort_of(os.path.join(self.root, "mask1", "m.raw")))
        with self.assertRaises(enb.datasets.DatasetError):
            data.cohort("missing")

    def test_cohorts_from_iterables_and_functions(self):
        import pathlib
        calls = []

        def catalog():
            calls.append(1)
            return ["mask1/m.raw", pathlib.Path("mask2") / "n.raw"]

        data = enb.Dataset(self.root, cohorts={
            "a_list": ["raw/a.raw", "raw/b.raw"],
            "a_generator": (f"raw/{name}.raw" for name in ("a", "b")),
            "a_set": {"raw/sub/c.raw"},
            "mixed": ["raw/a.raw", "mask1/*.raw"],
            "explicit_hidden": [os.path.join(self.root, "raw", ".hidden.raw")],
            "from_function": catalog})
        self.assertEqual(["raw/a.raw", "raw/b.raw"], self.names(data["a_list"].abspaths()))
        generator_cohort = data["a_generator"]
        self.assertEqual(["raw/a.raw", "raw/b.raw"], self.names(generator_cohort.abspaths()))
        self.assertEqual(["raw/a.raw", "raw/b.raw"], self.names(generator_cohort.abspaths()))  # read only once
        self.assertEqual(["raw/sub/c.raw"], self.names(data["a_set"].abspaths()))
        self.assertEqual(["mask1/m.raw", "raw/a.raw"], self.names(data["mixed"].abspaths()))
        self.assertEqual(["raw/.hidden.raw"], self.names(data["explicit_hidden"].abspaths()))
        self.assertEqual(["mask1/m.raw", "mask2/n.raw"], self.names(data["from_function"].abspaths()))
        self.assertTrue(calls)

    def test_check_reports_counts_and_empty_cohorts(self):
        data = enb.Dataset(self.root, cohorts={"scenes": "raw/*.raw"})
        self.assertEqual({"scenes": 2}, data.check()["counts"])
        bad = enb.Dataset(self.root, cohorts={"ok": "raw/*.raw", "none": "nothing/*"})
        with self.assertRaisesRegex(enb.datasets.DatasetError, "none"):
            bad.check()
        with self.assertRaises(enb.datasets.DatasetError):
            enb.Dataset(os.path.join(self.root, "absent")).check()

    def test_the_cohort_option_restricts_the_dataset_as_a_whole(self):
        data = enb.Dataset(self.root, cohorts={"scenes": "raw/**/*.raw", "masks": "mask*/**/*.raw"})
        previous = enb.config.options.cohort
        try:
            enb.config.options.cohort = "masks"
            self.assertEqual(["mask1/m.raw", "mask2/n.raw"], self.names(data.abspaths()))
            self.assertEqual({"masks": 2}, data.check()["counts"])
            # a cohort chosen in the code is not affected
            self.assertEqual(3, len(data["scenes"].abspaths()))
            enb.config.options.cohort = "scenes, masks"
            self.assertEqual(5, len(data))
            enb.config.options.cohort = "nothing"
            with self.assertRaisesRegex(enb.datasets.DatasetError, "no cohort 'nothing'.*'scenes', 'masks'"):
                data.files()
        finally:
            enb.config.options.cohort = previous
        self.assertEqual(5, len(data))

    def test_quick_limits_the_files(self):
        data = enb.Dataset(self.root)
        saved = enb.config.options.quick
        try:
            enb.config.options.quick = 2
            self.assertEqual(2, len(data.files()))
        finally:
            enb.config.options.quick = saved

    def test_experiments_accept_a_dataset_or_a_cohort(self):
        data = enb.Dataset(self.root, cohorts={"scenes": "raw/*.raw"})

        class Task(enb.experiments.ExperimentTask):
            pass

        experiment = enb.Experiment(tasks=[Task()], dataset_paths=data["scenes"])
        self.assertEqual(2, len(experiment.target_file_paths))

    def test_a_table_with_a_dataset_computes_its_files_by_default(self):
        data = enb.Dataset(self.root, cohorts={"scenes": "raw/*.raw", "masks": "mask*/*.raw"})
        self.assertEqual(2, len(Sizes(dataset=data["scenes"], persist=False).get_df()))
        self.assertEqual(4, len(Sizes(dataset=data, persist=False).get_df()))


class TestPlotSpecs(unittest.TestCase):
    def test_columns_are_validated(self):
        with self.assertRaises(ValueError):
            enb.analysis.Scatter("x", "y", "z")
        with self.assertRaises(ValueError):
            enb.analysis.Colormap("x", "y")
        with self.assertRaises(ValueError):
            enb.analysis.Boxplot()
        self.assertEqual([("x", "y")], enb.analysis.Scatter("x", "y").target_columns)
        self.assertEqual(["a", "b"], enb.analysis.Boxplot("a", "b").target_columns)

    def test_a_transform_can_be_a_function(self):
        import pandas as pd
        analysis = enb.Analysis(df=pd.DataFrame({"a": [1, 2, 3, 4], "b": [1, 4, 9, 16]}))
        analysis.transform("big", lambda df: df[df.a > 1])
        analysis.plot(enb.analysis.Scatter("a", "b"), transform=lambda df: df[df.a > 2])
        analysis.plot(enb.analysis.Scatter("a", "b"), transform=["big", lambda df: df[df.a < 4]])
        analysis.done = True  # not to be run at exit
        self.assertEqual([3, 4], list(analysis.get_df(analysis.plots[0][1]).a))
        self.assertEqual([2, 3], list(analysis.get_df(analysis.plots[1][1]).a))
        with self.assertRaisesRegex(KeyError, "or pass a function"):
            analysis.plot(enb.analysis.Scatter("a", "b"), transform="nothing")

    def test_analysis_needs_data_and_known_transforms(self):
        with self.assertRaises(ValueError):
            enb.Analysis()
        import pandas as pd
        analysis = enb.Analysis(df=pd.DataFrame({"a": [1, 2, 3]}))
        analysis.done = True  # not to be run at exit
        analysis.transform("big", lambda df: df[df.a > 1])
        self.assertEqual([2, 3], list(analysis.get_df("big").a))
        self.assertEqual([3], list(analysis.transform("bigger", lambda df: df[df.a > 2]).get_df(["big", "bigger"]).a))
        with self.assertRaises(KeyError):
            analysis.plot(enb.analysis.Histogram("a"), transform="unknown")
        with self.assertRaises(TypeError):
            analysis.plot("not a spec")


def run_script(folder, text, *args, env=None):
    path = os.path.join(folder, "script.py")
    with open(path, "w", encoding="utf-8") as file:
        file.write(textwrap.dedent(text))
    return subprocess.run([sys.executable, path, *args], cwd=folder, capture_output=True, text=True, timeout=600,
                          env=dict(os.environ, PYTHONPATH=ENB_ROOT, **(env or {})), check=False)


SCRIPT = """
import enb

class T(enb.Table):
    def column_size(self, index, row):
        with open("counter.txt", "a") as file:
            file.write("x")
        return len(open(index, "rb").read())

    def column_half(self, index, row):
        return row["size"] / 2

    def column_kind(self, index, row):
        return "mask" if "mask" in index else "scene"

data = enb.Dataset("datasets", cohorts={"scenes": "raw/*.raw", "masks": "mask*/*.raw"})
table = T()
%s
analysis = enb.Analysis(table)
analysis.transform("big", lambda df: df[df["size"] > 2000])
analysis.plot(enb.analysis.Scatter("size", "half", group_by="kind"), transform="big")
analysis.plot(enb.analysis.Boxplot("size", group_by="kind", baseline="scene"))
analysis.plot(enb.analysis.Histogram("half", where="size < 5000"))
%s
"""


class TestRunningScripts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name
        for name, size in (("raw/a.raw", 3000), ("raw/b.raw", 4000), ("mask1/m.raw", 1000), ("mask1/n.raw", 6000)):
            path = os.path.join(self.folder, "datasets", name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as file:
                file.write(os.urandom(size))

    def tearDown(self):
        self.tmp.cleanup()

    def counter(self):
        with open(os.path.join(self.folder, "counter.txt")) as file:
            return len(file.read())

    def figures(self):
        found = []
        for base, _, names in os.walk(os.path.join(self.folder, "output")):
            found += [n for n in names if n.endswith(".png")]
        return sorted(found)

    def test_the_analysis_runs_at_exit_and_the_table_is_computed_once(self):
        result = run_script(self.folder, SCRIPT % ("", ""))
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertEqual(4, self.counter())
        self.assertEqual(3, len(self.figures()), self.figures())

    def test_a_table_computed_by_hand_is_not_computed_again(self):
        result = run_script(self.folder, SCRIPT % ("df = table.get_df()\nprint('rows', len(df))", ""))
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertIn("rows 4", result.stdout)
        # the analysis uses the table computed by hand: nothing is computed twice
        self.assertEqual(4, self.counter())
        self.assertEqual(3, len(self.figures()))

    def test_a_script_that_fails_does_not_run_the_analysis(self):
        result = run_script(self.folder, SCRIPT % ("", "raise RuntimeError('boom')"))
        self.assertNotEqual(0, result.returncode)
        self.assertEqual([], self.figures())

    def test_dict_lines_with_extra_elements_and_a_custom_function(self):
        text = """
import enb

class T(enb.Table):
    @enb.tables.column_function(enb.tables.ColumnProperties("profile", has_dict_values=True), "kind")
    def set_profile(self, index, row):
        data = open(index, "rb").read()
        row["profile"] = {1: len(data) / 1000, 2: len(data) / 2000, 3: len(data) / 4000}
        row["kind"] = "mask" if "mask" in index else "scene"

table = T(dataset=enb.Dataset("datasets"))
analysis = enb.Analysis(table)
def modify(ax):  # runs in a worker process, one call per subplot
    with open("calls.txt", "a") as file:
        file.write("x")
    ax.annotate("note", xy=(1, 3), xytext=(2, 4), arrowprops=dict(arrowstyle="->"))
    ax.figure.savefig("modified.png")
analysis.plot(enb.analysis.Line("profile", group_by="kind", combine_groups=False,
                        extra=[enb.analysis.HorizontalLine(2.0),
                               enb.analysis.ScatterData(x_values=[1, 2], y_values=[3, 1], label="marks"),
                               enb.analysis.Custom(modify)]))
enb.run_stage()
"""
        result = run_script(self.folder, text)
        self.assertEqual(0, result.returncode, result.stdout[-1500:] + result.stderr[-1500:])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "modified.png")))
        with open(os.path.join(self.folder, "calls.txt"), encoding="utf-8") as file:
            self.assertEqual("xx", file.read())  # one call per group (subplot)
        self.assertEqual(1, len(self.figures()))

    def test_plain_tables_persist_automatically(self):
        text = """
import enb
class T(enb.Table):
    def column_size(self, index, row):
        open("counter.txt", "a").write("x")
        return len(open(index, "rb").read())
data = enb.Dataset("datasets", cohorts={"scenes": "raw/*.raw"})
print(T(dataset=data).get_df().shape)
class Never(enb.Table):
    def column_size(self, index, row):
        open("never.txt", "a").write("x")
        return 1
Never(dataset=data, persist=False).get_df()
"""
        for _ in range(2):
            result = run_script(self.folder, text)
            self.assertEqual(0, result.returncode, result.stdout[-800:] + result.stderr[-800:])
        self.assertEqual(2, self.counter())  # computed once for the two files, then loaded
        with open(os.path.join(self.folder, "never.txt")) as file:
            self.assertEqual(4, len(file.read()))  # not stored: computed in both runs
        self.assertTrue(os.path.isdir(os.path.join(self.folder, "output", "persistence", "T.parquet")))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "output", "persistence", "Never.parquet")))

    def test_experiment_and_file_properties_take_the_dataset(self):
        text = """
import enb
class Task(enb.experiments.ExperimentTask):
    def __init__(self, k):
        super().__init__(param_dict=dict(k=k))
class E(enb.Experiment):
    @enb.tables.column_function("double")
    def set_double(self, index, row):
        row["double"] = 2 * enb.tables.get_canonical_path(index[0]).count("a")
data = enb.Dataset("datasets", cohorts={"scenes": "raw/*.raw", "masks": "mask1/*.raw"})
print("EXPERIMENT", E([Task(1)], dataset=data["masks"]).get_df().shape)
print("PROPERTIES", enb.datasets.FilePropertiesTable(dataset=data["scenes"]).get_df().shape)
try:
    E([Task(1)], dataset=data, dataset_paths=["x"])
except ValueError as ex:
    print("BOTH", "not both" in str(ex))
"""
        result = run_script(self.folder, text)
        self.assertEqual(0, result.returncode, result.stdout[-800:] + result.stderr[-800:])
        self.assertIn("EXPERIMENT (2,", result.stdout)
        self.assertIn("PROPERTIES (2,", result.stdout)
        self.assertIn("BOTH True", result.stdout)

    def test_settings_report_themselves(self):
        text = """
import enb
data = enb.Dataset("datasets", cohorts={"scenes": "raw/*.raw", "masks": "mask1/*.raw"})
settings = enb.settings()
print(settings)
assert settings.as_dict()["datasets"]["datasets"] == {"scenes": 2}, settings.as_dict()  # --cohort scenes
import os
assert os.path.expanduser("~") not in str(settings)
"""
        result = run_script(self.folder, text, "--cohort", "scenes")
        self.assertEqual(0, result.returncode, result.stdout[-800:] + result.stderr[-800:])
        self.assertIn("datasets: scenes 2", result.stdout)
        self.assertIn("cohort scenes", result.stdout)

    def test_the_cohort_option_from_the_command_line(self):
        text = """
import enb
data = enb.Dataset("datasets", cohorts={"scenes": "raw/*.raw", "masks": "mask*/*.raw"})
open("count.txt", "w").write(str(len(data)))
"""
        result = run_script(self.folder, text, "--cohort", "masks")
        self.assertEqual(0, result.returncode, result.stdout[-800:] + result.stderr[-800:])
        with open(os.path.join(self.folder, "count.txt"), encoding="utf-8") as file:
            self.assertEqual("2", file.read())
        result = run_script(self.folder, text, "--cohort", "scenes,masks")
        with open(os.path.join(self.folder, "count.txt"), encoding="utf-8") as file:
            self.assertEqual("4", file.read())

    def test_a_failing_analysis_at_exit_makes_the_script_fail(self):
        text = (SCRIPT % ("", "")).replace('enb.analysis.Histogram("half", where="size < 5000")', 'enb.analysis.Histogram("missing")')
        result = run_script(self.folder, text)
        self.assertNotEqual(0, result.returncode)

    def test_run_stage_can_be_called_and_runs_once(self):
        result = run_script(self.folder, SCRIPT % ("", "enb.run_stage()\nprint('after run_stage')"))
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertEqual(3, len(self.figures()))

    def test_check_mode_stops_before_computing_and_reports_the_datasets(self):
        result = run_script(self.folder, SCRIPT % ("df = table.get_df(target_indices=data.files())", ""),
                            env={enb._stages.CHECK_ENV: "1"})
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertIn("scenes: 2 files", result.stdout)
        self.assertIn("masks: 2 files", result.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "counter.txt")))
        self.assertEqual([], self.figures())

    def test_check_mode_fails_on_an_empty_cohort(self):
        text = SCRIPT.replace('"raw/*.raw"', '"nothing/*.raw"') % ("df = table.get_df()", "")
        result = run_script(self.folder, text, env={enb._stages.CHECK_ENV: "1"})
        self.assertNotEqual(0, result.returncode)
        self.assertIn("ERROR", result.stdout)

    def test_enb_check_command(self):
        with open(os.path.join(self.folder, "s0_stage.py"), "w", encoding="utf-8") as file:
            file.write(textwrap.dedent(SCRIPT % ("df = table.get_df()", "")))
        result = subprocess.run([sys.executable, "-m", "enb", "check"], cwd=self.folder, capture_output=True,
                                text=True, env=dict(os.environ, PYTHONPATH=ENB_ROOT), timeout=600, check=False)
        output = result.stdout
        self.assertEqual(0, result.returncode, output + result.stderr)
        self.assertIn("scenes: 2 files", output)
        self.assertIn("1 of 1 scripts checked fine", output)

    def test_check_reports_what_the_tables_have_stored(self):
        env = {enb._stages.CHECK_ENV: "1"}
        result = run_script(self.folder, SCRIPT % ("", ""), env=env)
        self.assertIn("Table T: nothing stored yet", result.stdout)
        run_script(self.folder, SCRIPT % ("df = table.get_df(target_indices=data.files())", ""))
        result = run_script(self.folder, SCRIPT % ("df = table.get_df(target_indices=data.files())", ""), env=env)
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertIn("Table T: 4 rows stored", result.stdout)
        self.assertIn("all the columns are stored", result.stdout)
        # A column defined after the rows were stored is reported as pending
        text = SCRIPT.replace("    def column_kind", "    def column_double(self, index, row):\n        return 2 * row['size']\n\n"
                                                        "    def column_kind")
        result = run_script(self.folder, text % ("", ""), env=env)
        self.assertIn("new columns to compute: double", result.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "counter.txt")) and self.counter() > 4)

    def test_the_checklist_follows_the_work_done(self):
        env = {enb._stages.CHECK_ENV: "1"}
        script = SCRIPT % ("", "")
        result = run_script(self.folder, script, env=env)
        self.assertIn("[ ] table T computed (nothing stored yet)", result.stdout)
        self.assertIn("[ ] plot Boxplot('size') drawn (1 of 1 figure files missing)", result.stdout)
        self.assertIn("[?] no report or slides", result.stdout)
        # A report whose PDF does not exist, then one that is up to date
        os.makedirs(os.path.join(self.folder, "slides"))
        tex = os.path.join(self.folder, "slides", "talk.tex")
        with open(tex, "w") as file:
            file.write("\\documentclass{beamer}\n")
        run_script(self.folder, script)
        result = run_script(self.folder, script, env=env)
        self.assertIn("[?] table T has 4 rows stored", result.stdout)
        self.assertIn("[x] plot Boxplot('size') drawn", result.stdout)
        self.assertIn("[ ] slides/talk.tex built (no PDF yet)", result.stdout)
        with open(os.path.join(self.folder, "slides", "talk.pdf"), "wb") as file:
            file.write(b"%PDF")
        result = run_script(self.folder, script, env=env)
        self.assertIn("[x] slides/talk.tex built (up to date)", result.stdout)

    def test_facet_and_layout_options_are_known(self):
        known = enb.analysis.known_plot_options("TwoNumericAnalyzer")
        for name in ("facet_by", "facet_columns", "share_x", "panel_labels", "facet_order", "facet_legend",
                     "group_layout", "group_label_separator", "vary_line_styles", "fig_width", "legend_column_count"):
            self.assertIn(name, known)

    def test_unknown_options_and_columns_fail_when_the_plot_is_declared(self):
        for plot, expected in (('enb.analysis.Scatter("size", "half", legend_colum_count=2)', "Did you mean 'legend_column_count'"),
                               ('enb.analysis.Boxplot("size", group_by="kidn")', "Did you mean 'kind'"),
                               ('enb.analysis.Boxplot("sise")', "Did you mean 'size'")):
            with self.subTest(plot=plot):
                result = run_script(self.folder, SCRIPT % ("", f"analysis.plot({plot})"))
                self.assertNotEqual(0, result.returncode)
                self.assertIn(expected, " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.stderr).split()))
                self.assertEqual([], self.figures())
        # `enb check` reports them as well, without stopping the script
        text = SCRIPT % ("", "") + "\nanalysis.plots.append((enb.analysis.Boxplot('sise'), None))\n"
        result = run_script(self.folder, text, env={enb._stages.CHECK_ENV: "1"})
        self.assertNotEqual(0, result.returncode)
        self.assertIn("ERROR Boxplot: 'sise' is not a column", result.stdout)

    def test_plots_that_would_overwrite_each_other_get_different_names(self):
        extra = ('analysis.plot(enb.analysis.Boxplot("size", group_by="kind", where="size < 5000"))\n'
                 'analysis.plot(enb.analysis.Boxplot("size", group_by="kind", where="size < 3500"))\n'
                 'analysis.plot(enb.analysis.Boxplot("size", group_by="kind", where="size < 3500", name="small"))')
        result = run_script(self.folder, SCRIPT % ("", extra))
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        # The script already has a boxplot of these columns, with a baseline
        expected = ["boxplot_size_by_kind_baseline_scene", "boxplot_size_by_kind_where_size_lt_3500",
                    "boxplot_size_by_kind_where_size_lt_5000", "small"]
        found = sorted(name[:-4] for name in os.listdir(os.path.join(self.folder, "output", "script"))
                       if name.endswith(".png") and (name.startswith("boxplot_size") or name == "small.png"))
        self.assertEqual(expected, found)
        tables = os.listdir(os.path.join(self.folder, "output", "script"))
        self.assertTrue(all(f"{name}.csv" in tables for name in expected), tables)

    def test_grid_in_a_script_and_in_check_mode(self):
        extra = ('analysis.plot(enb.analysis.Grid([[enb.analysis.Histogram("size", group_by="kind"),\n'
                 '    enb.analysis.Line("size", "half", group_by="kind", y_max=1000, where=lambda df: df)]]))')
        figure = os.path.join("output", "script", "grid_size_half_vs_size_by_kind.pdf")
        result = run_script(self.folder, SCRIPT % ("", extra))
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertTrue(os.path.exists(os.path.join(self.folder, figure)), self.figures())
        os.remove(os.path.join(self.folder, figure))
        result = run_script(self.folder, SCRIPT % ("", extra), env={enb._stages.CHECK_ENV: "1"})
        self.assertEqual(0, result.returncode, result.stdout[-2000:] + result.stderr[-2000:])
        self.assertIn(figure, result.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.folder, figure)))

    def test_plots_declared_after_run_stage_are_drawn_at_exit(self):
        later = 'enb.run_stage()\nanalysis.plot(enb.analysis.Boxplot("half", name="late"))'
        result = run_script(self.folder, SCRIPT % ("", later))
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertEqual(4, len(self.figures()), self.figures())

    def test_sys_exit_with_an_error_does_not_run_the_analysis(self):
        result = run_script(self.folder, SCRIPT % ("", "import sys\nsys.exit(3)"))
        self.assertEqual(3, result.returncode)
        self.assertEqual([], self.figures())


if __name__ == '__main__':
    unittest.main()
