#!/usr/bin/env python3
"""The bins of a 2D colormap that have no data are not shown (they are transparent), instead of drawn as the value zero."""
import os
import tempfile
import unittest
from unittest import mock

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import enb.aanalysis
import enb.plotdata
from enb.config import options


class TestColormapNoData(unittest.TestCase):
    def test_nan_bins_are_drawn_with_the_no_data_color(self):
        matrix = np.array([[1., np.nan], [np.nan, 4.]])
        pld = enb.plotdata.Histogram2D(x_edges=[0, 1, 2], y_edges=[0, 1, 2], matrix_values=matrix)
        figure, axes = plt.subplots()
        pld.render(axes)
        cmap = axes.images[0].cmap
        self.assertEqual((1.0, 1.0, 1.0, 0.0), tuple(cmap(np.ma.masked)))
        self.assertNotEqual((1.0, 1.0, 1.0, 0.0), tuple(cmap(0.5)))
        plt.close(figure)

    def test_empty_bins_of_the_analyzer_are_nan(self):
        df = pd.DataFrame(dict(x=[0., 0.1, 1.0, 0.9], y=[0., 0.2, 1.0, 0.8], rate=[5., 6., 7., 8.]))
        recorded = []
        original = enb.plotdata.Histogram2D.__init__

        def recording_init(self, *args, **kwargs):
            original(self, *args, **kwargs)
            recorded.append(np.array(self.matrix_values))

        with tempfile.TemporaryDirectory() as tmp:
            old = options.plot_dir, options.analysis_dir
            options.plot_dir, options.analysis_dir = os.path.join(tmp, "plots"), os.path.join(tmp, "analysis")
            try:
                analyzer = enb.aanalysis.ScalarNumeric2DAnalyzer()
                analyzer.bin_count = 4
                analyzer.serial_summary = True
                with mock.patch.object(enb.plotdata.Histogram2D, "__init__", recording_init):
                    analyzer.get_df(full_df=df, target_columns=[("x", "y", "rate")])
            finally:
                options.plot_dir, options.analysis_dir = old
        self.assertTrue(recorded)
        matrix = recorded[0]
        self.assertTrue(np.isnan(matrix).any())
        self.assertTrue(np.isfinite(matrix).any())
        self.assertFalse((matrix == 0).any(), "empty bins must not be a value of zero")


if __name__ == "__main__":
    unittest.main()
