#!/usr/bin/env python3
"""Corner cases of the analyzers and summary tables: names of groups, categories and keys that are empty or look special,
missing values and very few rows. The numbers are compared with values computed without enb.
"""
__author__ = "Miguel Hernández-Cabronero"

import unittest

import pandas as pd

from analyzer_stats import AnalyzerStatsTest, column
from enb.analysis import (CDF, DictNumericAnalyzer, Histogram, Line, ScalarNumeric3DAnalyzer, ScalarNumericAnalyzer,
                          Scatter, TwoNumericAnalyzer)


class UnusualNamesInLegendsTest(AnalyzerStatsTest):
    """matplotlib leaves labels that are empty or start with "_" out of the legends, and warns if none is left."""

    NAMES = (["", "a"], ["_a", "b"], ["_a", "_b"], [""])

    def frame(self, names):
        return pd.DataFrame(dict(g=names * 2, x=range(2 * len(names)), y=range(2 * len(names))))

    def assertOneEntryPerName(self, names, jobs, message):
        legends = self.legend_texts(jobs)
        self.assertEqual(1, len(legends), f"{message}: {legends}")
        self.assertEqual(sorted(names), sorted(text.strip() for text in legends[0]), message)

    def test_scatter_and_line(self):
        for names in self.NAMES:
            for mode in ("scatter", "line"):
                _, jobs = self.reduce(TwoNumericAnalyzer(), self.frame(names), [("x", "y")], group_by="g",
                                      show_count=False, selected_render_modes=[mode])
                self.assertOneEntryPerName(names, jobs, f"{names} {mode}")

    def test_cdf(self):
        for names in self.NAMES:
            _, jobs = self.reduce(ScalarNumericAnalyzer(), self.frame(names), ["x"], group_by="g", show_count=False,
                                  selected_render_modes=["cdf"])
            self.assertOneEntryPerName(names, jobs, str(names))

    def test_dictionaries_drawn_together(self):
        for names in self.NAMES:
            df = pd.DataFrame(dict(g=names, d=column([{"k": 1.0, "j": 2.0} for _ in names])))
            _, jobs = self.reduce(DictNumericAnalyzer(), df, ["d"], group_by="g", show_count=False,
                                  combine_groups=True)
            self.assertOneEntryPerName(names, jobs, str(names))

    def test_surfaces_and_contours(self):
        for names in self.NAMES[:3]:
            df = pd.DataFrame(dict(g=[n for n in names for _ in range(4)], x=[0, 1, 0, 1] * 2, y=[0, 0, 1, 1] * 2,
                                   z=range(8)))
            for mode in ("surface", "contour"):
                _, jobs = self.reduce(ScalarNumeric3DAnalyzer(), df, [("x", "y", "z")], group_by="g", show_count=False,
                                      selected_render_modes=[mode], combine_groups=True)
                self.assertOneEntryPerName(names, jobs, f"{names} {mode}")

    def test_declared_plots(self):
        for names in (["", "a"], ["_a", "_b"]):
            df = pd.DataFrame(dict(v=names, x=["p", "q"], y=[1, 2], lists=column([[1], [2]]),
                                   keys=column([{name: 1.0} for name in names])))
            for spec in (Histogram("v", style="stacked"), Line("x", "y", group_by="v", show_count=False),
                         Scatter("x", "y", group_by="v", show_count=False),
                         CDF("lists", group_by="v", show_count=False),
                         Histogram("lists", group_by="v", show_count=False),
                         Histogram("keys", mode="pairs", show="sum", style="stacked")):
                _, jobs = self.declared(spec, df)
                texts = [text.strip() for legend in self.legend_texts(jobs) for text in legend]
                for name in names:
                    self.assertIn(name, texts, f"{names} {spec!r}")


if __name__ == "__main__":
    unittest.main()
