#!/usr/bin/env python3
"""Statistics of TwoNumericAnalyzer (scatter and line, also as drawn by enb.Analysis): those of each column, the
correlations and fits, the points and bars of the plots, baselines, targets and spreads."""
__author__ = "Miguel Hernández-Cabronero"

import math
import unittest

import numpy as np
import pandas as pd

from analyzer_stats import AnalyzerStatsTest, INF, NAN, elements, expected_statistics
import enb
from enb.analysis import Line, Scatter, TwoNumericAnalyzer

CORRELATIONS = ("pearson_correlation", "pearson_correlation_pvalue", "spearman_correlation",
                "spearman_correlation_pvalue", "linear_lse_slope", "linear_lse_intercept")


def finite(values):
    return [float(v) for v in values if math.isfinite(v)]


def mean(values):
    return math.fsum(values) / len(values)


def ranks(values):
    """1, 2, 3... in increasing order, ties share the mean of their ranks."""
    ordered = sorted(values)
    return [ordered.index(v) + 1 + (ordered.count(v) - 1) / 2 for v in values]


def pearson(x, y):
    mx, my = mean(x), mean(y)
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / math.sqrt(
        sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y))


def slope_and_intercept(x, y):
    mx, my = mean(x), mean(y)
    slope = sum((a - mx) * (b - my) for a, b in zip(x, y)) / sum((a - mx) ** 2 for a in x)
    return slope, my - slope * mx


