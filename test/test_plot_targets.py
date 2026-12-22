#!/usr/bin/env python3
"""Tests of the line plots whose points stand for several rows: `targets=` with `tolerance=`, `target_param=`, and the
rows with the same x of plain lines. The plotted values are compared with those computed here from the table.
Run with `cd test && python -m unittest test_plot_targets`.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

import glob
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import unittest.mock

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd

import enb
from enb.config import options
from main_guard import guard
from enb.analysis.analyzers import _points

options.cpu_limit = 4
A = enb.analysis

TARGETS = [0.5, 1, 2]


def make_df():
    """Two lossy codecs that only approximate their target rate, on several images, and a lossless codec."""
    rng = np.random.default_rng(3)
    rows = []
    for codec, gain in (("A", 0), ("B", 3)):
        for target in TARGETS:
            for image in range(5):
                rate = target * (1 + rng.uniform(-0.08, 0.08))
                rows.append(dict(task_label=codec, task_name=f"{codec}__target={target}", image=f"im{image}",
                                 param_dict=dict(target=target), bpppc=rate,
                                 psnr=30 + 6 * rate + gain + image + rng.normal()))
    for image in range(5):
        rows.append(dict(task_label="lossless", task_name="lossless", image=f"im{image}", param_dict={},
                         bpppc=rng.uniform(4, 6), psnr=np.inf))
    return pd.DataFrame(rows)


def families():
    found = []
    for codec in "AB":
        family = enb.experiments.TaskFamily(f"Family {codec}")
        for target in TARGETS:
            family.add_task(f"{codec}__target={target}")
        found.append(family)
    return found


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_plot_targets_")
        self.saved = (options.plot_dir, options.analysis_dir, os.getcwd())
        options.plot_dir = os.path.join(self.tmp, "plots")
        options.analysis_dir = os.path.join(self.tmp, "analysis")
        self.df = make_df()

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self.saved[:2]
        os.chdir(self.saved[2])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def draw(self, spec, df=None):
        """Draw a declared plot: (job, the messages of its warnings)."""
        analysis = enb.Analysis(df=self.df if df is None else df)
        analysis.plot(spec)
        with unittest.mock.patch.object(enb.logger, "warn") as warn:
            analysis.run()
        return analysis.requests[-1].jobs[0], "\n".join(str(c.args[0]) for c in warn.call_args_list)

    @staticmethod
    def points(plds):
        """[(x, y, x std, y std)] of the line of a group, read from what is drawn."""
        stds = {True: {}, False: {}}
        for pld in plds[1:]:
            if isinstance(pld, A.ErrorLines):
                for x, y, error in zip(pld.x_values, pld.y_values, pld.err_pos):
                    stds[pld.vertical][(x, y)] = error
        return [(x, y, stds[False].get((x, y), 0), stds[True].get((x, y), 0))
                for x, y in zip(plds[0].x_values, plds[0].y_values)]

    def assert_points(self, plds, row_sets):
        """The points of a line are the means and standard deviations of the given sets of rows."""
        expected = [(r.bpppc.mean(), r.psnr.mean(), r.bpppc.std() if len(r) > 1 else 0,
                     r.psnr.std() if len(r) > 1 else 0) for r in row_sets if len(r)]
        found = self.points(plds)
        self.assertEqual(len(expected), len(found))
        np.testing.assert_allclose(found, sorted(expected))


class TestTolerance(Env):
    def rows(self, codec, target, half):
        return self.df[(self.df.task_label == codec) & ((self.df.bpppc - target).abs() <= half)]

    def test_percentage_and_absolute_tolerance(self):
        for tolerance, half_of in (("5%", lambda t: 0.05 * t), (0.04, lambda t: 0.04), ("20%", lambda t: 0.2 * t)):
            with self.subTest(tolerance=tolerance):
                job, log = self.draw(A.Line("bpppc", "psnr", group_by="task_label", targets=TARGETS,
                                            tolerance=tolerance))
                self.assertEqual(["A", "B"], sorted(job.pds_by_group_name))  # the lossless codec has no point
                lossy = 0
                for codec in "AB":
                    row_sets = [self.rows(codec, t, half_of(t)) for t in TARGETS]
                    lossy += sum(map(len, row_sets))
                    self.assert_points(job.pds_by_group_name[codec], row_sets)
                self.assertIn("Groups without any point, not shown: lossless.", log)
                self.assertIn("5 of 35 rows are without a finite x or y", log)
                if 30 - lossy:
                    self.assertIn(f"{30 - lossy} of 35 rows are outside every target window", log)
                else:
                    self.assertNotIn("outside every target window", log)

    def test_unreachable_target_and_overlap(self):
        job, log = self.draw(A.Line("bpppc", "psnr", group_by="task_label", targets=[1, 20], tolerance=0.2))
        self.assertEqual(1, len(job.pds_by_group_name["A"][0].x_values))
        self.assertIn("Target 20: no rows, so no point, for A; B.", log)
        _, log = self.draw(A.Line("bpppc", "psnr", group_by="task_label", targets=[1, 1.1], tolerance=0.2))
        self.assertIn("The target windows overlap", log)

    def test_the_limit_of_a_window_is_inside(self):
        x, y = pd.Series([1.1, 0.9, 1.11]), pd.Series([1.0, 2.0, 3.0])
        self.assertEqual(2, _points.gather(x, y, [1], tolerance=0.1)["points"][0]["rows"])
        self.assertEqual(2, _points.gather(x, y, [1], tolerance="10%")["points"][0]["rows"])

    def test_no_point_at_all_is_an_error(self):
        with self.assertRaisesRegex(A.PlotBatchError, "there is no point to plot"):
            self.draw(A.Line("bpppc", "psnr", group_by="task_label", targets=[50], tolerance=1))

    def test_axes_show_the_points_and_not_the_rows_left_out(self):
        job, _ = self.draw(A.Line("bpppc", "psnr", group_by="task_label", targets=TARGETS, tolerance="10%"))
        self.assertLess(job.config.x_max, 2.5)  # the lossless codec is beyond 4

    def test_rows_and_hidden_bars(self):
        job, _ = self.draw(A.Line("bpppc", "psnr", group_by="task_label", targets=TARGETS, tolerance="10%"))
        self.assertFalse([p for p in job.pds_by_group_name["A"] if isinstance(p, A.ScatterData)])
        job, _ = self.draw(A.Line("bpppc", "psnr", group_by="task_label", targets=TARGETS, tolerance="10%",
                                  show_individual_samples=True, show_x_std=False))
        scatter, = [p for p in job.pds_by_group_name["A"] if isinstance(p, A.ScatterData)]
        self.assertEqual(15, len(scatter.x_values))
        self.assertEqual([True], [p.vertical for p in job.pds_by_group_name["A"] if isinstance(p, A.ErrorLines)])

    def test_group_with_all_the_rows(self):
        job, log = self.draw(A.Line("bpppc", "psnr", group_by="task_label", targets=TARGETS, tolerance="10%",
                                    show_global=True))
        self.assertEqual(["A", "All", "B"], sorted(job.pds_by_group_name))
        self.assertIn("5 of 35 rows are without a finite x or y", log)  # not counted twice

    def test_table(self):
        self.draw(A.Line("bpppc", "psnr", group_by="task_label", targets=[1, 20], tolerance="10%", name="table"))
        table_path, = glob.glob(os.path.join(options.analysis_dir, "**", "table.csv"), recursive=True)
        table = pd.read_csv(table_path).set_index(["group", "target"])
        rows = self.rows("B", 1, 0.1)
        self.assertEqual(len(rows), table.loc[("B", 1), "rows"])
        self.assertAlmostEqual(rows.psnr.mean(), table.loc[("B", 1), "psnr_avg"])
        self.assertAlmostEqual(rows.bpppc.std(), table.loc[("B", 1), "bpppc_std"])
        self.assertEqual(0, table.loc[("lossless", 20), "rows"])

    def test_older_analyzer_call(self):
        analyzer = A.TwoNumericAnalyzer()
        analyzer.targets, analyzer.tolerance = TARGETS, "10%"
        request = analyzer.plan(full_df=self.df, target_columns=[("bpppc", "psnr")], group_by="task_label",
                                selected_render_modes="line")
        analyzer.render()
        self.assert_points(request.jobs[0].pds_by_group_name["A"], [self.rows("A", t, 0.1 * t) for t in TARGETS])


class TestTargetParameter(Env):
    def rows(self, codec, target):
        return self.df[(self.df.task_label == codec)
                       & (self.df.param_dict.map(lambda d: d.get("target")) == target)]

    def test_param_dict(self):
        job, log = self.draw(A.Line("bpppc", "psnr", group_by="task_label", target_param="target"))
        for codec in "AB":
            self.assert_points(job.pds_by_group_name[codec], [self.rows(codec, t) for t in TARGETS])
        self.assertIn("5 of 35 rows are without a finite x or y", log)

    def test_column_and_selected_values(self):
        df = self.df.assign(aim=self.df.param_dict.map(lambda d: d.get("target", np.nan)), psnr=self.df.psnr.where(
            np.isfinite(self.df.psnr), 99.0))
        job, log = self.draw(A.Line("bpppc", "psnr", group_by="task_label", target_param="aim", targets=[2, 0.5, 7]), df)
        for codec in "AB":
            self.assert_points(job.pds_by_group_name[codec], [self.rows(codec, t) for t in (0.5, 2)])
        self.assertIn("5 of 35 rows are without a value of 'aim'", log)
        self.assertIn("10 of 35 rows are of values of 'aim' that are not in targets", log)
        self.assertIn("Target 7: no rows, so no point, for A; B.", log)

    def test_unknown_parameter(self):
        with self.assertRaisesRegex(A.PlotBatchError, "the task parameters are 'target'"):
            self.draw(A.Line("bpppc", "psnr", target_param="tarjet"))

    def test_families_and_other_tasks(self):
        for spec in (A.Line("bpppc", "psnr", group_by=families(), target_param="target"),
                     A.Line("bpppc", "psnr", group_by=families(), targets=TARGETS, tolerance="10%"),
                     A.Line("bpppc", "psnr", group_by=families())):
            with self.subTest(spec=spec.options):
                job, log = self.draw(spec)
                self.assertEqual(["Family A", "Family B"], sorted(job.pds_by_group_name))
                self.assertEqual(3, len(job.pds_by_group_name["Family A"][0].x_values))
                self.assertIn("5 of 35 rows belong to none of the task families", log)

    def test_workers_and_facets(self):
        df = self.df.assign(corpus=np.where(self.df.image.isin(["im0", "im1"]), "one", "two"))
        job, _ = self.draw(A.Line("bpppc", "psnr", group_by="task_label", target_param="target", facet_by="corpus"), df)
        for corpus, plds_by_group in job.pds_by_panel.items():
            rows = self.rows("A", 1)
            rows = rows[rows.image.isin(["im0", "im1"]) == (corpus == "one")]
            self.assertAlmostEqual(rows.psnr.mean(), plds_by_group["A"][0].y_values[1])

        analyzers = [A.TwoNumericAnalyzer() for _ in range(2)]
        for analyzer in analyzers:
            analyzer.target_param, analyzer.serial_summary = "target", False
            analyzer.plan(full_df=self.df, target_columns=[("bpppc", "psnr")], group_by="task_label",
                          selected_render_modes="line")
        A.render_all(analyzers)


class TestDeclarationErrors(Env):
    def test_errors(self):
        for message, spec in (
                ("targets needs tolerance", dict(targets=[1])),
                ("no effect without targets", dict(tolerance=0.1)),
                ("is not valid", dict(targets=[1], tolerance="0.1")),
                ("is not valid", dict(targets=[1], tolerance=-1)),
                ("must be finite numbers", dict(targets=["low"], tolerance=0.1)),
                ("targets is empty", dict(targets=[], tolerance=0.1)),
                ("no effect with target_param", dict(target_param="target", tolerance=0.1)),
                ("baseline cannot be used", dict(target_param="target", baseline="A", group_by="task_label")),
                ("no effect", dict(show_x_std=False)),
                ("no effect", dict(target_param="target", average_identical_x=True, show_linear_regression=True))):
            with self.subTest(spec=spec), self.assertRaisesRegex(ValueError, message):
                enb.Analysis(df=self.df).plot(A.Line("bpppc", "psnr", **spec))
        with self.assertRaisesRegex(ValueError, "no effect on Scatter"):
            enb.Analysis(df=self.df).plot(A.Scatter("bpppc", "psnr", targets=[1], tolerance=0.1))


class TestPlainLine(Env):
    def test_rows_with_the_same_x_are_one_point_with_a_bar(self):
        df = self.df[self.df.task_label != "lossless"].assign(aim=lambda d: d.param_dict.map(lambda p: p["target"]))
        job, _ = self.draw(A.Line("aim", "psnr", group_by="task_label"), df)
        for codec in "AB":
            stats = df[df.task_label == codec].groupby("aim").psnr.agg(["mean", "std"])
            line, bars = job.pds_by_group_name[codec]
            np.testing.assert_allclose(line.x_values, stats.index)
            np.testing.assert_allclose(line.y_values, stats["mean"])
            self.assertTrue(bars.vertical)
            np.testing.assert_allclose(bars.err_pos, stats["std"])
            self.assertGreaterEqual(job.config.y_max, (stats["mean"] + stats["std"]).max())

    def test_distinct_x_is_unchanged(self):
        job, _ = self.draw(A.Line("bpppc", "psnr", group_by="task_label"), self.df[self.df.task_label == "A"])
        rows = self.df[self.df.task_label == "A"].sort_values("bpppc")
        line, = job.pds_by_group_name["A"]
        np.testing.assert_allclose(line.x_values, rows.bpppc)
        np.testing.assert_allclose(line.y_values, rows.psnr)
        self.assertAlmostEqual(rows.psnr.max(), job.config.y_max)

    def test_all_the_rows_if_asked_and_in_the_older_call(self):
        df = pd.DataFrame(dict(x=[1, 1, 2], y=[5.0, 7.0, 8.0]))
        job, _ = self.draw(A.Line("x", "y", average_identical_x=False), df)
        line, = next(iter(job.pds_by_group_name.values()))
        self.assertEqual([1, 1, 2], list(line.x_values))
        analyzer = A.TwoNumericAnalyzer()
        request = analyzer.plan(full_df=df, target_columns=[("x", "y")], selected_render_modes="line")
        analyzer.render()
        line, = next(iter(request.jobs[0].pds_by_group_name.values()))
        self.assertEqual([1, 1, 2], list(line.x_values))


#: A compression experiment with a lossy codec that only approximates its target rate, run twice (the second time, the
#: table is loaded from persistence)
EXPERIMENT = textwrap.dedent('''
    import struct, sys, zlib
    import numpy as np
    import enb


    class Quantizer(enb.compression.LossyCodec):
        label = "Quantizer"

        def __init__(self, target_bpppc):
            super().__init__(param_dict=dict(target_bpppc=target_bpppc))

        def compress(self, original_path, compressed_path, original_file_info=None):
            data = np.fromfile(original_path, dtype=np.uint8)
            step = 1
            while step < 255 and 8 * len(zlib.compress((data[::2] // step).tobytes())) / len(data[::2]) \\
                    > self.param_dict["target_bpppc"]:
                step += 1
            with open(compressed_path, "wb") as out_file:
                out_file.write(struct.pack("B", step) + zlib.compress((data // step).tobytes()))

        def decompress(self, compressed_path, reconstructed_path, original_file_info=None):
            with open(compressed_path, "rb") as in_file:
                data = in_file.read()
            indices = np.frombuffer(zlib.decompress(data[1:]), dtype=np.uint8).astype(int)
            np.clip(indices * data[0] + data[0] // 2, 0, 255).astype(np.uint8).tofile(reconstructed_path)


    experiment = enb.compression.LossyCompressionExperiment(
        codecs=[Quantizer(t) for t in (0.5, 2, 4)],
        dataset_paths=enb.tables.get_all_input_files(ext="raw", base_dataset_dir="datasets"))
    analysis = enb.Analysis(experiment)
    analysis.plot(enb.analysis.Line("bpppc", "psnr_dr", group_by="task_label", targets=[0.5, 2, 4], tolerance="25%",
                                    name="tolerance"))
    analysis.plot(enb.analysis.Line("bpppc", "psnr_dr", group_by="task_label", target_param="target_bpppc",
                                    name="parameter"))
    analysis.run()
    experiment.get_df()[["file_path", "bpppc", "psnr_dr", "param_dict"]].to_pickle("table.pkl")
''')


class TestCompressionExperiment(unittest.TestCase):
    def test_both_groupings_and_persistence(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "datasets"))
            rng = np.random.default_rng(1)
            for i in range(3):
                image = np.add.outer(np.arange(64), np.arange(64)) + rng.normal(0, 3 + 4 * i, (64, 64))
                np.clip(image, 0, 255).astype(np.uint8).tofile(os.path.join(folder, "datasets", f"im{i}-1x64x64_u8be.raw"))
            script = os.path.join(folder, "experiment.py")
            with open(script, "w", encoding="utf-8") as script_file:
                script_file.write(guard(EXPERIMENT))
            environment = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__))))
            tables = []
            for _ in range(2):
                result = subprocess.run([sys.executable, script], cwd=folder, env=environment, capture_output=True,
                                        text=True, check=False)
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                df = pd.read_pickle(os.path.join(folder, "table.pkl"))
                for name in ("tolerance", "parameter"):
                    path, = glob.glob(os.path.join(folder, "output", "**", f"{name}.csv"), recursive=True)
                    tables.append(pd.read_csv(path))
                    for _, point in tables[-1].iterrows():
                        if name == "parameter":
                            rows = df[df.param_dict.map(lambda d: d["target_bpppc"]) == point.target]
                        else:
                            rows = df[(df.bpppc - point.target).abs() <= 0.25 * point.target]
                        self.assertEqual(len(rows), point.rows)
                        if len(rows):
                            self.assertAlmostEqual(rows.bpppc.mean(), point.bpppc_avg)
                            self.assertAlmostEqual(rows.psnr_dr.mean(), point.psnr_dr_avg)
                    os.remove(path)
            pd.testing.assert_frame_equal(tables[0], tables[2])
            pd.testing.assert_frame_equal(tables[1], tables[3])


if __name__ == "__main__":
    unittest.main()
