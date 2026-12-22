#!/usr/bin/env python3
"""Tests that `fig_width` and `fig_height` of a plot declared with `enb.Analysis` give a figure of that size, for every
kind of plot (before, they were silently ignored by most of them).
Run with `cd test && python -m unittest test_figure_size`.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/08"

import glob
import os
import shutil
import tempfile
import unittest

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd
from PIL import Image

import enb
from enb.config import options

options.cpu_limit = 4


def make_df():
    rng = np.random.default_rng(3)
    rows = []
    for group in ("a", "b"):
        for _ in range(30):
            x, y = rng.uniform(0, 5, size=2)
            rows.append(dict(group=group, x=x, y=y, z=x * y + rng.normal() * 0.1, size=1 + rng.uniform(), grid_x=_ % 6,
                             grid_y=_ // 6))
    return pd.DataFrame(rows)


SPECS = {
    "boxplot": lambda **o: enb.analysis.Boxplot("size", group_by="group", **o),
    "histogram": lambda **o: enb.analysis.Histogram("size", group_by="group", **o),
    "cdf": lambda **o: enb.analysis.CDF("size", group_by="group", **o),
    "bars": lambda **o: enb.analysis.MeanBars("size", group_by="group", **o),
    "scatter": lambda **o: enb.analysis.Scatter("x", "y", group_by="group", **o),
    "line": lambda **o: enb.analysis.Line("x", "y", group_by="group", **o),
    "colormap": lambda **o: enb.analysis.Colormap("grid_x", "grid_y", "z", **o),
    "surface": lambda **o: enb.analysis.Surface("x", "y", "z", **o),
    "contour": lambda **o: enb.analysis.Contour("x", "y", "z", **o),
}


class TestFigureSize(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_figure_size_")
        self.saved = (options.plot_dir, options.analysis_dir, os.getcwd())
        self.df = make_df()

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self.saved[:2]
        os.chdir(self.saved[2])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def size(self, name, tag, **options_of_plot):
        options.plot_dir = os.path.join(self.tmp, name, tag, "plots")
        options.analysis_dir = os.path.join(self.tmp, name, tag, "analysis")
        analysis = enb.Analysis(df=self.df, style="ieee")
        analysis.plot(SPECS[name](**options_of_plot))
        analysis.run()
        paths = glob.glob(os.path.join(options.plot_dir, "**", "*.png"), recursive=True)
        self.assertEqual(1, len(paths), (name, paths))
        return Image.open(paths[0]).size

    def test_every_plot_follows_fig_width_and_fig_height(self):
        for name in SPECS:
            with self.subTest(plot=name):
                small = self.size(name, "small", fig_width=3, fig_height=2)
                large = self.size(name, "large", fig_width=8, fig_height=6)
                self.assertGreater(large[0], 2 * small[0], (name, small, large))
                self.assertGreater(large[1], 2 * small[1], (name, small, large))

    def test_only_the_width_given_keeps_the_default_height(self):
        for name in ("boxplot", "scatter"):
            with self.subTest(plot=name):
                default = self.size(name, "default")
                wide = self.size(name, "wide", fig_width=9)
                self.assertGreater(wide[0], default[0])
                self.assertEqual(wide[1], default[1])

    def test_nothing_given_is_the_same_as_before(self):
        for name in SPECS:
            with self.subTest(plot=name):
                self.assertEqual(self.size(name, "a"), self.size(name, "b"))


if __name__ == "__main__":
    unittest.main()
