#!/usr/bin/env python3
"""Tests that the options of the plots declared with `enb.Analysis` either have an effect or are rejected when the plot
is declared (before, many were accepted and silently ignored).
Run with `cd test && python -m unittest test_ignored_options`.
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

import enb
from enb.config import options

from test_figure_size import make_df, SPECS

options.cpu_limit = 4


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_ignored_options_")
        self.saved = (options.plot_dir, options.analysis_dir, os.getcwd())
        self.df = make_df()
        self.count = 0

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self.saved[:2]
        os.chdir(self.saved[2])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def requests(self, spec):
        """Draw the plot and return the PlotJob that was drawn."""
        self.count += 1
        options.plot_dir = os.path.join(self.tmp, f"p{self.count}", "plots")
        options.analysis_dir = os.path.join(self.tmp, f"p{self.count}", "analysis")
        analysis = enb.Analysis(df=self.df, style="ieee")
        analysis.plot(spec)
        analysis.run()
        self.assertEqual(1, len(analysis.requests))
        self.assertEqual(1, len(analysis.requests[0].jobs))
        return analysis.requests[0].jobs[0]


class TestOptionsThatWork(Env):
    def test_figure_options_reach_the_figure(self):
        for name, value in (("horizontal_margin", 0.2), ("vertical_margin", 0.2), ("legend_column_count", 3),
                            ("semilog_y_min_bound", 1e-3), ("semilog_y_base", 2)):
            with self.subTest(option=name):
                job = self.requests(enb.analysis.Scatter("x", "y", group_by="group", **{name: value}))
                self.assertEqual(value, getattr(job.config, name))

    def test_cdf_can_hide_its_legend(self):
        shown = self.requests(enb.analysis.CDF("size", group_by="group"))
        hidden = self.requests(enb.analysis.CDF("size", group_by="group", show_legend=False))
        self.assertTrue(shown.config.show_legend)
        self.assertFalse(hidden.config.show_legend)

    def test_line_width_of_lines(self):
        def widths(**options_of_plot):
            job = self.requests(enb.analysis.Line("x", "y", group_by="group", **options_of_plot))
            return {pld.line_width for plds in job.pds_by_group_name.values() for pld in plds
                    if isinstance(pld, enb.analysis.LineData)}
        self.assertEqual({1.5}, widths())
        self.assertEqual({0.5}, widths(main_line_width=0.5))

    def test_colormap_bad_data_color_reaches_the_map(self):
        job = self.requests(enb.analysis.Colormap("grid_x", "grid_y", "z", bad_data_color="green"))
        colormaps = [pld for plds in job.pds_by_group_name.values() for pld in plds
                     if isinstance(pld, enb.analysis.MatrixData)]
        self.assertTrue(colormaps)
        self.assertTrue(all(c.bad_data_color == "green" for c in colormaps))


class TestOptionsWithoutEffect(Env):
    def declare(self, spec):
        return enb.Analysis(df=self.df, style="ieee").plot(spec)

    def test_rejected_when_declared(self):
        cases = [
            lambda: enb.analysis.Scatter("x", "y", group_by="group", main_line_width=3),
            lambda: enb.analysis.Line("x", "y", group_by="group", show_linear_regression=True),
            lambda: enb.analysis.CDF("size", group_by="group", show_individual_samples=True),
            lambda: enb.analysis.MeanBars("size", group_by="group", y_min=1),
            lambda: enb.analysis.Boxplot("size", group_by="group", combine_groups=False),
            lambda: enb.analysis.Surface("x", "y", "z", semilog_y=True),
            lambda: enb.analysis.Contour("x", "y", "z", show_grid=True),
            lambda: enb.analysis.Colormap("grid_x", "grid_y", "z", show_subgrid=True),
            lambda: enb.analysis.Histogram("size", group_by="group", global_group_name="Everything"),
            lambda: enb.analysis.Boxplot("size", group_by="group", show_reference_group=False),
            lambda: enb.analysis.Line("x", "y", group_by="group", facet_by="group", title_y=0.9),
        ]
        for make in cases:
            with self.subTest(case=cases.index(make)):
                with self.assertRaisesRegex(ValueError, "no effect"):
                    self.declare(make())

    def test_default_values_and_working_options_are_accepted(self):
        for spec in (enb.analysis.Boxplot("size", group_by="group", combine_groups=True, x_min=0),
                     enb.analysis.Scatter("x", "y", group_by="group", main_line_width=2),
                     enb.analysis.Histogram("size", group_by="group", show_individual_samples=False),
                     enb.analysis.MeanBars("size", group_by="group", x_min=0, fig_height=2)):
            with self.subTest(spec=spec):
                self.declare(spec)


if __name__ == "__main__":
    unittest.main()
