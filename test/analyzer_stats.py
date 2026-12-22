#!/usr/bin/env python3
"""Common code of the tests of the statistics of the analyzers (test_analyzer_stats_*.py): the statistics computed with
the standard library, to compare with, and the reduction of an analysis without drawing its figures.
"""
__author__ = "Miguel Hernández-Cabronero"

import math
import statistics
import tempfile
import unittest

import matplotlib.legend
import numpy as np
import pandas as pd

import test_all  # noqa: F401
import enb

STATISTICS = ("min", "max", "avg", "std", "median", "count")
NAN, INF = float("nan"), float("inf")


def expected_statistics(values):
    """The statistics of the finite values: sample standard deviation (0 for one value), and all 0 without values."""
    finite = [float(v) for v in values if v is not None and math.isfinite(v)]
    if not finite:
        return dict.fromkeys(STATISTICS, 0)
    return dict(min=min(finite), max=max(finite), avg=math.fsum(finite) / len(finite),
                std=statistics.stdev(finite) if len(finite) > 1 else 0, median=statistics.median(finite),
                count=len(finite))


def column(values):
    """A column whose cells are the given values, also if they are lists or dictionaries."""
    series = np.empty(len(values), dtype=object)
    for i, value in enumerate(values):
        series[i] = value
    return pd.Series(series)


def elements(row_value, class_name):
    """The elements of one class among those of a plot."""
    return [element for element in row_value if type(element).__name__ == class_name]


class AnalyzerStatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = enb.config.options.plot_dir, enb.config.options.analysis_dir
        enb.config.options.plot_dir = f"{self.tmp.name}/plots"
        enb.config.options.analysis_dir = ""

    def tearDown(self):
        enb.config.options.plot_dir, enb.config.options.analysis_dir = self.previous
        self.tmp.cleanup()

    def reduce(self, analyzer, df, target_columns, draw_figures=False, **kwargs):
        """The summary dataframe and the figures (not drawn, unless draw_figures) of an analysis."""
        # pylint: disable=protected-access
        request = analyzer.plan(df, target_columns, **kwargs)
        analyzer._queue.remove(request)
        analyzer._normalize_request(request)
        summary_df, jobs = analyzer._reduce_request(request)
        if draw_figures:
            self.draw(jobs)
        return summary_df, jobs

    def declared(self, spec, df, draw_figures=False):
        """Like reduce, for a plot of enb.Analysis (of one selection of columns)."""
        # pylint: disable=protected-access
        analysis = enb.analysis.Analysis(df=df)
        analysis.plot(spec)
        analyzer, request = analysis._plan(spec, spec.target_columns[0], "plot", analysis._selected(spec, analysis.df),
                                           None)
        analyzer._queue.remove(request)
        analyzer._normalize_request(request)
        summary_df, jobs = analyzer._reduce_request(request)
        if draw_figures:
            self.draw(jobs)
        return summary_df, jobs

    def draw(self, jobs):
        for job in jobs:
            result = job.render()
            self.assertTrue(result.ok, result.error)

    def drawn_axes(self, jobs):
        """Draw the figures and return their axes."""
        axes = []
        for job in jobs:
            job.config.modify_axes = axes.append
        self.draw(jobs)
        return axes

    def legend_texts(self, jobs):
        """Draw the figures and return the texts of each of their legends."""
        axes = self.drawn_axes(jobs)
        legends = []
        for one in axes:
            for legend in [*one.figure.legends, *one.findobj(matplotlib.legend.Legend)]:
                if legend not in legends:
                    legends.append(legend)
        return [[text.get_text() for text in legend.get_texts()] for legend in legends]

    def assertNumber(self, expected, found, message=""):
        if math.isnan(expected):
            self.assertTrue(math.isnan(found), f"{message}: {found!r} instead of nan")
        elif math.isinf(expected):
            self.assertEqual(expected, found, message)
        else:
            self.assertTrue(math.isclose(expected, found, rel_tol=1e-9, abs_tol=1e-12 if expected == 0 else 0),
                            f"{message}: {found!r} instead of {expected!r}")

    def assertNumbers(self, expected, found, message=""):
        expected, found = list(expected), list(found)
        self.assertEqual(len(expected), len(found), f"{message}: {found} instead of {expected}")
        for i, (one, other) in enumerate(zip(expected, found)):
            self.assertNumber(one, other, f"{message}[{i}]")

    def assertStatistics(self, values, row, column_name, message=""):
        """The columns of statistics of a column in one row of a summary dataframe are those of the values."""
        for name, expected in expected_statistics(values).items():
            self.assertNumber(expected, row[f"{column_name}_{name}"], f"{message} {column_name}_{name}")
