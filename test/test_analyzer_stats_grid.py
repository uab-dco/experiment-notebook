#!/usr/bin/env python3
"""Statistics of the analyzers of a numeric column over two others: ScalarNumeric2DAnalyzer (colormap) and
ScalarNumeric3DAnalyzer (surface, contour)."""
__author__ = "Miguel Hernández-Cabronero"

import math
import statistics
import unittest

import numpy as np
import pandas as pd

from analyzer_stats import AnalyzerStatsTest, INF, NAN, elements
import enb
from enb.analysis import ScalarNumeric2DAnalyzer, ScalarNumeric3DAnalyzer


def bins_of(x, y, z, count):
    """The mean of the z of the rows in each of count x count bins of the ranges of x and y (nan without rows)."""
    def index(value, values):
        low, high = min(values), max(values)
        if low == high:
            low, high = low - 0.5, high + 0.5
        return min(count - 1, int((value - low) * count / (high - low)))

    found = [[[] for _ in range(count)] for _ in range(count)]
    for a, b, c in zip(x, y, z):
        found[index(a, x)][index(b, y)].append(c)
    return [[statistics.fmean(cell) if cell else math.nan for cell in row] for row in found]


def point_means(x, y, z):
    """{(x, y): mean z} of the rows with finite values."""
    found = {}
    for a, b, c in zip(x, y, z):
        if all(map(math.isfinite, (a, b, c))):
            found.setdefault((float(a), float(b)), []).append(c)
    return {key: statistics.fmean(values) for key, values in found.items()}


