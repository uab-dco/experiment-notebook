#!/usr/bin/env python3
"""Statistics in which every group of rows weighs the same (`weight_by`, `weight_mode`): the numbers of the scalar
and joint analyzers against values computed by hand, the cases that must not change and those that are refused."""
__author__ = "Miguel Hernández-Cabronero"

import math
import unittest

import numpy as np
import pandas as pd

from analyzer_stats import AnalyzerStatsTest, elements
import enb
from enb.analysis import ScalarNumericAnalyzer, ScalarNumericJointAnalyzer
from enb.analysis.analyzers import _weights

# The example of the documentation: the part A has the values 1, 2 and 3, and B has 10
VALUES, PARTS = [1, 2, 3, 10], list("AAAB")


class WeightedStatsTest(unittest.TestCase):
    def test_example_of_the_documentation(self):
        group = _weights.weighted_stats(VALUES, PARTS, "group")
        self.assertAlmostEqual(6.0, group["avg"])
        self.assertAlmostEqual(math.sqrt(24.5), group["std"])  # 4.9497
        self.assertEqual(2, group["groups"])
        means = _weights.weighted_stats(VALUES, PARTS, "group_means")
        self.assertAlmostEqual(6.0, means["avg"])
        self.assertAlmostEqual(np.std([2.0, 10.0], ddof=1), means["std"])

    def test_the_corrected_std_is_that_of_numpy_for_reliability_weights(self):
        rng = np.random.default_rng(3)
        values = rng.normal(size=40)
        keys = rng.integers(0, 5, size=40)
        weights = _weights.row_weights(keys)
        self.assertAlmostEqual(1.0, weights.sum())
        mean = float(np.sum(weights * values))
        expected = math.sqrt(np.cov(values, aweights=weights)) if False else math.sqrt(float(np.cov(values, aweights=weights)))
        self.assertAlmostEqual(expected, _weights.weighted_stats(values, keys, "group")["std"])
        self.assertAlmostEqual(mean, _weights.weighted_stats(values, keys, "group")["avg"])

    def test_equal_parts_or_one_part_give_the_usual_numbers(self):
        values = [1.0, 2.0, 4.0, 8.0, 3.0, 5.0]
        for keys in (list("AABBCC"), list("AAAAAA"), list("ABCDEF")):
            with self.subTest(keys=keys):
                stats = _weights.weighted_stats(values, keys, "group")
                self.assertAlmostEqual(np.mean(values), stats["avg"])
                self.assertAlmostEqual(np.std(values, ddof=1), stats["std"])

    def test_single_rows_and_constant_values_have_no_spread(self):
        self.assertEqual(0.0, _weights.weighted_stats([3.0], ["A"], "group")["std"])
        self.assertEqual(0.0, _weights.weighted_stats([3.0, 3.0], ["A", "B"], "group")["std"])
        self.assertEqual(0.0, _weights.weighted_stats([3.0, 4.0], ["A", "A"], "group_means")["std"])

    def test_parsing_the_options(self):
        self.assertIsNone(_weights.parse_weighting(None))
        self.assertIsNone(_weights.parse_weighting("c", "rows"))
        self.assertEqual(_weights.WeightSpec("c", "group"), _weights.parse_weighting("c"))
        self.assertEqual("group_means", _weights.parse_weighting("c", "group_means").mode)
        for bad in ((None, "group"), ("c", "median"), (3, None), (["a", "b"], None)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _weights.parse_weighting(*bad)

    def test_rows_without_a_group_are_named(self):
        keys = pd.Series(["A", None, "B", float("nan")], index=[10, 11, 12, 13])
        with self.assertRaisesRegex(ValueError, "11, 13"):
            _weights.check_keys(keys, "g")


class ScalarWeightTest(AnalyzerStatsTest):
    def analyze(self, df, modes=("histogram", "hbar", "cdf"), **kwargs):
        return self.reduce(ScalarNumericAnalyzer(), df, ["v"], selected_render_modes=list(modes), **kwargs)

    @staticmethod
    def frame(values=VALUES, parts=PARTS, **extra):
        return pd.DataFrame(dict(v=values, p=parts, **extra))

    def test_all_group_weighs_every_part_the_same(self):
        summary, _ = self.analyze(self.frame(), weight_by="p", show_global=True)
        row = summary.iloc[0]
        self.assertAlmostEqual(6.0, row["v_avg"])
        self.assertAlmostEqual(math.sqrt(24.5), row["v_std"])
        self.assertEqual(2, row["v_groups"])
        self.assertEqual(4, row["v_count"])  # rows
        self.assertEqual((1, 10), (row["v_min"], row["v_max"]))
        self.assertTrue(math.isnan(row["v_median"]))

    def test_without_weights_nothing_changes(self):
        summary, _ = self.analyze(self.frame(), show_global=True)
        self.assertAlmostEqual(4.0, summary.iloc[0]["v_avg"])
        self.assertNotIn("v_groups", summary.columns)
        same, _ = self.analyze(self.frame(), weight_by="p", weight_mode="rows", show_global=True)
        self.assertEqual(list(summary.columns), list(same.columns))
        self.assertAlmostEqual(summary.iloc[0]["v_std"], same.iloc[0]["v_std"])

    def test_group_means_mode(self):
        summary, _ = self.analyze(self.frame(), weight_by="p", weight_mode="group_means", show_global=True)
        self.assertAlmostEqual(6.0, summary.iloc[0]["v_avg"])
        self.assertAlmostEqual(np.std([2.0, 10.0], ddof=1), summary.iloc[0]["v_std"])

    def test_each_group_of_group_by_is_weighted_inside(self):
        df = self.frame(values=[1, 2, 3, 10, 5, 7], parts=list("AAABCC"), g=list("xxxxyy"))
        summary, _ = self.analyze(df, weight_by="p", group_by="g", show_global=True)
        rows = {label: summary[summary.index == label].iloc[0] for label in summary.index}
        self.assertAlmostEqual(6.0, rows["x"]["v_avg"])  # A: 1, 2, 3 and B: 10
        self.assertAlmostEqual(6.0, rows["y"]["v_avg"])  # C: 5, 7 only
        self.assertEqual(1, rows["y"]["v_groups"])
        self.assertAlmostEqual(np.std([5, 7], ddof=1), rows["y"]["v_std"])  # a single part: the usual one
        # All: A (1, 2, 3), B (10), C (5, 7)
        self.assertAlmostEqual(np.mean([2.0, 10.0, 6.0]), rows["All"]["v_avg"])
        self.assertEqual(3, rows["All"]["v_groups"])

    def test_grouping_by_the_weight_column_changes_nothing(self):
        plain, _ = self.analyze(self.frame(), group_by="p")
        weighted, _ = self.analyze(self.frame(), group_by="p", weight_by="p")
        for statistic in ("avg", "std", "min", "max", "count"):
            np.testing.assert_allclose(plain[f"v_{statistic}"].to_numpy(float), weighted[f"v_{statistic}"].to_numpy(float))

    def test_not_finite_values_are_not_counted_in_their_part(self):
        df = self.frame(values=[1, 2, 3, 10, np.nan, np.inf], parts=list("AAABBB"))
        summary, _ = self.analyze(df, weight_by="p", show_global=True)
        self.assertAlmostEqual(np.mean([2.0, 10.0]), summary.iloc[0]["v_avg"])
        self.assertEqual(4, summary.iloc[0]["v_count"])

    def test_reference_group_is_removed_with_its_weighted_mean(self):
        df = self.frame(values=[1, 2, 3, 10, 5, 7], parts=list("AAABCC"), g=list("xxxxyy"))
        summary, _ = self.analyze(df, weight_by="p", group_by="g", reference_group="x", modes=("hbar",))
        self.assertAlmostEqual(0.0, summary[summary.index == "x"].iloc[0]["v_avg"])
        self.assertAlmostEqual(0.0, summary[summary.index == "y"].iloc[0]["v_avg"])  # 6 - 6

    def test_histogram_cdf_and_bars_use_the_weights(self):
        _, jobs = self.analyze(self.frame(), weight_by="p", show_global=True, draw_figures=True)
        elements_by_mode = [element for job in jobs for pds in job.pds_by_group_name.values() for element in pds]
        bars = [e for e in elements_by_mode if type(e).__name__ == "BarData"]
        histogram = [b for b in bars if len(b.y_values) > 1][0]
        self.assertAlmostEqual(1.0, float(np.sum(histogram.y_values)))
        # the part B (a single row) has the weight of the part A (three rows): 1/2 of the frequency in the last bin
        self.assertAlmostEqual(0.5, float(histogram.y_values[-1]))
        steps = [e for e in elements_by_mode if type(e).__name__ == "StepData"]
        self.assertTrue(steps)
        np.testing.assert_allclose([0.0, 1 / 6, 2 / 6, 3 / 6, 1.0], steps[0].y_values)
        single = [b for b in bars if len(b.y_values) == 1]
        self.assertAlmostEqual(6.0, float(single[0].y_values[0]))

    def test_symmetric_histogram_uses_the_weights(self):
        analyzer = ScalarNumericAnalyzer()
        analyzer.histogram_symmetric = True
        _, jobs = self.reduce(analyzer, self.frame(), ["v"], selected_render_modes=["histogram"], weight_by="p")
        bars = [e for job in jobs for pds in job.pds_by_group_name.values() for e in pds if type(e).__name__ == "BarData"]
        self.assertAlmostEqual(1.0, float(np.sum(bars[0].y_values)))

    def test_refused_cases(self):
        with self.assertRaisesRegex(ValueError, "boxplot"):
            self.analyze(self.frame(), modes=("boxplot",), weight_by="p")
        analyzer = ScalarNumericAnalyzer()
        analyzer.histogram_show_counts = True
        with self.assertRaisesRegex(ValueError, "histogram_show_counts"):
            self.reduce(analyzer, self.frame(), ["v"], selected_render_modes=["histogram"], weight_by="p")
        with self.assertRaisesRegex(ValueError, "not a column"):
            self.analyze(self.frame(), weight_by="nope")
        with self.assertRaisesRegex(ValueError, "no value"):
            self.analyze(self.frame(parts=["A", "A", None, "B"]), weight_by="p")
        with self.assertRaisesRegex(ValueError, "weight_mode"):
            self.analyze(self.frame(), weight_by="p", weight_mode="median")
        with self.assertRaisesRegex(ValueError, "needs weight_by"):
            self.analyze(self.frame(), weight_mode="group")

    def test_other_analyzers_refuse_the_option(self):
        df = pd.DataFrame(dict(x=[1, 2, 3, 4.0], y=[1, 2, 3, 5.0], p=list("AABB")))
        with self.assertRaisesRegex(ValueError, "does not support weight_by"):
            self.reduce(enb.analysis.TwoNumericAnalyzer(), df, [("x", "y")], weight_by="p")

    def test_the_cache_of_statistics_does_not_mix_weighted_and_plain_runs(self):
        analyzer = ScalarNumericAnalyzer()
        df = self.frame()
        analyzer._stats_cache = {}
        analyzer._stats_scope_token = None
        first = self.reduce(analyzer, df, ["v"], selected_render_modes=["hbar"], show_global=True)[0]
        second = self.reduce(analyzer, df, ["v"], selected_render_modes=["hbar"], show_global=True, weight_by="p")[0]
        self.assertAlmostEqual(4.0, first.iloc[0]["v_avg"])
        self.assertAlmostEqual(6.0, second.iloc[0]["v_avg"])


class DeclaredPlotTest(AnalyzerStatsTest):
    def test_plots_of_enb_analysis_take_weight_by(self):
        df = pd.DataFrame(dict(v=VALUES, p=PARTS))
        summary, jobs = self.declared(enb.analysis.Histogram("v", weight_by="p"), df, draw_figures=True)
        bars = [e for pds in jobs[0].pds_by_group_name.values() for e in pds if type(e).__name__ == "BarData"]
        self.assertAlmostEqual(0.5, float(bars[0].y_values[-1]))
        self.assertAlmostEqual(6.0, summary.iloc[0]["v_avg"])

    def test_the_weight_column_must_exist(self):
        analysis = enb.analysis.Analysis(df=pd.DataFrame(dict(v=VALUES, p=PARTS)))
        problems = analysis.problems(enb.analysis.Histogram("v", weight_by="nope"))
        self.assertTrue(any("'nope' is not a column" in problem for problem in problems), problems)
        self.assertEqual([], analysis.problems(enb.analysis.Histogram("v", weight_by="p")))


class WorkerTest(AnalyzerStatsTest):
    def test_workers_get_the_weight_column(self):
        enb.config.options.plot_dir = f"{self.tmp.name}/plots"
        analyzer = ScalarNumericAnalyzer()
        analyzer.serial_summary = False
        df = pd.DataFrame(dict(v=VALUES, p=PARTS, other=range(4)))
        summary = analyzer.get_df(df, ["v"], selected_render_modes=["hbar"], weight_by="p", show_global=True)
        self.assertAlmostEqual(6.0, summary.iloc[0]["v_avg"])
        self.assertEqual({"v", "p"}, analyzer._needed_columns(analyzer.plan(
            df, ["v"], selected_render_modes=["hbar"], weight_by="p")) - {"task_name", "family_label"})
        analyzer._queue.clear()


class JointWeightTest(AnalyzerStatsTest):
    def test_cells_and_all_row_column_and_cell_weigh_the_parts_the_same(self):
        df = pd.DataFrame(dict(c=["a"] * 4 + ["b"] * 2, r=["x"] * 6, v=[1, 2, 3, 10, 5, 7], p=list("AAABCC")))
        summary, _ = self.reduce(ScalarNumericJointAnalyzer(), df, [("c", "r", "v")], weight_by="p",
                                 show_global_row=True, show_global_column=True)
        row = summary.iloc[0]
        avg, std, groups = row["c_r_v_avg"], row["c_r_v_std"], row["c_r_v_groups"]
        self.assertAlmostEqual(6.0, avg[("a", "x")])
        self.assertAlmostEqual(math.sqrt(24.5), std[("a", "x")])
        self.assertAlmostEqual(6.0, avg[("b", "x")])
        self.assertEqual(1, groups[("b", "x")])
        # The "All" column pools both cells: A (1, 2, 3), B (10), C (5, 7)
        self.assertAlmostEqual(np.mean([2.0, 10.0, 6.0]), avg[(None, "x")])
        self.assertEqual(3, groups[(None, "x")])
        self.assertAlmostEqual(avg[(None, "x")], avg[(None, None)])
        self.assertTrue(math.isnan(row["c_r_v_median"][("a", "x")]))

    def test_without_weights_the_table_is_the_usual_one(self):
        df = pd.DataFrame(dict(c=["a"] * 4, r=["x"] * 4, v=VALUES, p=PARTS))
        summary, _ = self.reduce(ScalarNumericJointAnalyzer(), df, [("c", "r", "v")])
        self.assertAlmostEqual(4.0, summary.iloc[0]["c_r_v_avg"][("a", "x")])
        self.assertNotIn("c_r_v_groups", summary.columns)


if __name__ == "__main__":
    unittest.main()
