#!/usr/bin/env python3
"""Every analyzer and summary table with 0, 1, 2 and a few rows, and with NaN and infinite values: the numbers of the
tables and of the plot elements, computed here without enb. See also test_analyzer_stats_corners.py (empty strings and
missing labels, and the cases that were bugs).
"""
__author__ = "Miguel Hernández-Cabronero"

import glob
import itertools
import math
import statistics
import unittest

import pandas as pd

import test_analyzer_stats_grid as grid_stats
import test_analyzer_stats_scalar as scalar_stats
import test_analyzer_stats_two as two_stats
from analyzer_stats import INF, NAN, AnalyzerStatsTest, column, elements, expected_statistics
import enb
from enb.analysis import (CDF, Boxplot, Colormap, DictNumericAnalyzer, Histogram, InputTypeError, LatexColumn, Line,
                          MeanBars, ScalarNumeric2DAnalyzer, ScalarNumeric3DAnalyzer, ScalarNumericAnalyzer,
                          ScalarNumericJointAnalyzer, Scatter, TwoNumericAnalyzer, write_latex_table)

#: name -> the values of a column
CASES = {
    "no rows": [],
    "one row": [3.0],
    "two rows": [1.0, 5.0],
    "two equal rows": [2.0, 2.0],
    "a few rows": [2.0, 7.0, 1.0, 10.0, 4.0],
    "all NaN": [NAN, NAN, NAN],
    "partly NaN": [NAN, 2.0, NAN, 6.0],
    "with +inf": [1.0, INF, 5.0],
    "with -inf": [-INF, 1.0, 5.0],
    "only infinite": [INF, -INF, INF],
}

#: Positions (x, y) of the rows of the analyzers of three columns: the first three are not on a line
POSITIONS = [(0, 0), (1, 0), (0, 1), (1, 1), (0, 0)]


def finite(values):
    return [float(v) for v in values if math.isfinite(v)]


def numbers(values):
    return pd.Series(values, dtype=float)


def texts(values):
    return pd.Series(values, dtype=str)


class ScalarSizesTest(AnalyzerStatsTest):
    def analyzer(self):
        analyzer = ScalarNumericAnalyzer()
        analyzer.histogram_bin_count = 4
        return analyzer

    def test_statistics_and_elements(self):
        for name, values in CASES.items():
            with self.subTest(name):
                enb.config.options.analysis_dir = f"{self.tmp.name}/{name}"
                summary_df, jobs = self.reduce(self.analyzer(), pd.DataFrame(dict(v=numbers(values))), ["v"],
                                               selected_render_modes=scalar_stats.MODES)
                row, = [row for _, row in summary_df.iterrows()]
                self.assertEqual(len(values), row["group_size"])
                self.assertStatistics(finite(values), row, "v", name)
                if finite(values):
                    scalar_stats.ScalarStatsTest.assertElements(self, finite(values), row, name)
                else:
                    for mode in scalar_stats.MODES:
                        self.assertEqual([], row[f"v_render-{mode}"], mode)
                self.draw(jobs)
                path, = glob.glob(f"{self.tmp.name}/{name}/**/*.csv", recursive=True)
                stored = pd.read_csv(path).iloc[0]
                expected = expected_statistics(finite(values))
                self.assertNumber(expected["avg"], stored["V"], "stored average")
                for statistic in ("min", "max", "std", "median", "count"):
                    self.assertNumber(expected[statistic], stored[f"v_{statistic}"], f"stored {statistic}")

    def test_beside_another_group(self):
        other = [3.0, 9.0]
        for name, values in CASES.items():
            with self.subTest(name):
                df = pd.DataFrame(dict(g=texts(["c"] * len(values) + ["n"] * 2), v=numbers(values + other)))
                expected = dict(n=other, All=values + other, **({"c": values} if values else {}))
                summary_df, jobs = self.reduce(self.analyzer(), df, ["v"], group_by="g", show_global=True,
                                               selected_render_modes=scalar_stats.MODES)
                self.assertEqual(sorted(expected), sorted(summary_df.group_label))
                for _, row in summary_df.iterrows():
                    self.assertEqual(len(expected[row.group_label]), row.group_size)
                    self.assertStatistics(finite(expected[row.group_label]), row, "v", row.group_label)
                    if not finite(expected[row.group_label]):
                        self.assertEqual([], row["v_render-hbar"])
                self.draw(jobs)


