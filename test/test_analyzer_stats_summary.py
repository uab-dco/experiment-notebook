#!/usr/bin/env python3
"""Statistics of summary tables: those stored by the analyzers, enb.tables.SummaryTable and
enb.analysis.write_latex_table, and the order of the groups by their average."""
__author__ = "Miguel Hernández-Cabronero"

import glob
import math
import os
import re
import statistics
import unittest

import numpy as np
import pandas as pd

from analyzer_stats import AnalyzerStatsTest, INF, NAN, expected_statistics
import enb
from enb.analysis import LatexColumn, ScalarNumericAnalyzer, write_latex_table

LATEX_STATISTICS = ("mean", "median", "min", "max", "sum", "std", "range")


class SummaryStatsTest(AnalyzerStatsTest):
    def test_stored_analysis_table(self):
        enb.config.options.analysis_dir = os.path.join(self.tmp.name, "analysis")
        df = pd.DataFrame(dict(g=list("abbab"), v=[12.0, 1, 2, 16, NAN]))
        ScalarNumericAnalyzer().get_df(df, ["v"], group_by="g", selected_render_modes=[])
        path, = glob.glob(os.path.join(enb.config.options.analysis_dir, "**", "*.csv"), recursive=True)
        stored = pd.read_csv(path)
        self.assertEqual(["a", "b"], list(stored.Group))
        for row, values, size in zip(stored.itertuples(), ([12, 16], [1, 2]), (2, 3)):
            self.assertEqual(size, row.group_size)
            expected = expected_statistics(values)
            # The average column has the label of the data column
            self.assertNumber(expected["avg"], row.V)
            for name in ("min", "max", "std", "median", "count"):
                self.assertNumber(expected[name], getattr(row, f"v_{name}"), name)

    def test_summary_table(self):
        class MeanTable(enb.tables.SummaryTable):
            def column_mean(self, label, row):
                return self.label_to_df[label]["v"].mean()

        df = pd.DataFrame(dict(v=[1.0, 2, 4, 8, 16], g=list("abbab")))
        result = MeanTable(df, group_by="g", include_all_group=True).get_df()
        self.assertEqual({"a": (2, 4.5), "b": (3, 22 / 3), "All": (5, 6.2)},
                         {r.group_label: (r.group_size, r.mean) for r in result.itertuples()})

    def latex(self, df):
        """{group: {statistic: text}} of a LaTeX table with all the statistics of column v."""
        path = os.path.join(self.tmp.name, "table.tex")
        write_latex_table(df, "g", [LatexColumn("v", s, ".4f") for s in LATEX_STATISTICS], path)
        with open(path) as latex_file:
            lines = [line.rstrip("\\ \n") for line in latex_file if "&" in line]
        return {name: dict(zip(LATEX_STATISTICS, texts))
                for name, *texts in (re.split(r"\s*&\s*", line) for line in lines[1:])}

    def test_latex_table(self):
        data = {
            "int": [1, 2, 4],
            "float": [1.5, -2.25, 8.0, 8.0],
            "two distinct values": [12, 16, 12],
            "constant": [7, 7],
            "true and false": [True, False, True],
            "int and float with empty cells": pd.Series([1, 2.5, None], dtype=object),
        }
        for name, values in data.items():
            with self.subTest(name):
                numbers = [float(v) for v in values if v is not None]
                found = self.latex(pd.DataFrame(dict(v=values, g="a")))["a"]
                low, high = min(numbers), max(numbers)
                expected = dict(mean=statistics.fmean(numbers), median=statistics.median(numbers), min=low, max=high,
                                sum=math.fsum(numbers), std=statistics.stdev(numbers))
                for statistic, value in expected.items():
                    self.assertEqual(f"{value:.4f}", found[statistic], statistic)
                self.assertEqual(f"{low:.4f}" if low == high else f"{low:.4f}--{high:.4f}", found["range"])

    def test_latex_table_of_groups_of_different_sizes(self):
        found = self.latex(pd.DataFrame(dict(v=[10.0, 1, 2, 30, 4], g=list("abbab"))))
        self.assertEqual(["a", "b"], list(found))
        self.assertEqual("20.0000", found["a"]["mean"])
        self.assertEqual("2.0000", found["b"]["median"])
        self.assertEqual("7.0000", found["b"]["sum"])

    def test_latex_table_without_finite_values_or_with_one(self):
        """Unlike the analyzers, the deviation of one row is nan and infinite values are not left out."""
        with np.errstate(all="raise"):  # as enb sets it
            found = self.latex(pd.DataFrame(dict(v=[4.0, NAN, NAN, INF, 1.0], g=list("abbcc"))))
        self.assertEqual(("4.0000", "nan", "4.0000"), (found["a"]["mean"], found["a"]["std"], found["a"]["range"]))
        self.assertEqual(("nan", "0.0000", "nan"), (found["b"]["mean"], found["b"]["sum"], found["b"]["range"]))
        self.assertEqual(("inf", "1.0000", "inf"), (found["c"]["mean"], found["c"]["min"], found["c"]["max"]))

    def test_latex_table_refuses_text(self):
        with self.assertRaises(TypeError):
            self.latex(pd.DataFrame(dict(v=["a", "b"], g="a")))

    def sorted_job(self, groups, values, mode):
        """The figure of a plot of groups sorted by their average."""
        analyzer = ScalarNumericAnalyzer()
        analyzer.sort_by_average = True
        df = pd.DataFrame(dict(g=groups, v=values))
        job, = self.reduce(analyzer, df, ["v"], group_by="g", selected_render_modes=[mode])[1]
        return job

    def test_groups_sorted_by_average(self):
        values = [30.0, 31, 1, 2, 10, 11]
        for groups, order in ((list("ccaabb"), ["a", "b", "c"]), ([3, 3, 1, 1, 2, 2], ["1", "2", "3"]),
                              (list("331122"), ["1", "2", "3"])):
            for mode in ("histogram", "cdf"):
                with self.subTest(mode=mode, groups=groups):
                    self.assertEqual(order, list(self.sorted_job(groups, values, mode).group_name_order))
            for mode in ("hbar", "boxplot"):
                # The first group (lowest average) is the top row, which is the last position
                with self.subTest(mode=mode, groups=groups):
                    job = self.sorted_job(groups, values, mode)
                    self.assertEqual(order[::-1], list(job.pds_by_group_name))
                    self.draw([job])


if __name__ == "__main__":
    unittest.main()