class GridStatsTest(AnalyzerStatsTest):
    def colormap(self, x, y, z, **kwargs):
        analyzer = ScalarNumeric2DAnalyzer()
        analyzer.bin_count = 2
        df = pd.DataFrame(dict(x=x, y=y, z=z, **{k: kwargs.pop(k) for k in list(kwargs) if k == "g"}))
        return self.reduce(analyzer, df, [("x", "y", "z")], **kwargs)

    def surface(self, x, y, z, **kwargs):
        df = pd.DataFrame(dict(x=x, y=y, z=z, **{k: kwargs.pop(k) for k in list(kwargs) if k == "g"}))
        return self.reduce(ScalarNumeric3DAnalyzer(), df, [("x", "y", "z")], **kwargs)

    def assertMatrix(self, expected, row):
        matrix, = elements(row["('x', 'y', 'z')_render-colormap"], "MatrixData")
        self.assertNumbers(np.ravel(expected), np.ravel(matrix.matrix_values), "bins")

    def test_colormap_bins(self):
        data = {
            "int": ([0, 0, 1, 1, 0], [0, 0, 1, 1, 1], [2, 4, 7, 7, 5]),
            "float": ([0.0, 0.2, 0.9, 1.0], [3.0, 3.1, 3.9, 4.0], [1.5, 2.5, -1.0, 3.0]),
            "constant": ([1, 1], [2, 2], [5, 5]),
            "one row": ([1], [2], [3]),
            "two distinct values": ([0, 1], [0, 1], [12, 16]),
        }
        for name, (x, y, z) in data.items():
            with self.subTest(name):
                summary_df, jobs = self.colormap(x, y, z)
                row = summary_df.iloc[0]
                for column_name, values in zip("xyz", (x, y, z)):
                    self.assertStatistics(values, row, column_name, name)
                self.assertMatrix(bins_of(x, y, z, 2), row)
                self.draw(jobs)

    def test_tiny_and_huge_values(self):
        for name, factor in (("tiny", 1e-90), ("huge", 1e90)):
            x = y = [0, 0, 1, 1]
            z = [factor, 3 * factor, 5 * factor, 7 * factor]
            for scale_x in (False, True):
                with self.subTest(name=name, scale_x=scale_x):
                    a, b = ([factor * v for v in x], y) if scale_x else (x, y)
                    row = self.colormap(a, b, z)[0].iloc[0]
                    for column_name, values in zip("xyz", (a, b, z)):
                        self.assertStatistics(values, row, column_name, name)
                    self.assertMatrix([[2 * factor, math.nan], [math.nan, 6 * factor]], row)
            with self.subTest(name=name, analyzer="3D"):
                row = self.surface([0, 1, 0, 1], [0, 0, 1, 1], z)[0].iloc[0]
                self.assertStatistics(z, row, "z", name)
                element, = elements(row["('x', 'y', 'z')_render-surface"], "SurfaceData")
                self.assertNumbers([factor, 7 * factor], [element.vmin, element.vmax])

    def test_columns_mixing_integers_and_floats(self):
        x = pd.Series([0, 1.5, 0, 1.5], dtype=object)
        y = pd.Series([0, 0, 1, 1], dtype=object)
        z = pd.Series([1, 2.5, 3, 4], dtype=object)
        row = self.colormap(x, y, z)[0].iloc[0]
        for column_name, values in zip("xyz", (x, y, z)):
            self.assertStatistics(list(values), row, column_name)
        self.assertMatrix([[1, 3], [2.5, 4]], row)
        row = self.surface(x, y, z)[0].iloc[0]
        element, = elements(row["('x', 'y', 'z')_render-surface"], "SurfaceData")
        self.assertNumbers([1, 3, 2.5, 4], element.averaged_points()[2])

    def test_colormap_leaves_out_nan_values(self):
        x, y = [0, 0, 1, 0, 1, NAN], [0, 0, 1, 1, 0, 1]
        z = [2.0, NAN, 5.0, 3.0, NAN, 100]
        summary_df, jobs = self.colormap(x, y, z)
        row = summary_df.iloc[0]
        self.assertStatistics(z, row, "z")
        # A bin with only NaN values has no data; a row without x is in no bin
        self.assertMatrix([[2, 3], [math.nan, 5]], row)
        self.draw(jobs)

    def test_colormap_groups_and_reference(self):
        x, y, z = [0, 1, 0, 1, 1], [0, 1, 0, 1, 0], [1.0, 3.0, 10.0, 20.0, 30.0]
        g = list("aabbb")
        for reference, shift in ((None, 0), ("a", 2)):
            with self.subTest(reference=reference):
                summary_df = self.colormap(x, y, z, g=g, group_by="g", reference_group=reference)[0]
                shifted = [v - shift for v in z]
                for _, row in summary_df.iterrows():
                    indices = [i for i in range(len(g)) if g[i] == row.group_label]
                    self.assertEqual(len(indices), row.group_size)
                    self.assertStatistics([shifted[i] for i in indices], row, "z", row.group_label)
                    # The bins of all groups are those of the whole ranges of x and y
                    found = {}
                    for i in indices:
                        found.setdefault((x[i], y[i]), []).append(shifted[i])
                    self.assertMatrix([[statistics.fmean(found[a, b]) if (a, b) in found else math.nan
                                        for b in (0, 1)] for a in (0, 1)], row)

    def test_colormap_infinite_value_shows_in_its_bin(self):
        """Infinite values are not part of the statistics, but the mean of their bin is infinite."""
        row = self.colormap([0, 1], [0, 1], [INF, 2.0])[0].iloc[0]
        self.assertStatistics([2], row, "z")
        self.assertMatrix([[INF, math.nan], [math.nan, 2]], row)

    def test_surface_and_contour_points(self):
        data = {
            "int": ([0, 1, 0, 1, 1], [0, 0, 1, 1, 1], [1, 2, 3, 4, 8]),
            "float": ([0.5, 1.5, 0.5, 2.5], [0.0, 0.0, 1.0, 1.0], [1.5, -2.0, 3.25, 4.0]),
            "constant z": ([0, 1, 0], [0, 0, 1], [7, 7, 7]),
            "NaN and infinite": ([0, 1, 0, 1, 1, NAN], [0, 0, 1, 1, 1, 2], [1.0, 2.0, 3.0, NAN, INF, 9]),
        }
        for name, (x, y, z) in data.items():
            with self.subTest(name):
                summary_df, jobs = self.surface(x, y, z)
                row = summary_df.iloc[0]
                for column_name, values in zip("xyz", (x, y, z)):
                    self.assertStatistics(values, row, column_name, name)
                expected = point_means(x, y, z)
                z_range = [v for v in z if math.isfinite(v)]
                for mode, class_name in (("surface", "SurfaceData"), ("contour", "ContourData")):
                    element, = elements(row[f"('x', 'y', 'z')_render-{mode}"], class_name)
                    x_points, y_points, z_points = element.averaged_points()
                    keys = list(zip(x_points.tolist(), y_points.tolist()))
                    self.assertEqual(sorted(expected), keys, mode)
                    self.assertNumbers([expected[k] for k in keys], z_points, f"{name} {mode}")
                    self.assertNumbers([min(z_range), max(z_range)], [element.vmin, element.vmax], "color range")
                self.draw(jobs)

    def test_nothing_drawn_with_too_few_points(self):
        for name, (x, y, z) in {"one row": ([1], [1], [1]), "all NaN": ([1, 2, 3], [1, 2, 3], [NAN] * 3)}.items():
            with self.subTest(name), self.assertRaises(ValueError):
                self.surface(x, y, z)

    def test_refused_types(self):
        for name, z in {"text": ["a", "b", "c", "d"], "true and false": [True, False, True, False]}.items():
            for analysis in (self.colormap, self.surface):
                with self.subTest(name=name, analysis=analysis.__name__), \
                        self.assertRaises((enb.tables.ColumnFailedError, TypeError, ValueError)):
                    analysis([0, 1, 0, 1], [0, 0, 1, 1], z)

    def test_reference_group_with_infinite_values(self):
        """The baseline is the mean of the finite values of the reference group."""
        x, y, z = [0, 1, 0, 1, 1], [0, 1, 0, 1, 1], [1.0, 3.0, INF, 10.0, 20.0]
        summary_df = self.colormap(x, y, z, g=list("aaabb"), group_by="g", reference_group="a")[0]
        for _, row in summary_df.iterrows():
            self.assertStatistics({"a": [-1, 1], "b": [8, 18]}[row.group_label], row, "z", row.group_label)

    def test_surface_reference_group(self):
        """The heights and the color range are those of the differences."""
        x, y, g = [0, 1, 0] * 2, [0, 0, 1] * 2, list("aaabbb")
        z = [10.0, 11.0, 12.0, 30.0, 35.0, 40.0]
        summary_df = self.surface(x, y, z, g=g, group_by="g", reference_group="a")[0]
        differences = [v - 11 for v in z]
        for _, row in summary_df.iterrows():
            start = 0 if row.group_label == "a" else 3
            self.assertStatistics(differences[start:start + 3], row, "z", row.group_label)
            element, = elements(row["('x', 'y', 'z')_render-surface"], "SurfaceData")
            points = point_means(x[:3], y[:3], differences[start:start + 3])
            self.assertNumbers([points[k] for k in sorted(points)], element.averaged_points()[2])
            self.assertNumbers([min(differences), max(differences)], [element.vmin, element.vmax], "color range")

    def test_reference_group_errors(self):
        with self.assertRaises(ValueError):
            self.colormap([0, 1], [0, 1], [1, 2], g=["a", "b"], reference_group="a")
        for analysis in (self.colormap, self.surface):
            with self.subTest(analysis.__name__), self.assertRaisesRegex(ValueError, "Cannot find z"):
                analysis([0, 1], [0, 1], [1, 2], g=["a", "b"], group_by="g", reference_group="z")


if __name__ == "__main__":
    unittest.main()
