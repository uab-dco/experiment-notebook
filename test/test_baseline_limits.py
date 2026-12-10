#!/usr/bin/env python3
"""Axis limits of the plots against a baseline, and the grid of the styles."""

import unittest

import pandas as pd

from test_all import options
import enb.aanalysis
import enb.atable
import enb.render


class TestBaselineAxisLimits(unittest.TestCase):
    def limits(self, **kwargs):
        properties = {"rate": enb.atable.ColumnProperties("rate", plot_min=0, plot_max=8)}
        summary_df = pd.DataFrame({"rate_min": [-0.5], "rate_max": [2.0]})
        column_kwargs = {}
        enb.aanalysis._set_default_axis_limits(column_kwargs, summary_df, properties, "rate", "y", **kwargs)
        return column_kwargs["y_min"], column_kwargs["y_max"]

    def test_column_limits_apply_to_values(self):
        self.assertEqual((0, 8), self.limits())

    def test_differences_are_not_clipped_to_the_column_limits(self):
        self.assertEqual((-0.5, 2.0), self.limits(is_difference=True))


class TestStyleGrid(unittest.TestCase):
    def test_ieee_has_grid_and_subgrid_unless_refused(self):
        self.assertEqual((True, True), enb.render._style_grid_defaults(["ieee"], None, None))
        self.assertEqual((False, True), enb.render._style_grid_defaults(["ieee"], False, None))
        self.assertEqual((None, None), enb.render._style_grid_defaults(["default"], None, None))


if __name__ == "__main__":
    unittest.main()
