#!/usr/bin/env python3
"""Numbers of the plots of enb.Analysis of cells that are not one number (lists, dictionaries, text, true and false),
drawn by CellValueAnalyzer: the rows of its table and the elements of the plots."""
__author__ = "Miguel Hernández-Cabronero"

import math
import statistics
import unittest

import numpy as np
import pandas as pd

from analyzer_stats import AnalyzerStatsTest, INF, NAN, column, elements
import enb
from enb.analysis import Boxplot, CDF, Colormap, Histogram, InputTypeError, Line, MeanBars, Scatter


def label(key):
    """Keys are labels or numbers in the tables of the plots: compare them as text."""
    return f"{key:g}" if isinstance(key, (float, np.floating)) else str(key)


class CellStatsTest(AnalyzerStatsTest):
    def analyze(self, spec, draw_figures=False, **columns):
        df = pd.DataFrame({name: column(values) if any(isinstance(v, (list, dict)) for v in values) else values
                           for name, values in columns.items()})
        summary_df, jobs = self.declared(spec, df, draw_figures=draw_figures)
        return summary_df, jobs

    def values(self, summary_df):
        """{(group, key, series): value} of the table of the plot."""
        found = {}
        for row in summary_df.itertuples():
            series = None if pd.isna(row.series) else row.series
            self.assertNotIn((row.group_label, label(row.key), series), found, "repeated row")
            found[row.group_label, label(row.key), series] = row.value
        return found

    def assertRows(self, expected, summary_df, group="All", message=""):
        """expected: {key or (key, series): value} of one group."""
        expected = {(label(key[0]), key[1]) if isinstance(key, tuple) else label(key): value
                    for key, value in expected.items()}
        found = self.values(summary_df)
        found = {(key if series is None else (key, series)): value
                 for (name, key, series), value in found.items() if name == group}
        self.assertEqual(set(expected), set(found), message)
        for key, value in expected.items():
            self.assertNumber(value, found[key], f"{message} {key}")

    def plds(self, jobs, group="All"):
        return jobs[0].pds_by_group_name[group]

    def test_mean_bars(self):
        data = {
            "lists": ([[1, 2, 3], [3, 4], [5]], {0: 3, 1: 3, 2: 3}),
            "dictionaries": ([{"a": 1.5, "b": 2}, {"a": 2.5}], {"a": 2, "b": 2}),
            "two distinct values": ([[12], [16], [12], [12]], {0: 13}),
            "constant": ([[5, 5], [5, 5]], {0: 5, 1: 5}),
            "one row": ([{"a": -3}], {"a": -3}),
            "missing values": ([{"a": 1.0, "b": None}, {"a": NAN}, None, {"a": 2.0}], {"a": 1.5}),
            "true and false": ([[True, False], [True, True], [False]], {0: 2 / 3, 1: 0.5}),
        }
        for name, (cells, expected) in data.items():
            with self.subTest(name):
                summary_df, jobs = self.analyze(MeanBars("v"), v=cells)
                self.assertRows(expected, summary_df, message=name)
                bars, = self.plds(jobs)
                self.assertNumbers(expected.values(), bars.y_values, name)
                self.draw(jobs)

    def test_mean_bars_of_groups(self):
        cells = [[1, 10], [3], [5, 30], [7, 50], [9]]
        summary_df, jobs = self.analyze(MeanBars("v", group_by="g"), v=cells, g=list("abbab"))
        for group, expected in (("a", {0: 4, 1: 30}), ("b", {0: (3 + 5 + 9) / 3, 1: 30})):
            self.assertRows(expected, summary_df, group)
            bars, = self.plds(jobs, group)
            self.assertNumbers(expected.values(), bars.y_values, group)
        self.assertEqual({"a": 2, "b": 3}, dict(zip(summary_df.group_label, summary_df.group_size)))

    def test_boxplot(self):
        cells = [[1, 7], [2], [3, 9], [4], [NAN, INF]]
        summary_df, jobs = self.analyze(Boxplot("v"), v=cells)
        # Quartiles by linear interpolation of the plotting positions (i - 0.4) / (n + 0.2)
        first = dict(min=1, q1=1.45, median=2.5, mean=2.5, q3=3.55, max=4)
        expected = {(0, statistic): value for statistic, value in first.items()}
        expected.update({(1, statistic): value for statistic, value in
                         dict(min=7, q1=7, median=8, mean=8, q3=9, max=9).items()})
        self.assertRows(expected, summary_df)
        plds = self.plds(jobs)
        boxes, medians = elements(plds, "Rectangle"), elements(plds, "LineSegment")
        means = elements(plds, "ErrorLines")
        self.assertNumbers([2.5, 8], [b.y_values[0] for b in boxes], "box centers")
        self.assertNumbers([2.1, 2], [b.height for b in boxes], "box heights")
        self.assertNumbers([2.5, 8], [m.y_values[0] for m in medians], "medians")
        self.assertNumbers([1.5, 1], [m.err_neg[0] for m in means], "minima")
        self.assertNumbers([1.5, 1], [m.err_pos[0] for m in means], "maxima")
        self.draw(jobs)

    def test_edge_sizes(self):
        """One row, two distinct values and constant values in boxplots, CDFs and histograms."""
        data = {
            "one row": ([[4]], (4, 4, 4, 4, 4, 4), {4.0: 1.0}, {"4": 1.0}),
            "two distinct values": ([[12], [16]], (12, 12, 14, 14, 16, 16), {12.0: 0.5, 16.0: 1.0},
                                    {"12": 0.5, "16": 0.5}),
            "constant": ([[7], [7], [7]], (7, 7, 7, 7, 7, 7), {7.0: 1.0}, {"7": 1.0}),
        }
        for name, (cells, box, cdf, histogram) in data.items():
            with self.subTest(name):
                summary_df, jobs = self.analyze(Boxplot("v"), v=cells)
                statistics_of_box = dict(zip(("min", "q1", "median", "mean", "q3", "max"), box))
                self.assertRows({(0, statistic): value for statistic, value in statistics_of_box.items()},
                                summary_df, message=name)
                self.draw(jobs)
                summary_df, jobs = self.analyze(CDF("v"), v=cells)
                self.assertRows(cdf, summary_df, message=name)
                self.draw(jobs)
                summary_df, jobs = self.analyze(Histogram("v"), v=cells)
                self.assertRows(histogram, summary_df, message=name)
                self.draw(jobs)

    def test_histogram_of_values(self):
        data = {
            "text": (["a", "b", "a", "a"], {"a": 3, "b": 1}),
            "true and false": ([True, False, True, True], {"False": 1, "True": 3}),
            "lists of integers": ([[1, 2, 2], [2, 5], []], {"1": 1, "2": 3, "5": 1}),
            "lists of text": ([["x", "y"], ["x"]], {"x": 2, "y": 1}),
            "lists of true and false": ([[True, True], [False]], {"False": 1, "True": 2}),
        }
        for name, (cells, counts) in data.items():
            total = sum(counts.values())
            for show, divisor in (("frequency", total), ("sum", 1), ("mean", len(cells))):
                if name in ("text", "true and false") and show == "mean":
                    continue
                with self.subTest(name=name, show=show):
                    summary_df, jobs = self.analyze(Histogram("v", show=show), v=cells)
                    expected = {key: count / divisor for key, count in counts.items()}
                    self.assertRows(expected, summary_df, message=name)
                    bars, = self.plds(jobs)
                    self.assertNumbers(expected.values(), bars.y_values, name)

    def test_histogram_of_numbers_of_long_or_mixed_writing(self):
        # Integers written as floats, from a million on
        summary_df = self.analyze(Histogram("v", show="sum"), v=[[1000000.0, 2000000.0], [1000000.0]])[0]
        self.assertEqual({1000000: 2, 2000000: 1}, {int(float(r.key)): r.value for r in summary_df.itertuples()})
        # True and false among numbers count as 1 and 0
        summary_df = self.analyze(Histogram("v", show="sum"), v=[[True, 2], [1, False]])[0]
        self.assertRows({"0": 1, "1": 2, "2": 1}, summary_df)
        # Keys that the short labels do not tell apart
        for keys in ((1000000.0, 1000001.0), (0.1, 0.1 + 1e-9)):
            with self.subTest(keys=keys):
                summary_df, jobs = self.analyze(Histogram("v", mode="counts", show="sum"),
                                                v=[{keys[0]: 2, keys[1]: 3}])
                self.assertEqual(2, len(set(summary_df.key)))
                self.assertEqual({keys[0]: 2, keys[1]: 3},
                                 {float(r.key): r.value for r in summary_df.itertuples()})
                self.assertNumbers([2, 3], self.plds(jobs)[0].y_values)

    def test_histogram_bins_of_lists(self):
        cells = [[0.0, 0.5, 1.0], [2.5, 4.0], [4.0, INF, -INF]]
        summary_df, jobs = self.analyze(Histogram("v", bins=4, show="sum"), v=cells)
        expected = {"[0, 1)": 2, "[1, 2)": 1, "[2, 3)": 1, "[3, 4)": 2}
        self.assertRows(expected, summary_df)
        bars, = self.plds(jobs)
        self.assertNumbers([0.5, 1.5, 2.5, 3.5], bars.x_values)
        self.assertNumbers(expected.values(), bars.y_values)
        summary_df = self.analyze(Histogram("v", bin_width=1.5, show="sum"), v=cells)[0]
        self.assertRows({"[0, 1.5)": 3, "[1.5, 3)": 1, "[3, 4)": 2}, summary_df)

    def test_histogram_of_values_that_differ_by_rounding(self):
        summary_df, jobs = self.analyze(Histogram("v", bin_width=1, show="sum"), v=[[0.3, 0.1 + 0.2]])
        self.assertEqual([2], list(summary_df.value))
        self.assertNumbers([2], self.plds(jobs)[0].y_values)

    def test_histogram_of_groups(self):
        summary_df, jobs = self.analyze(Histogram("v", group_by="g"), v=[[1, 1], [2], [2], [2, 1, 1]],
                                        g=list("abbb"))
        self.assertRows({"1": 1.0, "2": 0.0}, summary_df, "a")
        self.assertRows({"1": 2 / 5, "2": 3 / 5}, summary_df, "b")
        self.assertNumbers([1, 0], self.plds(jobs, "a")[0].y_values)
        self.assertNumbers([0.4, 0.6], self.plds(jobs, "b")[0].y_values)

    def test_histogram_of_dictionaries(self):
        counts = [{"a": 3, "b": 1}, {"a": 1, "c": 5}]
        summary_df = self.analyze(Histogram("v", mode="counts", show="sum"), v=counts)[0]
        self.assertRows({"a": 4, "b": 1, "c": 5}, summary_df)
        summary_df = self.analyze(Histogram("v", mode="counts"), v=counts)[0]
        self.assertRows({"a": 0.4, "b": 0.1, "c": 0.5}, summary_df)
        # Numbers in pairs are added per key
        summary_df = self.analyze(Histogram("v", mode="pairs", show="sum"), v=[{"a": 1.5, "b": 2}, {"a": 3}])[0]
        self.assertRows({"a": 4.5, "b": 2}, summary_df)
        # Text in pairs is counted per key
        summary_df = self.analyze(Histogram("v", mode="pairs", show="sum"),
                                  v=[{"k": "x", "j": "y"}, {"k": "x"}])[0]
        self.assertRows({("x", "k"): 2, ("y", "k"): 0, ("x", "j"): 0, ("y", "j"): 1}, summary_df)
        # Dictionaries of counts per outer key
        summary_df = self.analyze(Histogram("v", mode="counts", show="sum", style="heatmap"),
                                  v=[{"a": {"a": 2, "b": 1}, "b": {"b": 4}}, {"a": {"b": 3}}])[0]
        self.assertRows({("a", "a"): 2, ("b", "a"): 4, ("a", "b"): 0, ("b", "b"): 4}, summary_df)

    def test_cdf(self):
        summary_df, jobs = self.analyze(CDF("v"), v=[[2, 1], [2, 4], []])
        self.assertRows({1.0: 0.25, 2.0: 0.75, 4.0: 1.0}, summary_df)
        step, = self.plds(jobs)
        self.assertNumbers([0, 0.25, 0.75, 1, 1], step.y_values)
        self.assertNumbers([1, 2, 4], step.x_values[1:-1])
        summary_df = self.analyze(CDF("v", mode="counts"), v=[{1: 2, 3: 1}, {2: 1, 5: 0}])[0]
        self.assertRows({1.0: 0.5, 2.0: 0.75, 3.0: 1.0, 5.0: 1.0}, summary_df)

    def test_points_per_position_or_key(self):
        """A scatter plot has one point per value, a line plot the mean of each position."""
        cells = [[5, 1], [3], [4, 2]]
        summary_df, jobs = self.analyze(Scatter("v"), v=cells)
        self.assertEqual([("0", 5), ("1", 1), ("0", 3), ("0", 4), ("1", 2)],
                         [(label(r.key), r.value) for r in summary_df.itertuples()])
        points, = self.plds(jobs)
        self.assertNumbers([0, 1, 0, 0, 1], points.x_values)
        self.assertNumbers([5, 1, 3, 4, 2], points.y_values)
        row = self.analyze(Line("v"), v=cells)[0].iloc[0]
        self.assertEqual({0: 4.0, 1: 1.5}, row["v_avg"])
        line, = elements(row["v_render-line"], "LineData")
        self.assertNumbers([4, 1.5], line.y_values)

    def test_line_over_text_averages_each_label(self):
        summary_df, jobs = self.analyze(Line("t", "y"), t=list("qpqpqr"), y=[10, 1, 20, 2, 60, NAN])
        self.assertRows({"q": 30, "p": 1.5}, summary_df)
        line = self.plds(jobs)[0]
        self.assertNumbers([30, 1.5], line.y_values)
        bars, = elements(self.plds(jobs), "ErrorLines")
        self.assertNumbers([statistics.stdev([10, 20, 60]), statistics.stdev([1, 2])], bars.err_neg)

    def test_line_of_true_false_is_the_share_of_true(self):
        summary_df, jobs = self.analyze(Line("x", "y"), x=[2, 1, 2, 1, 2], y=[True, True, False, True, False])
        self.assertRows({1.0: 1.0, 2.0: 1 / 3}, summary_df)
        line = self.plds(jobs)[0]
        self.assertNumbers([1, 2], line.x_values)
        self.assertNumbers([1, 1 / 3], line.y_values)

    def test_colormap(self):
        cells = [{("a", "x"): 1.0, ("b", "y"): 4.0}, {("a", "x"): 2.0}, {("b", "x"): True}]
        summary_df, jobs = self.analyze(Colormap("v"), v=cells)
        self.assertRows({("a", "x"): 1.5, ("b", "y"): 4.0, ("b", "x"): 1.0}, summary_df)
        matrix, = self.plds(jobs)
        self.assertNumbers([1.5, NAN, 1, 4], np.ravel(matrix.matrix_values))
        self.assertEqual((1.0, 4.0), (matrix.vmin, matrix.vmax))
        self.draw(jobs)

    def test_matrices_that_are_not_square(self):
        cells = [{("a", "x"): 1.0, ("b", "x"): 3.0, ("c", "x"): 4.0}, {("a", "x"): 2.0}]
        summary_df, jobs = self.analyze(Colormap("v"), v=cells)
        self.assertRows({("a", "x"): 1.5, ("b", "x"): 3.0, ("c", "x"): 4.0}, summary_df)
        matrix, = self.plds(jobs)
        self.assertEqual((3, 1), matrix.matrix_values.shape)
        self.assertNumbers([1.5, 3, 4], np.ravel(matrix.matrix_values))
        self.draw(jobs)
        # A heatmap of two keys with three values
        cells = [{"p": "x", "q": "y"}, {"p": "z", "q": "x"}]
        summary_df, jobs = self.analyze(Histogram("v", mode="pairs", style="heatmap", show="sum"), v=cells)
        self.assertRows({("x", "p"): 1, ("y", "p"): 0, ("z", "p"): 1, ("x", "q"): 1, ("y", "q"): 1,
                         ("z", "q"): 0}, summary_df)
        matrix, = self.plds(jobs)
        self.assertEqual((2, 3), matrix.matrix_values.shape)
        self.draw(jobs)

    def test_infinite_values_are_left_out(self):
        cells = [{"a": 1.0, "b": INF}, {"a": 3.0, "b": -INF}, {"a": INF}]
        summary_df, jobs = self.analyze(MeanBars("v"), v=cells)
        self.assertRows({"a": 2}, summary_df)
        self.assertNumbers([2], self.plds(jobs)[0].y_values)
        self.draw(jobs)
        self.draw(self.analyze(MeanBars("v"), v=[[INF], [-INF]])[1])

        cells = [{("a", "x"): 1.0, ("b", "y"): INF}, {("a", "x"): INF, ("a", "y"): 2.0}]
        summary_df, jobs = self.analyze(Colormap("v"), v=cells)
        self.assertRows({("a", "x"): 1, ("a", "y"): 2}, summary_df)
        matrix, = self.plds(jobs)
        self.assertNumbers([1, 2, NAN, NAN], np.ravel(matrix.matrix_values))
        self.assertEqual((1, 2), (matrix.vmin, matrix.vmax))
        self.draw(jobs)
        self.draw(self.analyze(Colormap("v"), v=[{("a", "x"): INF}])[1])

        summary_df, jobs = self.analyze(Histogram("v", mode="counts", show="sum", style="heatmap"),
                                        v=[{"o": {"a": INF, "b": 1}}, {"o": {"b": 2}}])
        self.assertRows({("a", "o"): 0, ("b", "o"): 3}, summary_df)
        self.draw(jobs)
        summary_df, jobs = self.analyze(CDF("v", mode="counts"), v=[{1: INF, 2: 1, 3: 3}])
        self.assertRows({2.0: 0.25, 3.0: 1.0}, summary_df)
        self.draw(jobs)

    def test_infinite_positions_do_not_set_the_axes(self):
        summary_df, jobs = self.analyze(CDF("v"), v=[[1, INF], [2, -INF]])
        self.assertRows({1.0: 0.5, 2.0: 1.0}, summary_df)
        step, = self.plds(jobs)
        self.assertNumbers([0.95, 1, 2, 2.05], step.x_values)
        self.assertNumbers([0.95, 2.05], [jobs[0].config.x_min, jobs[0].config.x_max], "limits of x")
        self.draw(jobs)
        for spec in (Line("x", "y"), Scatter("x", "y")):
            with self.subTest(type(spec).__name__):
                jobs = self.analyze(spec, x=[1, 2, INF], y=[True, False, True])[1]
                self.assertNumbers([0.92, 2.08], [jobs[0].config.x_min, jobs[0].config.x_max], "limits of x")
                self.draw(jobs)

    def test_refused_types(self):
        refused = {
            "mean bars of text": (MeanBars("v"), [["a"], ["b"]]),
            "boxplot of true and false": (Boxplot("v"), [[True], [False]]),
            "boxplot of text": (Boxplot("v"), [{"a": "x"}]),
            "CDF of text": (CDF("v"), [["a"]]),
            "histogram of dictionaries without mode": (Histogram("v"), [{"a": 1}]),
            "colormap without pairs": (Colormap("v"), [{"a": 1}]),
            "lists of two types": (MeanBars("v"), [[1, "a"]]),
        }
        for name, (spec, cells) in refused.items():
            with self.subTest(name), self.assertRaises(ValueError):
                self.analyze(spec, v=cells)

    def test_pictures_are_refused(self):
        pictures = [np.zeros((3, 3)), np.ones((3, 3))]
        for spec in (Scatter("v"), Line("v"), MeanBars("v"), Boxplot("v"), Histogram("v"), CDF("v"), Colormap("v")):
            with self.subTest(spec=type(spec).__name__), self.assertRaises(ValueError):
                self.analyze(spec, v=pictures)

    def test_baseline_is_refused(self):
        with self.assertRaises(ValueError):
            self.analyze(MeanBars("v", group_by="g", baseline="a"), v=[[1], [2]], g=["a", "b"])

    def test_without_values(self):
        for spec in (MeanBars("v"), Boxplot("v"), Histogram("v")):
            with self.subTest(spec=type(spec).__name__), self.assertRaises(ValueError):
                self.analyze(spec, v=[[], []])


if __name__ == "__main__":
    unittest.main()
