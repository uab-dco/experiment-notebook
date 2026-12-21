#!/usr/bin/env python3
"""The option `show_count` of the declarative plots writes the rows of each group after its name ("A (3)") in the same
way in every kind of plot that has groups, with or without facets. Run with `python -m unittest test_legend_counts`."""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

import os
import re
import tempfile
import unittest

import test_all
import numpy as np
import pandas as pd

import enb
from enb.analysis import Analysis, Boxplot, CDF, Histogram, Line, MeanBars, Scatter

#: kind of plot -> function that makes it from the options
PLOTS = {
    "Scatter": lambda **o: Scatter("x", "y", group_by="g", **o),
    "Line": lambda **o: Line("x", "y", group_by="g", **o),
    "Histogram": lambda **o: Histogram("y", group_by="g", **o),
    "Boxplot": lambda **o: Boxplot("y", group_by="g", **o),
    "MeanBars": lambda **o: MeanBars("y", group_by="g", **o),
    "CDF": lambda **o: CDF("y", group_by="g", **o),
    "Line of dictionaries": lambda **o: Line("d", group_by="g", **o),
    "Histogram of dictionaries": lambda **o: Histogram("d", mode="counts", group_by="g", **o),
    "Boxplot of dictionaries": lambda **o: Boxplot("d", group_by="g", **o),
    "Scatter with facets": lambda **o: Scatter("x", "y", group_by="g", facet_by="f", **o),
    "Line with facets": lambda **o: Line("x", "y", group_by="g", facet_by="f", **o),
    "Boxplot with facets": lambda **o: Boxplot("y", group_by="g", facet_by="f", **o),
}


class TestShowCount(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = enb.config.options.plot_dir, enb.config.options.analysis_dir
        enb.config.options.plot_dir = os.path.join(self.tmp.name, "plots")
        enb.config.options.analysis_dir = os.path.join(self.tmp.name, "analysis")
        rng = np.random.default_rng(0)
        n = 60
        self.df = pd.DataFrame({
            "x": rng.uniform(0, 1, n), "y": rng.normal(0, 1, n), "g": ["a"] * 20 + ["b"] * 30 + ["c"] * 10,
            "f": (["p", "q"] * 30),
            "d": [dict(zip(range(4), rng.integers(1, 9, 4).tolist())) for _ in range(n)]})
        self.counts = {"a": 20, "b": 30, "c": 10}

    def tearDown(self):
        enb.config.options.plot_dir, enb.config.options.analysis_dir = self.previous
        self.tmp.cleanup()

    def texts(self, make, **options):
        """The texts of a figure that end with a number between parentheses, as drawn."""
        analysis = Analysis(df=self.df)
        analysis.plot(make(**options))
        request = analysis.run()[0]
        axes = []
        request.jobs[0].config.modify_axes = axes.append
        result = request.jobs[0].render()
        self.assertTrue(result.ok, result.traceback)
        figure = axes[0].figure
        found = []
        for axis in figure.axes:
            if axis.get_legend() is not None:
                found += [t.get_text() for t in axis.get_legend().get_texts()]
            found += [t.get_text() for t in axis.get_yticklabels() + axis.get_xticklabels()]
            found += [axis.get_ylabel(), axis.get_xlabel()]
        for legend in figure.legends:
            found += [t.get_text() for t in legend.get_texts()]
        return sorted({t for t in found if re.search(r" \(\d+\)$", t)})

    def test_every_kind_of_plot_obeys_show_count(self):
        for name, make in PLOTS.items():
            with self.subTest(name):
                self.assertEqual([], self.texts(make, show_count=False), name)
                found = self.texts(make, show_count=True)
                self.assertEqual({"a", "b", "c"}, {re.sub(r" \(\d+\)$", "", t) for t in found}, name)
                if "facets" not in name:
                    self.assertEqual(sorted(f"{g} ({n})" for g, n in self.counts.items()), found, name)

    def test_the_legend_of_facets_shows_the_rows_of_all_the_panels(self):
        # Each panel has half of the rows of each group
        self.assertEqual(sorted(f"{g} ({n})" for g, n in self.counts.items()),
                         self.texts(PLOTS["Scatter with facets"], show_count=True))

    def test_defaults_are_not_changed(self):
        shown = {name for name, make in PLOTS.items() if self.texts(make)}
        self.assertEqual({"Histogram", "Boxplot", "MeanBars", "CDF", "Line of dictionaries",
                          "Histogram of dictionaries", "Boxplot of dictionaries"}, shown)


if __name__ == "__main__":
    unittest.main()
