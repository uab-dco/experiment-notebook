#!/usr/bin/env python3
"""Histograms with 0 at the middle of a bin (symmetric=True)."""
__author__ = "Miguel Hernández-Cabronero"

import unittest

import numpy as np
import pandas as pd

import test_all  # noqa: F401
import enb
from enb.analysis.analyzers.values import symmetric_counts, symmetric_edges
from analyzer_stats import AnalyzerStatsTest, elements


class SymmetricEdgesTest(unittest.TestCase):
    def assertEdges(self, expected, found):
        np.testing.assert_allclose(expected, found)

    def test_width(self):
        self.assertEdges([-1, 1, 3, 5], symmetric_edges(0, 4, None, 2))
        self.assertEdges([-3, -1, 1, 3], symmetric_edges(-2.5, 1.5, None, 2))
        # Values on an edge go towards 0
        self.assertEdges([-1, 1, 3], symmetric_edges(-1, 3, None, 2))
        # All values far from 0: the same grid
        self.assertEdges([9, 11, 13], symmetric_edges(10, 12, None, 2))

    def test_bin_count(self):
        for low, high in ((-3, 3), (0, 1), (-0.3, 7.7), (10, 20), (-5, -4.9), (-1e-9, 1e9)):
            for bins in (1, 2, 3, 4, 7, 50):
                with self.subTest(low=low, high=high, bins=bins):
                    edges = symmetric_edges(low, high, bins, None)
                    self.assertLessEqual(len(edges) - 1, bins)
                    width = edges[1] - edges[0]
                    np.testing.assert_allclose(edges / width - np.floor(edges / width), 0.5, atol=1e-6)
                    self.assertEqual(2, symmetric_counts([low, high], edges).sum())

    def test_constant_values(self):
        for value in (0, 5, -2.5):
            with self.subTest(value):
                self.assertEqual(3, symmetric_counts([value] * 3, symmetric_edges(value, value, 10, None)).sum())

    def test_symmetric_values_give_symmetric_counts(self):
        values = [-3, -2, -1, -1, 0, 1, 1, 2, 3]
        for width in (0.5, 1, 2, 3, 6):
            with self.subTest(width):
                counts = symmetric_counts(values, symmetric_edges(-3, 3, None, width))
                self.assertEqual(list(counts), list(counts)[::-1])
                self.assertEqual(len(values), counts.sum())
                self.assertEqual(1, len(counts) % 2)

    def test_bad_options(self):
        for bins, width in ((0, None), (2.5, None), (None, 0), (None, -1), (None, 1e-9)):
            with self.subTest(bins=bins, width=width), self.assertRaises(ValueError):
                symmetric_edges(0, 1000, bins, width)


class SymmetricHistogramTest(AnalyzerStatsTest):
    def bars(self, spec, values):
        _, jobs = self.declared(spec, pd.DataFrame(dict(v=values)), draw_figures=True)
        bar, = elements(next(iter(jobs[0].pds_by_group_name.values())), "BarData")
        return jobs[0], bar

    def test_numbers(self):
        values = [-3, -1, -1, 0, 0, 0, 1, 1, 3]
        job, bar = self.bars(enb.analysis.Histogram("v", bin_width=2, symmetric=True, show="sum"), values)
        np.testing.assert_allclose([-2, 0, 2], bar.x_values)
        np.testing.assert_allclose([1, 7, 1], bar.y_values)
        self.assertLessEqual(job.render_kwargs()["x_min"], -3)
        self.assertGreaterEqual(job.render_kwargs()["x_max"], 3)

    def test_lists(self):
        _, bar = self.bars(enb.analysis.Histogram("v", bin_width=2, symmetric=True, show="sum"),
                           [[-3, -1], [0, 1, 3]])
        np.testing.assert_allclose([-2, 0, 2], bar.x_values)
        np.testing.assert_allclose([1, 3, 1], bar.y_values)

    def test_text_is_refused(self):
        with self.assertRaises(ValueError):
            self.bars(enb.analysis.Histogram("v", symmetric=True), ["a", "b"])


if __name__ == "__main__":
    unittest.main()