class TwoSizesTest(AnalyzerStatsTest):
    def assertCorrelations(self, x, y, row):
        """Of the rows with finite x and y; inf marks the ones that cannot be computed."""
        pairs = [(a, b) for a, b in zip(x, y) if math.isfinite(a) and math.isfinite(b)]
        x, y = [a for a, _ in pairs], [b for _, b in pairs]
        if len(set(x)) < 2 or len(set(y)) < 2:
            expected = dict.fromkeys(two_stats.CORRELATIONS, INF)
        else:
            slope, intercept = two_stats.slope_and_intercept(x, y)
            expected = dict(pearson_correlation=two_stats.pearson(x, y),
                            spearman_correlation=two_stats.pearson(two_stats.ranks(x), two_stats.ranks(y)),
                            linear_lse_slope=slope, linear_lse_intercept=intercept)
        for name, value in expected.items():
            self.assertAlmostEqual(value, row[f"x_y_{name}"], places=9, msg=name)

    def test_statistics_points_and_lines(self):
        for (name, values), case_column in itertools.product(CASES.items(), ("x", "y")):
            with self.subTest(name=name, case_column=case_column):
                position = [float(i) for i in range(len(values))]
                x, y = (values, position) if case_column == "x" else (position, values)
                summary_df, jobs = self.reduce(TwoNumericAnalyzer(), pd.DataFrame(dict(x=numbers(x), y=numbers(y))),
                                               [("x", "y")], selected_render_modes=["scatter", "line"])
                row, = [row for _, row in summary_df.iterrows()]
                self.assertEqual(len(values), row["group_size"])
                self.assertStatistics(finite(x), row, "x", name)
                self.assertStatistics(finite(y), row, "y", name)
                self.assertCorrelations(x, y, row)

                scatter = elements(row["('x', 'y')_render-scatter"], "ScatterData")
                samples = scatter[-1]
                self.assertNumbers(x, samples.x_values, "samples x")
                self.assertNumbers(y, samples.y_values, "samples y")
                if finite(x) and finite(y):
                    point, = scatter[:-1]
                    self.assertNumbers([statistics.fmean(finite(x))], point.x_values, "average x")
                    self.assertNumbers([statistics.fmean(finite(y))], point.y_values, "average y")
                else:
                    self.assertEqual(1, len(scatter))

                line, = elements(row["('x', 'y')_render-line"], "LineData")
                points = sorted(((a, b) for a, b in zip(x, y) if not math.isnan(a)), key=lambda p: p[0])
                self.assertNumbers([a for a, _ in points], line.x_values, "line x")
                self.assertNumbers([b for _, b in points], line.y_values, "line y")
                self.draw(jobs)


def range_of(values):
    """The range of the bins of a colormap: that of the finite values, 1 wide around a single one, or [0, 1]."""
    found = finite(values)
    if not found:
        return 0.0, 1.0
    low, high = min(found), max(found)
    return (low - 0.5, high + 0.5) if low == high else (low, high)


def binned_means(x, y, z, count=2):
    """The mean of z in each of count x count bins (nan without values). Rows without x, y or z are in no bin."""
    ranges = range_of(x), range_of(y)
    cells = [[[] for _ in range(count)] for _ in range(count)]
    for a, b, c in zip(x, y, z):
        if not (math.isfinite(a) and math.isfinite(b)) or math.isnan(c):
            continue
        i, j = (min(count - 1, int((v - low) * count / (high - low))) for v, (low, high) in zip((a, b), ranges))
        cells[i][j].append(c)
    return [[sum(cell) / len(cell) if cell else NAN for cell in row] for row in cells]


def is_drawable(points):
    """Surfaces and contours need three points that are not on a line."""
    return any((b[0] - a[0]) * (c[1] - a[1]) != (c[0] - a[0]) * (b[1] - a[1])
               for a, b, c in itertools.combinations(points, 3))


