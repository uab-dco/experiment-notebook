#!/usr/bin/env python3
"""Statistics of ScalarNumericAnalyzer: the numbers of the summary tables and those of the plot elements of its render
modes (histogram, hbar, boxplot, cdf), for each type of data and size of group."""
__author__ = "Miguel Hernández-Cabronero"

import math
import unittest

import numpy as np
import pandas as pd

from analyzer_stats import (AnalyzerStatsTest, INF, NAN, column, elements, expected_statistics)
import enb
from enb.analysis import ScalarNumericAnalyzer

MODES = ("histogram", "hbar", "boxplot", "cdf")

# name -> values of the column, each with the statistics of its finite ones
DATA = {
    "int": [3, 1, 4, 1, 5, 9, 2],
    "float": [0.5, -1.25, 3.5, 3.5, 10.0],
    "int and float with empty cells": pd.Series([1, 2.5, None, 4], dtype=object),
    "NaN cells": [1.0, NAN, 4.0, NAN, 7.0],
    "infinite cells": [1.0, 2.0, INF, -INF, 6.0],
    "one row": [3.0],
    "two distinct values": [12, 12, 16, 12],
    "two rows": [12.0, 16.0],
    "constant": [7.5, 7.5, 7.5],
    "negative": [-8, -2, -4],
}


def finite_values(values):
    return [float(v) for v in values if v is not None and math.isfinite(v)]


def quartiles(values):
    """The quartiles of the boxplots: linear interpolation of the plotting positions (i - 0.4) / (n + 0.2)."""
    ordered = sorted(values)
    n = len(ordered)
    positions = [(i - 0.4) / (n + 0.2) for i in range(1, n + 1)]
    result = []
    for q in (0.25, 0.5, 0.75):
        if q <= positions[0]:
            result.append(ordered[0])
        elif q >= positions[-1]:
            result.append(ordered[-1])
        else:
            i = max(i for i, p in enumerate(positions) if p <= q)
            weight = (q - positions[i]) / (positions[i + 1] - positions[i])
            result.append(ordered[i] + weight * (ordered[i + 1] - ordered[i]))
    return result


