#!/usr/bin/env python3
"""Tests of the plot additions: the `cdf` render mode of ScalarNumericAnalyzer (and `enb.analysis.CDF`), the opt-in
`vary_line_styles` rendering option, `enb.analysis.ParetoFront`, and the global extrema of the renderer (the
largest value of any plottable data, not of the last one).
Run by test_all.py; alone: `cd test && ./test_plot_additions.py`.
"""
import os
import shutil
import tempfile
import unittest

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd
from matplotlib import pyplot as plt

import enb
from enb.config import options

options.cpu_limit = 2
A = enb.analysis
P = enb.analysis


def small_df():
    rng = np.random.default_rng(0)
    return pd.DataFrame(dict(group=["a"] * 20 + ["b"] * 10,
                             value=list(rng.normal(0, 1, 20)) + list(rng.normal(3, 1, 10))))


class TestCdfMode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.previous_analysis_dir = options.analysis_dir
        options.analysis_dir = self.tmp

    def tearDown(self):
        options.analysis_dir = self.previous_analysis_dir
        shutil.rmtree(self.tmp, ignore_errors=True)
        plt.close("all")

    def test_cdf_is_valid_but_not_selected_by_default(self):
        analyzer = A.ScalarNumericAnalyzer()
        self.assertIn("cdf", analyzer.valid_render_modes)
        self.assertNotIn("cdf", analyzer.selected_render_modes)

    def test_cdf_curves_per_group(self):
        df = small_df()
        analyzer = A.ScalarNumericAnalyzer()
        analyzer.serial_summary = True
        request = analyzer.plan(full_df=df, target_columns=["value"], group_by="group",
                                selected_render_modes=["cdf"], output_plot_dir=self.tmp)
        analyzer.render()
        self.assertIsNone(request.error)
        self.assertEqual(1, len(request.jobs))
        job = request.jobs[0]
        self.assertTrue(os.path.isfile(job.output_path))
        self.assertTrue(job.config.combine_groups)
        self.assertTrue(job.config.show_legend)
        for name, count in (("a", 20), ("b", 10)):
            steps = [p for p in job.pds_by_group_name[name] if isinstance(p, P.StepData)]
            self.assertEqual(1, len(steps))
            x_values, y_values = steps[0].x_values, steps[0].y_values
            values = np.sort(df[df.group == name].value.values)
            self.assertEqual(count + 1, len(x_values))
            self.assertEqual(values[0], x_values[0])
            self.assertEqual(list(values), list(x_values[1:]))
            self.assertEqual(0, y_values[0])
            self.assertAlmostEqual(1, y_values[-1])
            self.assertTrue(all(b > a for a, b in zip(y_values, y_values[1:])))

    def test_declarative_cdf_spec(self):
        spec = enb.analysis.CDF("value", group_by="group")
        self.assertEqual(("ScalarNumericAnalyzer", "cdf"), (spec.analyzer_name, spec.render_mode))
        self.assertEqual(["value"], spec.target_columns)


class TestVaryLineStyles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        plt.close("all")

    def line_styles(self, vary, explicit=None):
        pds = {f"g{i}": [P.LineData(x_values=[0, 1], y_values=[i, i + 1])] for i in range(3)}
        if explicit:
            pds["g1"][0].extra_kwargs["linestyle"] = explicit
        found = []

        def modify(axes):
            found.extend(line.get_linestyle() for line in axes.get_lines())

        enb.analysis.render_plds_by_group(
            pds, os.path.join(self.tmp, "lines.pdf"), column_properties=enb.tables.ColumnProperties("y"),
            global_x_label="x", global_y_label="y", combine_groups=True, vary_line_styles=vary,
            modify_axes=modify, output_formats=("pdf",))
        return found

    def test_off_by_default(self):
        self.assertEqual(["-", "-", "-"], self.line_styles(vary=False))

    def test_one_style_per_group(self):
        styles = self.line_styles(vary=True)
        self.assertEqual(3, len(set(styles)), styles)
        self.assertEqual(["-", "--", ":"], styles)

    def test_explicit_styles_are_kept(self):
        self.assertEqual(["-", "-.", ":"], self.line_styles(vary=True, explicit="-."))

    def test_option_reaches_the_plot_config(self):
        self.assertFalse(A.PlotConfig().vary_line_styles)
        job = A.PlotJob.from_render_kwargs(dict(
            output_plot_path="x.pdf", pds_by_group_name={}, column_properties=None, global_x_label="",
            global_y_label="", vary_line_styles=True))
        self.assertTrue(job.config.vary_line_styles)
        self.assertTrue(job.render_kwargs()["vary_line_styles"])


class TestModifyAxesOncePerAxes(unittest.TestCase):
    def test_combined_groups_share_one_call(self):
        tmp = tempfile.mkdtemp()
        try:
            calls = []
            for combine in (True, False):
                calls.clear()
                pds = {f"g{i}": [P.LineData(x_values=[0, 1], y_values=[i, i + 1])] for i in range(3)}
                enb.analysis.render_plds_by_group(
                    pds, os.path.join(tmp, "lines.pdf"), column_properties=enb.tables.ColumnProperties("y"),
                    global_x_label="x", global_y_label="y", combine_groups=combine, modify_axes=calls.append,
                    output_formats=("pdf",))
                self.assertEqual(1 if combine else 3, len(calls))
                self.assertEqual(len(calls), len({id(axes) for axes in calls}))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            plt.close("all")


class TestParetoFront(unittest.TestCase):
    def tearDown(self):
        plt.close("all")

    def test_non_dominated_low_high(self):
        # x: rate (lower is better), y: quality (higher is better)
        x_values = [1, 2, 3, 2.5, 4, 1]
        y_values = [10, 20, 15, 25, 30, 5]
        self.assertEqual([0, 1, 3, 4], P.ParetoFront.non_dominated(x_values, y_values, "low", "high"))

    def test_non_dominated_low_low_ignores_nan_and_duplicates(self):
        x_values = [1, 2, 3, float("nan"), 1, 5]
        y_values = [5, 3, 4, 0, 5, 1]
        self.assertEqual([0, 1, 5], P.ParetoFront.non_dominated(x_values, y_values, "low", "low"))

    def test_high_high(self):
        self.assertEqual([2, 0], P.ParetoFront.non_dominated([3, 1, 4], [2, 1, 1], "high", "high"))

    def test_staircase_and_render(self):
        front = P.ParetoFront([1, 2, 3], [1, 3, 2], x_better="low", y_better="high", label="front")
        self.assertEqual(([1, 2], [1, 3]), (front.x_values, front.y_values))
        self.assertEqual(([1, 2, 2], [1, 1, 3]), front.staircase())
        _, axes = plt.subplots()
        front.render(axes)
        self.assertEqual(2, len(axes.get_lines()))

    def test_invalid_direction(self):
        with self.assertRaises(ValueError):
            P.ParetoFront([1], [1], x_better="small")


class TestGlobalExtrema(unittest.TestCase):
    def test_the_largest_value_of_any_plottable_data(self):
        pds = {"g": [P.LineData(x_values=[0, 10], y_values=[0, 100]),
                     P.LineData(x_values=[2, 3], y_values=[5, 7])]}
        x_max, x_min, y_max, y_min = enb.analysis.draw._get_global_extrema(None, pds)
        self.assertEqual((0, 10, 0, 100), (x_min, x_max, y_min, y_max))


if __name__ == '__main__':
    unittest.main()