class ThreeColumnSizesTest(AnalyzerStatsTest):
    def frames(self, values):
        """The case as the data column, and as the x column."""
        x, y = ([float(POSITIONS[i % len(POSITIONS)][axis]) for i in range(len(values))] for axis in (0, 1))
        yield "data", (x, y, values)
        yield "x", (values, x, [float(i + 1) for i in range(len(values))])

    def test_colormap(self):
        for name, values in CASES.items():
            for case_column, (x, y, z) in self.frames(values):
                with self.subTest(name=name, case_column=case_column):
                    analyzer = ScalarNumeric2DAnalyzer()
                    analyzer.bin_count = 2
                    summary_df, jobs = self.reduce(analyzer, pd.DataFrame(dict(x=numbers(x), y=numbers(y),
                                                                               z=numbers(z))), [("x", "y", "z")])
                    row, = [row for _, row in summary_df.iterrows()]
                    for column_name, column_values in zip("xyz", (x, y, z)):
                        self.assertStatistics(finite(column_values), row, column_name, name)
                    matrix, = elements(row["('x', 'y', 'z')_render-colormap"], "MatrixData")
                    for i, (expected, found) in enumerate(zip(binned_means(x, y, z), matrix.matrix_values)):
                        self.assertNumbers(expected, found, f"bins {i}")
                    self.draw(jobs)

    def test_surface_and_contour(self):
        for name, values in CASES.items():
            for case_column, (x, y, z) in self.frames(values):
                with self.subTest(name=name, case_column=case_column):
                    df = pd.DataFrame(dict(x=numbers(x), y=numbers(y), z=numbers(z)))
                    expected = grid_stats.point_means(x, y, z)
                    if not is_drawable(list(expected)):
                        with self.assertRaisesRegex(ValueError, "nothing to draw"):
                            self.reduce(ScalarNumeric3DAnalyzer(), df, [("x", "y", "z")])
                        continue
                    summary_df, jobs = self.reduce(ScalarNumeric3DAnalyzer(), df, [("x", "y", "z")])
                    row = summary_df.iloc[0]
                    for column_name, column_values in zip("xyz", (x, y, z)):
                        self.assertStatistics(finite(column_values), row, column_name, name)
                    for mode, class_name in (("surface", "SurfaceData"), ("contour", "ContourData")):
                        element, = elements(row[f"('x', 'y', 'z')_render-{mode}"], class_name)
                        x_points, y_points, z_points = element.averaged_points()
                        keys = list(zip(x_points.tolist(), y_points.tolist()))
                        self.assertEqual(sorted(expected), keys, mode)
                        self.assertNumbers([expected[k] for k in keys], z_points, mode)
                    self.draw(jobs)


class JointSizesTest(AnalyzerStatsTest):
    def test_cells_and_global_row_and_column(self):
        for name, values in CASES.items():
            with self.subTest(name):
                rows = [("p" if i % 2 == 0 else "q", "r" if i % 4 < 2 else "s", v) for i, v in enumerate(values)]
                df = pd.DataFrame(dict(c=texts([c for c, _, _ in rows]), r=texts([r for _, r, _ in rows]),
                                       v=numbers(values)))
                analyzer = ScalarNumericJointAnalyzer()
                analyzer.show_global_row = analyzer.show_global_column = True
                if not values:
                    with self.assertRaisesRegex(ValueError, "no category to tabulate"):
                        self.reduce(analyzer, df, [("c", "r", "v")])
                    continue
                summary_df, jobs = self.reduce(analyzer, df, [("c", "r", "v")])
                row = summary_df.iloc[0]

                expected = {}
                for c, r, v in rows:
                    if math.isfinite(v):
                        for key in ((c, r), (c, None), (None, r), (None, None)):
                            expected.setdefault(key, []).append(v)
                for statistic in ("min", "max", "avg", "std", "median", "count"):
                    found = row[f"c_r_v_{statistic}"]
                    self.assertEqual(set(expected), set(found), statistic)
                    for key, cell in expected.items():
                        self.assertNumber(expected_statistics(cell)[statistic], found[key], f"{statistic} {key}")

                # The text of the figure: a row and a column "All" if there are several
                xs, ys = sorted({c for c, _, _ in rows}), sorted({r for _, r, _ in rows})
                x_keys = xs + [None] if len(xs) > 1 else xs
                y_keys = ys + [None] if len(ys) > 1 else ys
                table, = elements(jobs[0].pds_by_group_name["All"], "TableData")
                self.assertEqual([[f"{statistics.fmean(expected[x, y]):.3f}" if (x, y) in expected else ""
                                   for x in x_keys] for y in y_keys], table.cell_text)
                self.draw(jobs)