class TwoStatsTest(AnalyzerStatsTest):
    def analyze(self, x, y, mode, analyzer=None, **kwargs):
        analyzer = analyzer if analyzer is not None else TwoNumericAnalyzer()
        df = pd.DataFrame(dict(x=x, y=y, **{k: kwargs.pop(k) for k in list(kwargs) if k == "g"}))
        return self.reduce(analyzer, df, [("x", "y")], selected_render_modes=[mode], **kwargs)

    def assertColumnStatistics(self, x, y, row, message=""):
        self.assertStatistics(finite(x), row, "x", message)
        self.assertStatistics(finite(y), row, "y", message)

    def test_each_type_and_size(self):
        data = {
            "int": ([1, 2, 3, 4], [10, 30, 20, 60]),
            "float": ([0.5, 1.5, 2.5, 4.0], [-1.0, 0.25, 0.25, 8.0]),
            "two distinct values": ([12, 16, 12, 16], [3, 3, 5, 5]),
            "two rows": ([12, 16], [1, 2]),
            "constant": ([5, 5, 5, 5], [2, 2, 2, 2]),
            "one row": ([3], [4]),
            "int and float": (pd.Series([1, 2.5, 3, 7], dtype=object), [4, 3, 2, 1]),
            "infinite y": ([1, 2, 3], [1.0, INF, -INF]),
        }
        for name, (x, y) in data.items():
            for mode in ("scatter", "line"):
                with self.subTest(name=name, mode=mode):
                    summary_df, jobs = self.analyze(x, y, mode)
                    row = summary_df.iloc[0]
                    x_values, y_values = [float(v) for v in x], [float(v) for v in y]
                    self.assertColumnStatistics(x_values, y_values, row, name)
                    self.assertEqual(len(x), row["group_size"])
                    plds = row[f"('x', 'y')_render-{mode}"]
                    if mode == "scatter":
                        point, samples = elements(plds, "ScatterData")
                        x_stats, y_stats = (expected_statistics(finite(v)) for v in (x_values, y_values))
                        self.assertNumbers([x_stats["avg"]], point.x_values, "average x")
                        self.assertNumbers([y_stats["avg"]], point.y_values, "average y")
                        self.assertNumbers(x_values, samples.x_values, "samples")
                        self.assertNumbers(y_values, samples.y_values, "samples")
                        x_bar, y_bar = elements(plds, "ErrorLines")
                        self.assertNumbers([x_stats["std"]], x_bar.err_neg, "x deviation")
                        self.assertNumbers([x_stats["std"]], x_bar.err_pos, "x deviation")
                        self.assertNumbers([y_stats["std"]], y_bar.err_neg, "y deviation")
                        self.assertNumbers([y_stats["std"]], y_bar.err_pos, "y deviation")
                    else:
                        line, = elements(plds, "LineData")
                        ordered = sorted(zip(x_values, y_values))
                        self.assertNumbers([p[0] for p in ordered], line.x_values, "line x")
                        self.assertNumbers([p[1] for p in ordered], line.y_values, "line y")

    def test_one_finite_tiny_and_huge_values(self):
        for name, (x, y) in {"one finite y": ([1, 2, 3], [NAN, 5.0, NAN]), "tiny": ([1, 2], [1e-90, 2e-90]),
                             "huge": ([1e90, 3e90], [1, 2])}.items():
            for mode in ("scatter", "line"):
                with self.subTest(name=name, mode=mode):
                    row = self.analyze(x, y, mode)[0].iloc[0]
                    self.assertColumnStatistics(x, y, row, name)

    def test_no_rows(self):
        summary_df, jobs = self.analyze(pd.Series([], dtype=float), pd.Series([], dtype=float), "scatter")
        row = summary_df.iloc[0]
        self.assertColumnStatistics([], [], row)
        self.assertEqual(0, row["group_size"])
        self.assertNoAverage(row["('x', 'y')_render-scatter"])
        self.draw(jobs)

    def assertNoAverage(self, plds):
        """No point of the average (the only scatter left is that of the samples) nor bars."""
        self.assertEqual([], elements(plds, "ErrorLines"))
        self.assertEqual(1, len(elements(plds, "ScatterData")))

    def test_group_without_finite_values_has_no_average(self):
        for name, (x, y) in {"y": ([1, 2, 3], [NAN, 1.0, 2.0]), "x": ([INF, 2, 3], [5.0, 1.0, 2.0])}.items():
            with self.subTest(name):
                summary_df, jobs = self.analyze(x, y, "scatter", g=list("abb"), group_by="g")
                plds = dict(zip(summary_df.group_label, summary_df["('x', 'y')_render-scatter"]))
                self.assertNoAverage(plds["a"])
                point = elements(plds["b"], "ScatterData")[0]
                self.assertNumbers([2.5], point.x_values)
                self.assertNumbers([1.5], point.y_values)
                self.draw(jobs)

    def test_line_leaves_out_the_rows_without_x(self):
        summary_df, jobs = self.analyze([3, NAN, 1, 2], [30, 99, 10, 20], "line")
        line, = elements(summary_df.iloc[0]["('x', 'y')_render-line"], "LineData")
        self.assertNumbers([1, 2, 3], line.x_values)
        self.assertNumbers([10, 20, 30], line.y_values)
        self.draw(jobs)

    def test_line_without_rows(self):
        summary_df, jobs = self.analyze(pd.Series([], dtype=float), pd.Series([], dtype=float), "line")
        line, = elements(summary_df.iloc[0]["('x', 'y')_render-line"], "LineData")
        self.assertNumbers([], line.x_values)
        self.draw(jobs)

    def test_line_averaging_the_rows_with_the_same_x(self):
        analyzer = TwoNumericAnalyzer()
        analyzer.average_identical_x = True
        summary_df = self.analyze([2, 1, 1, 1, 3, 2], [8, 10, NAN, 20, NAN, 4], "line", analyzer=analyzer)[0]
        line, = elements(summary_df.iloc[0]["('x', 'y')_render-line"], "LineData")
        self.assertNumbers([1, 2, 3], line.x_values)
        self.assertNumbers([15, 6, NAN], line.y_values)

    def test_correlations_and_fit(self):
        """With 4 rows the two-sided p-values of the correlations are 1 - |r|."""
        x, y = [1, 2, 3, 7], [2, 7, 5, 9]
        row = self.analyze(x, y, "scatter")[0].iloc[0]
        r, rho = pearson(x, y), pearson(ranks(x), ranks(y))
        slope, intercept = slope_and_intercept(x, y)
        for name, expected in zip(CORRELATIONS, (r, 1 - abs(r), rho, 1 - abs(rho), slope, intercept)):
            self.assertNumber(expected, row[f"x_y_{name}"], name)

    def test_correlations_use_the_rows_with_both_values(self):
        x, y = [1, 2, NAN, 3, 4, 7, INF], [2, 7, 100, NAN, 5, 9, 1]
        row = self.analyze(x, y, "scatter")[0].iloc[0]
        x_pairs, y_pairs = [1, 2, 4, 7], [2, 7, 5, 9]
        r, rho = pearson(x_pairs, y_pairs), pearson(ranks(x_pairs), ranks(y_pairs))
        slope, intercept = slope_and_intercept(x_pairs, y_pairs)
        for name, expected in zip(CORRELATIONS, (r, 1 - abs(r), rho, 1 - abs(rho), slope, intercept)):
            self.assertNumber(expected, row[f"x_y_{name}"], name)
        # One NaN in each column, in different rows
        row = self.analyze([1, NAN, 3, 4], [2, 5, NAN, 8], "scatter")[0].iloc[0]
        self.assertNumber(2, row["x_y_linear_lse_slope"])

    def test_undefined_correlations_are_infinity(self):
        for name, (x, y) in {"constant x": ([2, 2, 2], [1, 2, 3]), "one row": ([1], [2])}.items():
            with self.subTest(name):
                row = self.analyze(x, y, "scatter")[0].iloc[0]
                for correlation in CORRELATIONS:
                    self.assertEqual(INF, row[f"x_y_{correlation}"], correlation)

    def test_linear_regression_line(self):
        analyzer = TwoNumericAnalyzer()
        analyzer.show_linear_regression = True
        x, y = [3, 1, 2], [6.5, 2, 4]
        plds = self.analyze(x, y, "scatter", analyzer=analyzer)[0].iloc[0]["('x', 'y')_render-scatter"]
        slope, intercept = slope_and_intercept(x, y)
        line, = elements(plds, "LineData")
        self.assertNumbers([1, 3], line.x_values)
        self.assertNumbers([intercept + slope, intercept + 3 * slope], line.y_values)

    def test_groups_of_different_sizes(self):
        x = [1, 2, 3, 4, 5, 6, 7]
        y = [10, 2, 30, 4, 50, 9, 70]
        g = list("abababb")
        for show_global in (False, True):
            summary_df = self.analyze(x, y, "scatter", g=g, group_by="g", show_global=show_global)[0]
            groups = {name: [i for i in range(len(g)) if g[i] == name] for name in "ab"}
            if show_global:
                groups["All"] = list(range(len(g)))
            self.assertEqual(sorted(groups), sorted(summary_df.group_label))
            for _, row in summary_df.iterrows():
                group_x = [x[i] for i in groups[row.group_label]]
                group_y = [y[i] for i in groups[row.group_label]]
                self.assertEqual(len(group_x), row.group_size)
                self.assertColumnStatistics(group_x, group_y, row, row.group_label)
                slope, intercept = slope_and_intercept(group_x, group_y)
                self.assertNumber(pearson(group_x, group_y), row["x_y_pearson_correlation"])
                self.assertNumber(slope, row["x_y_linear_lse_slope"])
                self.assertNumber(intercept, row["x_y_linear_lse_intercept"])
                point = elements(row["('x', 'y')_render-scatter"], "ScatterData")[0]
                self.assertNumbers([mean(group_x)], point.x_values)
                self.assertNumbers([mean(group_y)], point.y_values)

    def test_scatter_reference_group(self):
        x, y, g = [1, 3, 10, 20, 30], [4, 8, 1, 2, 9], list("aabbb")
        summary_df = self.analyze(x, y, "scatter", g=g, group_by="g", reference_group="a")[0]
        differences_x, differences_y = [v - 2 for v in x], [v - 6 for v in y]
        for _, row in summary_df.iterrows():
            indices = [i for i in range(len(g)) if g[i] == row.group_label]
            self.assertColumnStatistics([differences_x[i] for i in indices], [differences_y[i] for i in indices], row)
            point = elements(row["('x', 'y')_render-scatter"], "ScatterData")[0]
            self.assertNumbers([mean([differences_x[i] for i in indices])], point.x_values)
            self.assertNumbers([mean([differences_y[i] for i in indices])], point.y_values)
        # The lines that mark the baseline, once, are at 0
        plds = [p for row in summary_df["('x', 'y')_render-scatter"] for p in row]
        vertical, = elements(plds, "VerticalLine")
        horizontal, = elements(plds, "HorizontalLine")
        self.assertNumbers([0, 0], [vertical.x_position, horizontal.y_position])

    def test_line_reference_group(self):
        """The baseline is, for each x, the mean of the y of the reference group at that x."""
        x, y, g = [1, 1, 2, 1, 2, 2], [1, 3, 10, 5, 14, 20], list("aaabbb")
        summary_df = self.analyze(x, y, "line", g=g, group_by="g", reference_group="a")[0]
        expected = {"a": [-1, 1, 0], "b": [3, 4, 10]}
        for _, row in summary_df.iterrows():
            self.assertStatistics(expected[row.group_label], row, "y", row.group_label)
            line = elements(row["('x', 'y')_render-line"], "LineData")[0]
            self.assertNumbers(expected[row.group_label], line.y_values)

    def test_line_reference_group_of_integers(self):
        """The differences of integers with the mean of the reference group need not be integers."""
        x, y, g = [1, 1, 2, 2, 1, 2], [1, 2, 3, 4, 5, 6], list("aaaabb")
        summary_df = self.analyze(x, y, "line", g=g, group_by="g", reference_group="a")[0]
        expected = {"a": [-0.5, 0.5, -0.5, 0.5], "b": [3.5, 2.5]}
        for _, row in summary_df.iterrows():
            self.assertStatistics(expected[row.group_label], row, "y", row.group_label)

    def test_reference_group_with_infinite_values(self):
        """The baseline is the mean of the finite values of the reference group."""
        x, y, g = [1, 2, 3, 1, 2], [2.0, 4.0, INF, 10.0, 20.0], list("aaabb")
        for mode, expected in (("scatter", {"a": [-1, 1], "b": [7, 17]}),
                               ("line", {"a": [0, 0], "b": [8, 16]})):
            with self.subTest(mode):
                summary_df, jobs = self.analyze(x, y, mode, g=g, group_by="g", reference_group="a")
                for _, row in summary_df.iterrows():
                    self.assertStatistics(expected[row.group_label], row, "y", row.group_label)
                    plds = row[f"('x', 'y')_render-{mode}"]
                    if mode == "scatter":
                        point = elements(plds, "ScatterData")[0]
                        self.assertNumbers([mean(expected[row.group_label])], point.y_values)
                    else:
                        line, = elements(plds, "LineData")
                        # There is no finite value of the reference at x = 3, so no difference there
                        self.assertNumbers(expected[row.group_label], [v for v in line.y_values if not math.isnan(v)])
                self.assertLess(jobs[0].config.y_min, min(expected["a"]) + 1e-9)
                self.assertGreater(jobs[0].config.y_max, max(expected["b"]) - 1e-9)
                self.draw(jobs)

    def test_line_reference_group_needs_the_same_x(self):
        df = pd.DataFrame(dict(x=[1.0, 2.0, 1.01, 2.0], y=[1.0, 2, 3, 4], g=list("aabb")))
        with self.assertRaisesRegex(ValueError, "no row with 'x' = .*1.01"):
            self.analyze(df.x, df.y, "line", g=df.g, group_by="g", reference_group="a")
        with self.assertRaisesRegex(ValueError, "no row with 'x' = .*1.01"):
            self.declared(Line("x", "y", group_by="g", baseline="a"), df)
        # The x of the reference group that other groups lack are fine
        self.analyze([1, 2, 1], [1, 2, 3], "line", g=list("aab"), group_by="g", reference_group="a")

    def test_line_reference_group_with_rows_without_x(self):
        """A row without x has no baseline: it is not in the statistics of the differences."""
        x, y, g = [1, NAN, 1, NAN, 2, 2], [1.0, 50, 4, 60, 10, 15], list("aabbab")
        summary_df = self.analyze(x, y, "line", g=g, group_by="g", reference_group="a")[0]
        for _, row in summary_df.iterrows():
            self.assertStatistics({"a": [0, 0], "b": [3, 5]}[row.group_label], row, "y", row.group_label)

    def test_reference_group_errors(self):
        for name, kwargs in {"unknown group": dict(g=["a", "b"], group_by="g", reference_group="z"),
                             "no group_by": dict(g=["a", "b"], reference_group="a")}.items():
            for mode in ("scatter", "line"):
                with self.subTest(name=name, mode=mode), self.assertRaises(ValueError):
                    self.analyze([1, 2], [3, 4], mode, **kwargs)

    def test_refused_types(self):
        for name, (x, y) in {"text x": (["a", "b"], [1, 2]), "text y": ([1, 2], ["a", "b"]),
                             "lists": ([[1], [2]], [1, 2]), "true and false": ([1, 2], [True, False])}.items():
            for mode in ("scatter", "line"):
                with self.subTest(name=name, mode=mode), \
                        self.assertRaises((enb.tables.ColumnFailedError, KeyError, TypeError)):
                    self.analyze(x, y, mode)

    def test_declared_scatter_and_fit(self):
        x, y = [1, 2, 3, 4], [2.0, 4.5, 5.0, 9.0]
        row = self.declared(Scatter("x", "y", fit=True), pd.DataFrame(dict(x=x, y=y)))[0].iloc[0]
        plds = row["('x', 'y')_render-scatter"]
        samples = elements(plds, "ScatterData")[-1]
        self.assertNumbers(x, samples.x_values)
        self.assertNumbers(y, samples.y_values)
        slope, intercept = slope_and_intercept(x, y)
        line, = elements(plds, "LineData")
        self.assertNumbers([1, 4], line.x_values)
        self.assertNumbers([intercept + slope, intercept + 4 * slope], line.y_values)
        self.assertNumber(pearson(x, y), line.fit_r)

    def assertLine(self, expected_x, expected_y, expected_std, plds):
        """The line, and the bars of one deviation of its points (those that are not 0)."""
        line = elements(plds, "LineData")[0]
        self.assertNumbers(expected_x, line.x_values, "x of the points")
        self.assertNumbers(expected_y, line.y_values, "y of the points")
        bars = [b for b in elements(plds, "ErrorLines") if b.vertical]
        deviating = [(x, s) for x, s in zip(expected_x, expected_std) if s > 0]
        if deviating:
            bar, = bars
            self.assertNumbers([x for x, _ in deviating], bar.x_values, "x of the bars")
            self.assertNumbers([s for _, s in deviating], bar.err_neg, "deviations")
            self.assertNumbers([s for _, s in deviating], bar.err_pos, "deviations")
        else:
            self.assertEqual([], bars)

    def test_declared_line_averages_the_rows_with_the_same_x(self):
        df = pd.DataFrame(dict(x=[2, 1, 2, 1, 3, 1], y=[10, 1, 20, 2, NAN, 6], g=list("aaaaaa")))
        plds = self.declared(Line("x", "y"), df)[0].iloc[0]["('x', 'y')_render-line"]
        self.assertLine([1, 2], [3, 15], [np.std([1, 2, 6], ddof=1), np.std([10, 20], ddof=1)], plds)
        plds = self.declared(Line("x", "y", center="median"), df)[0].iloc[0]["('x', 'y')_render-line"]
        self.assertNumbers([2, 15], elements(plds, "LineData")[0].y_values)

    def test_targets(self):
        """One point per target with the rows within the tolerance, also at the limit; rows without finite x and y are
        left out."""
        df = pd.DataFrame(dict(x=[1.0, 1.1, 0.9, 2.0, 2.05, 2.5, 5.0], y=[1.0, 2, 6, 10, INF, 4, 7]))
        plds = self.declared(Line("x", "y", targets=[1, 2, 9], tolerance=0.1), df)[0].iloc[0]["('x', 'y')_render-line"]
        self.assertLine([1, 2], [3, 10], [np.std([1, 2, 6], ddof=1), 0], plds)
        x_bar, = [b for b in elements(plds, "ErrorLines") if not b.vertical]
        self.assertNumbers([np.std([1.0, 1.1, 0.9], ddof=1)], x_bar.err_neg)
        # A tolerance as a percentage of each target, and the median
        plds = self.declared(Line("x", "y", targets=[1, 2], tolerance="30%", center="median"),
                             df)[0].iloc[0]["('x', 'y')_render-line"]
        line = elements(plds, "LineData")[0]
        self.assertNumbers([1, 2.25], line.x_values)
        self.assertNumbers([2, 7], line.y_values)

    def test_spreads(self):
        df = pd.DataFrame(dict(x=[1.0] * 5 + [2.0] * 2, y=[1.0, 2, 3, 4, 10, 5, 7]))
        for spread, quantiles in (("minmax", (0, 1)), ("iqr", (0.25, 0.75)), ((0.1, 0.9), (0.1, 0.9))):
            with self.subTest(spread=spread):
                plds = self.declared(Line("x", "y", targets=[1, 2], tolerance=0.1, y_spread=spread),
                                     df)[0].iloc[0]["('x', 'y')_render-line"]
                line = elements(plds, "LineData")[0]
                self.assertNumbers([4, 6], line.y_values)
                bar, = [b for b in elements(plds, "ErrorLines") if b.vertical]
                low, high = (np.array([np.quantile(v, q) for v in ([1, 2, 3, 4, 10], [5, 7])]) for q in quantiles)
                self.assertNumbers(4 - low[0:1], bar.err_neg[0:1], "below")
                self.assertNumbers(6 - low[1:], bar.err_neg[1:], "below")
                self.assertNumbers(high - [4, 6], bar.err_pos, "above")

    def test_common_axes_hold_all_points(self):
        x, y, g = [1, 2, 100, 200], [5, 6, -50, 70], list("aabb")
        jobs = self.analyze(x, y, "scatter", g=g, group_by="g")[1]
        config = jobs[0].config
        self.assertLessEqual(config.x_min, 1)
        self.assertGreaterEqual(config.x_max, 200)
        self.assertLessEqual(config.y_min, -50)
        self.assertGreaterEqual(config.y_max, 70)

    def test_family_lines(self):
        """One point per task of each family, with the means of its rows."""
        family = enb.experiments.TaskFamily(label="F", task_names=["t2", "t1"])
        df = pd.DataFrame(dict(task_name=["t1", "t1", "t2", "t2"], task_label=["1", "1", "2", "2"],
                               x=[1.0, 3, 5, 9], y=[2.0, 4, 8, 10]))
        row = self.reduce(TwoNumericAnalyzer(), df, [("x", "y")], selected_render_modes=["line"],
                          group_by=[family])[0].iloc[0]
        line = elements(row["('x', 'y')_render-line"], "LineData")[0]
        self.assertNumbers([7, 2], line.x_values)
        self.assertNumbers([9, 3], line.y_values)


if __name__ == "__main__":
    unittest.main()