class ScalarStatsTest(AnalyzerStatsTest):
    def analyze(self, df, **kwargs):
        summary_df, jobs = self.reduce(ScalarNumericAnalyzer(), df, ["v"], **kwargs)
        return summary_df, jobs

    def assertElements(self, values, row, message, data_range=None):
        """The plot elements of the four modes of a group with these finite values. data_range: the range of the
        histogram (by default, that of the values)."""
        mean = expected_statistics(values)["avg"]
        std = expected_statistics(values)["std"]

        low, high = data_range if data_range is not None else (min(values), max(values))
        if low == high:
            high = low + 1
        counts = [0] * 4
        for v in values:
            counts[min(3, int((v - low) * 4 / (high - low)))] += 1
        plds = row["v_render-histogram"]
        bars, = elements(plds, "BarData")
        self.assertNumbers([c / len(values) for c in counts], bars.y_values, f"{message} histogram")
        self.assertNumbers([low + (i + 0.5) * (high - low) / 4 for i in range(4)], bars.x_values,
                           f"{message} histogram bins")
        marker, = elements(plds, "ScatterData")
        self.assertNumbers([mean], marker.x_values, f"{message} histogram average")
        deviation, = elements(plds, "ErrorLines")
        self.assertNumbers([mean], deviation.x_values, f"{message} histogram deviation center")
        self.assertNumbers([std], deviation.err_neg, f"{message} histogram deviation")
        self.assertNumbers([std], deviation.err_pos, f"{message} histogram deviation")

        bar, = row["v_render-hbar"]
        self.assertNumbers([mean], bar.y_values, f"{message} hbar")

        plds = row["v_render-boxplot"]
        q1, median, q3 = quartiles(values)
        box, = elements(plds, "Rectangle")
        self.assertNumbers([(q1 + q3) / 2], box.x_values, f"{message} box center")
        self.assertNumber(q3 - q1, box.width, f"{message} box width")
        line, = elements(plds, "LineSegment")
        self.assertNumbers([median], line.x_values, f"{message} box median")
        span, = elements(plds, "ErrorLines")
        self.assertNumbers([mean], span.x_values, f"{message} box mean")
        self.assertNumbers([mean - min(values)], span.err_neg, f"{message} box minimum")
        self.assertNumbers([max(values) - mean], span.err_pos, f"{message} box maximum")

        step, = row["v_render-cdf"]
        ordered = sorted(values)
        self.assertNumbers([ordered[0]] + ordered, step.x_values, f"{message} cdf")
        self.assertNumbers([i / len(values) for i in range(len(values) + 1)], step.y_values, f"{message} cdf")

    def analyzer(self):
        analyzer = ScalarNumericAnalyzer()
        analyzer.histogram_bin_count = 4
        return analyzer

    def test_each_type_and_size(self):
        for name, values in DATA.items():
            with self.subTest(name):
                summary_df, jobs = self.reduce(self.analyzer(), pd.DataFrame(dict(v=values)), ["v"],
                                            selected_render_modes=MODES)
                row = summary_df.iloc[0]
                self.assertEqual(len(values), row["group_size"])
                self.assertStatistics(finite_values(values), row, "v", name)
                self.assertElements(finite_values(values), row, name)
                self.assertEqual(set(MODES), {job.render_mode for job in jobs})

    def test_statistics_are_those_of_numpy(self):
        values = np.random.default_rng(3).normal(1000, 0.01, 1001)
        row = self.analyze(pd.DataFrame(dict(v=values)), selected_render_modes=[])[0].iloc[0]
        self.assertEqual(1001, row["v_count"])
        for name, expected in (("min", np.min(values)), ("max", np.max(values)), ("avg", np.mean(values)),
                               ("std", np.std(values, ddof=1)), ("median", np.median(values))):
            self.assertNumber(float(expected), row[f"v_{name}"], name)

    def test_boxplot_of_tiny_huge_and_almost_equal_values(self):
        for name, values in {"tiny": [1e-90, 2e-90], "huge": [1e90, 3e90], "almost equal": [1e9, 1e9 + 1e-6],
                             "a few units in the last place apart": [1.0, 1.0 + 2 ** -50]}.items():
            with self.subTest(name):
                previous = np.geterr()
                plds = self.analyze(pd.DataFrame(dict(v=values)),
                                    selected_render_modes=["boxplot"])[0].iloc[0]["v_render-boxplot"]
                q1, median, q3 = quartiles(values)
                mean = math.fsum(values) / 2
                line, = elements(plds, "LineSegment")
                self.assertNumbers([median], line.x_values, "median")
                box, = elements(plds, "Rectangle")
                self.assertAlmostEqual(1, box.width / (q3 - q1), delta=1e-6)
                span, = elements(plds, "ErrorLines")
                self.assertNumbers([mean], span.x_values, "mean")
                self.assertAlmostEqual(1, span.err_neg[0] / (mean - values[0]), delta=0.3)
                self.assertAlmostEqual(1, span.err_pos[0] / (values[1] - mean), delta=0.3)
                self.assertEqual(previous, np.geterr())

    def test_boxplot_of_constant_true_false(self):
        plds = self.analyze(pd.DataFrame(dict(v=[True, True])),
                            selected_render_modes=["boxplot"])[0].iloc[0]["v_render-boxplot"]
        line, = elements(plds, "LineSegment")
        self.assertNumbers([1], line.x_values)

    def test_groups_of_different_sizes_and_all(self):
        df = pd.DataFrame(dict(g=list("abababbbb"), v=[10, 1, 20, 2, 60, 3, 4, 5, 9]))
        groups = {"a": [10, 20, 60], "b": [1, 2, 3, 4, 5, 9]}
        for show_global in (False, True):
            summary_df = self.reduce(self.analyzer(), df, ["v"], selected_render_modes=MODES, group_by="g",
                                     show_global=show_global)[0]
            expected = dict(groups, All=list(df.v)) if show_global else groups
            self.assertEqual(sorted(expected), sorted(summary_df.group_label))
            for _, row in summary_df.iterrows():
                values = expected[row.group_label]
                self.assertEqual(len(values), row.group_size)
                self.assertStatistics(values, row, "v", row.group_label)
                # The bins of all groups are those of the range of the whole column
                self.assertElements(values, row, row.group_label, data_range=(1, 60))

    def test_reference_group(self):
        df = pd.DataFrame(dict(g=list("aabbb"), v=[1.0, 4.0, 10.0, NAN, 20.0]))
        mean = (1 + 4) / 2
        groups = {"a": [1 - mean, 4 - mean], "b": [10 - mean, 20 - mean]}
        summary_df = self.reduce(self.analyzer(), df, ["v"], group_by="g", reference_group="a")[0]
        for _, row in summary_df.iterrows():
            self.assertStatistics(groups[row.group_label], row, "v", row.group_label)
            if row.group_label == "b":
                bar, = elements(row["v_render-hbar"], "BarData")
                self.assertNumbers([15 - mean], bar.y_values)

    def test_reference_group_needs_an_existing_group(self):
        df = pd.DataFrame(dict(g=["a", "b"], v=[1, 2]))
        with self.assertRaises(ValueError):
            self.analyze(df, group_by="g", reference_group="z")
        with self.assertRaises(ValueError):
            self.analyze(df, reference_group="a")

    def test_no_finite_values_give_zeros_and_no_elements(self):
        for name, values in {"no rows": [], "all NaN": [NAN, NAN], "all infinite": [INF, -INF]}.items():
            with self.subTest(name):
                summary_df = self.analyze(pd.DataFrame(dict(v=pd.Series(values, dtype=float))),
                                          selected_render_modes=list(MODES))[0]
                row = summary_df.iloc[0]
                self.assertEqual(len(values), row["group_size"])
                self.assertStatistics([], row, "v", name)
                for mode in MODES:
                    self.assertEqual([], row[f"v_render-{mode}"])

    def test_group_without_finite_values_has_no_elements(self):
        df = pd.DataFrame(dict(g=list("aab"), v=[1.0, 2.0, NAN]))
        summary_df = self.analyze(df, group_by="g", selected_render_modes=list(MODES))[0]
        row = summary_df[summary_df.group_label == "b"].iloc[0]
        for mode in MODES:
            self.assertEqual([], row[f"v_render-{mode}"], mode)

    def test_constant_true_false(self):
        """A column that is only True (or only False) is taken as 1 (or 0)."""
        for value in (True, False):
            row = self.analyze(pd.DataFrame(dict(v=[value] * 3)),
                               selected_render_modes=["histogram", "hbar", "cdf"])[0].iloc[0]
            self.assertEqual((value, value, float(value), 0, float(value), 3),
                             tuple(row[f"v_{s}"] for s in ("min", "max", "avg", "std", "median", "count")))
            bar, = row["v_render-hbar"]
            self.assertEqual([float(value)], list(bar.y_values))

    def test_options_of_the_plots(self):
        analyzer = ScalarNumericAnalyzer()
        analyzer.histogram_show_counts = True
        analyzer.histogram_bin_width = 2
        analyzer.hbar_value_labels = True
        analyzer.hbar_value_format = "{:.3f}"
        analyzer.show_individual_samples = True
        values = [1.0, 2, 2, 6, 8, NAN, INF]
        row = self.reduce(analyzer, pd.DataFrame(dict(v=values)), ["v"],
                          selected_render_modes=list(MODES))[0].iloc[0]
        # Bins of width 2 from the smallest value, the last one narrower
        bars, = elements(row["v_render-histogram"], "BarData")
        self.assertNumbers([2, 4, 6, 7.5], bars.x_values, "bins")
        self.assertNumbers([3, 0, 1, 1], bars.y_values, "counts")
        bar, = row["v_render-hbar"]
        self.assertEqual(["3.800"], list(bar.value_labels))
        samples, = elements(row["v_render-boxplot"], "ScatterData")
        self.assertNumbers(finite_values(values), samples.x_values, "samples of the boxplot")

    def test_histogram_bins_of_the_differences(self):
        """With a baseline, the bins are those of the range of the differences."""
        analyzer = self.analyzer()
        df = pd.DataFrame(dict(g=list("aabb"), v=[10.0, 12, 13, 19]))
        summary_df = self.reduce(analyzer, df, ["v"], group_by="g", reference_group="a",
                                 selected_render_modes=["histogram"])[0]
        for _, row in summary_df.iterrows():
            bars, = elements(row["v_render-histogram"], "BarData")
            self.assertNumbers([0.125, 2.375, 4.625, 6.875], bars.x_values, "bins")  # from -1 to 8
            self.assertNumbers({"a": [1, 0, 0, 0], "b": [0, 0.5, 0, 0.5]}[row.group_label], bars.y_values,
                               row.group_label)

    def test_declared_mean_bars_of_numbers(self):
        df = pd.DataFrame(dict(g=list("aabbb"), v=[2.0, 4, 10, 11, NAN]))
        summary_df, jobs = self.declared(enb.analysis.MeanBars("v", group_by="g"), df)
        for _, row in summary_df.iterrows():
            values = {"a": [2, 4], "b": [10, 11]}[row.group_label]
            self.assertStatistics(values, row, "v", row.group_label)
            bar, = elements(row["v_render-hbar"], "BarData")
            self.assertNumbers([sum(values) / 2], bar.y_values, row.group_label)
        # The bars start at zero and all of them fit
        self.assertEqual(0, jobs[0].config.x_min)
        self.assertGreaterEqual(jobs[0].config.x_max, 10.5)

    def test_refused_types(self):
        for name, values in {"true and false": [True, False, True], "text": ["a", "b", "c"],
                             "constant text": ["a", "a"], "lists": column([[1, 2], [3]]),
                             "dictionaries": column([{"a": 1}, {"a": 2}]),
                             "pictures": column([np.zeros((2, 2)), np.ones((2, 2))])}.items():
            with self.subTest(name), self.assertRaises((enb.tables.ColumnFailedError, TypeError, ValueError)):
                self.analyze(pd.DataFrame(dict(v=values)))

    def test_mean_bars_of_true_false_are_shares(self):
        """enb.Analysis draws the bars of the share of true, leaving empty cells out."""
        df = pd.DataFrame(dict(g=list("aaab"), v=pd.Series([True, False, True, None], dtype=object)))
        row = self.declared(enb.analysis.MeanBars("v"), df)[0].iloc[0]
        self.assertStatistics([1, 0, 1], row, "v")
        bar, = row["v_render-hbar"]
        self.assertNumbers([2 / 3], bar.y_values)


if __name__ == "__main__":
    unittest.main()