class DictionarySizesTest(AnalyzerStatsTest):
    def test_one_value_per_key(self):
        for (name, values), key in itertools.product(CASES.items(), ("a", "")):
            with self.subTest(name=name, key=key):
                df = pd.DataFrame(dict(d=column([{key: v} for v in values])))
                if not values:
                    with self.assertRaises(IndexError):
                        self.reduce(DictNumericAnalyzer(), df, ["d"])
                    continue
                summary_df, jobs = self.reduce(DictNumericAnalyzer(), df, ["d"])
                row = summary_df.iloc[0]
                self.assertEqual(len(values), row["group_size"])
                expected = expected_statistics(finite(values))
                for statistic in ("min", "max", "avg", "std", "median"):
                    found = row[f"d_{statistic}"]
                    self.assertEqual({key} if finite(values) else set(), set(found), statistic)
                    if finite(values):
                        self.assertNumber(expected[statistic], found[key], statistic)
                points = elements(row["d_render-line"], "ScatterData")
                self.assertEqual(1 if finite(values) else 0, len(points))
                if finite(values):
                    self.assertNumbers([expected["avg"]], points[0].y_values, "point")
                self.draw(jobs)


class CellValueSizesTest(AnalyzerStatsTest):
    """Plots of enb.Analysis of lists (each row has a list of one value) and of dictionaries."""

    def rows(self, spec, cells):
        summary_df, jobs = self.declared(spec, pd.DataFrame(dict(v=column(cells))))
        self.draw(jobs)
        return [(str(row.key), None if pd.isna(row.series) else row.series, row.value)
                for row in summary_df.itertuples()]

    def assertRows(self, expected, found, message):
        self.assertEqual([row[:2] for row in expected], [row[:2] for row in found], message)
        self.assertNumbers([row[2] for row in expected], [row[2] for row in found], message)

    def cases(self):
        """The cases that have rows (a column without rows has no type: see the test of it)."""
        for name, values in CASES.items():
            if values:
                yield name, values, finite(values), [v for v in values if not math.isnan(v)]

    def test_mean_bars_and_boxplot(self):
        for name, values, found, present in self.cases():
            with self.subTest(name):
                cells = [[v] for v in values]
                if not present:
                    for spec in (MeanBars("v"), Boxplot("v")):
                        with self.assertRaisesRegex(ValueError, "no value to plot"):
                            self.rows(spec, cells)
                    continue
                self.assertRows([("0", None, statistics.fmean(found))] if found else [],
                                self.rows(MeanBars("v"), cells), "mean bars")
                expected = []
                if found:
                    q1, median, q3 = scalar_stats.quartiles(found)
                    expected = [("0", statistic, value) for statistic, value in (
                        ("min", min(found)), ("q1", q1), ("median", median), ("mean", statistics.fmean(found)),
                        ("q3", q3), ("max", max(found)))]
                self.assertRows(expected, self.rows(Boxplot("v"), cells), "boxplot")

    def test_histogram_and_cdf(self):
        for name, values, found, _ in self.cases():
            with self.subTest(name):
                cells = [[v] for v in values]
                if found:
                    self.assertRows([(f"{v:g}", None, found.count(v) / len(found)) for v in sorted(set(found))],
                                    self.rows(Histogram("v"), cells), "histogram")
                else:
                    with self.assertRaisesRegex(ValueError, "no finite value"):
                        self.rows(Histogram("v"), cells)
                self.assertRows([(str(v), None, sum(w <= v for w in found) / len(found)) for v in sorted(set(found))],
                                self.rows(CDF("v"), cells), "cdf")

    def test_scatter_and_line_of_positions(self):
        for name, values, found, present in self.cases():
            with self.subTest(name):
                cells = [[v] for v in values]
                # Scatter shows every value, also the infinite ones; Line shows the average of the finite ones
                self.assertRows([("0", None, v) for v in present], self.rows(Scatter("v"), cells), "scatter")
                if not present:
                    with self.assertRaisesRegex(InputTypeError, "no value to plot"):
                        self.declared(Line("v"), pd.DataFrame(dict(v=column(cells))))
                    continue
                summary_df, jobs = self.declared(Line("v"), pd.DataFrame(dict(v=column(cells))))
                averages = summary_df.iloc[0]["v_avg"]
                self.assertEqual([0] if found else [], list(averages))
                if found:
                    self.assertNumber(statistics.fmean(found), averages[0])
                self.draw(jobs)

    def test_colormap(self):
        for name, values, found, _ in self.cases():
            with self.subTest(name):
                self.assertRows([("k", "m", statistics.fmean(found))] if found else [],
                                self.rows(Colormap("v"), [{("k", "m"): v} for v in values]), "colormap")

    def test_column_without_rows(self):
        """It is taken as a column of numbers: those plots are empty, and the others refuse it."""
        df = pd.DataFrame(dict(v=pd.Series([], dtype=object)))
        for spec in (MeanBars("v"), Boxplot("v"), Histogram("v"), CDF("v")):
            summary_df, jobs = self.declared(spec, df)
            row = summary_df.iloc[0]
            self.assertEqual(0, row["group_size"], repr(spec))
            self.assertStatistics([], row, "v", repr(spec))
            self.draw(jobs)
        for spec in (Scatter("v"), Line("v"), Colormap("v")):
            with self.assertRaises(InputTypeError, msg=repr(spec)):
                self.declared(spec, df)


class SummaryTableSizesTest(AnalyzerStatsTest):
    class Totals(enb.tables.SummaryTable):
        def column_rows(self, label, row):
            return len(self.label_to_df[label])

        def column_total(self, label, row):
            return math.fsum(finite(self.label_to_df[label]["v"]))

    def assertGroups(self, expected, result):
        self.assertEqual({label: (len(values), len(values), math.fsum(finite(values)))
                          for label, values in expected.items()},
                         {r.group_label: (r.group_size, r.rows, r.total) for r in result.itertuples()})

    def test_one_group_of_all_rows(self):
        for name, values in CASES.items():
            with self.subTest(name):
                self.assertGroups(dict(All=values), self.Totals(pd.DataFrame(dict(v=numbers(values)))).get_df())

    def test_groups(self):
        other = [3.0, 9.0]
        for name, values in CASES.items():
            with self.subTest(name):
                df = pd.DataFrame(dict(g=texts(["c"] * len(values) + ["n"] * 2), v=numbers(values + other)))
                expected = dict(n=other, All=values + other, **({"c": values} if values else {}))
                self.assertGroups(expected, self.Totals(df, group_by="g", include_all_group=True).get_df())

    def test_groups_of_a_table_without_rows(self):
        df = pd.DataFrame(dict(g=texts([]), v=numbers([])))
        with self.assertRaisesRegex(ValueError, "No target indices"):
            self.Totals(df, group_by="g").get_df()


class LatexSizesTest(AnalyzerStatsTest):
    """write_latex_table: the statistics of pandas (NaN values are left out, infinite ones are not)."""

    STATISTICS = ("mean", "median", "min", "max", "sum", "std", "range")

    def expected(self, values):
        present = [v for v in values if not math.isnan(v)]
        total = sum(present, 0.0)
        found = dict(mean=total / len(present) if present else NAN,
                     median=statistics.median(present) if present else NAN, min=min(present, default=NAN),
                     max=max(present, default=NAN), sum=total,
                     std=statistics.stdev(present) if len(present) > 1 and present == finite(present) else NAN)
        found = {name: f"{value:.4f}" for name, value in found.items()}
        found["range"] = found["min"] if found["min"] == found["max"] else f"{found['min']}--{found['max']}"
        return [found[name] for name in self.STATISTICS]

    def test_each_case(self):
        path = f"{self.tmp.name}/table.tex"
        for name, values in CASES.items():
            with self.subTest(name):
                df = pd.DataFrame(dict(g=texts(["a"] * len(values)), v=numbers(values)))
                write_latex_table(df, "g", [LatexColumn("v", s, ".4f") for s in self.STATISTICS], path)
                with open(path) as handle:
                    rows = [line.rstrip(" \\\n").split(" & ") for line in handle if "&" in line][1:]
                self.assertEqual([["a", *self.expected(values)]] if values else [], rows)


if __name__ == "__main__":
    unittest.main()
