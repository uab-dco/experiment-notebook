#!/usr/bin/env python3
"""Produces the figures of the manual section "More kinds of plots" (doc/source/analyzing_data.rst) with the declarative
interface, on the synthetic data of doc/plot_mocks/_mockdata.py. Run it from an empty folder (it writes `plots/` and
`analysis/` there); the figures are copied to doc/source/_static/plot_modes/ by hand."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "plot_mocks"))
import _mockdata  # pylint: disable=wrong-import-position
import enb  # pylint: disable=wrong-import-position

# Plots label their axes with the column names, so these columns are named for the reader
lossy = _mockdata.lossy_df().rename(columns={"bpp": "Rate (bpp)", "psnr_db": "PSNR (dB)", "codec": "Codec"})
lossless = _mockdata.lossless_df().rename(columns={"bpp": "Rate (bpp)", "compression_time_s": "Time (s)",
                                                   "family": "Family"})
averages = lossless.groupby(["Family", "level"], as_index=False)[["Rate (bpp)", "Time (s)"]].mean()

# 1. The distribution of a column per group, as a cumulative curve: "90% of the images above 32 dB"
analysis = enb.Analysis(df=lossy[lossy.quality == 4], style="ieee")
analysis.plot(enb.analysis.CDF("PSNR (dB)", group_by="Codec", legend_position="title", legend_column_count=3, name="cdf"))

# 2. Curves that can be told apart when printed in grayscale: a different line style per group
rates = enb.Analysis(df=lossy.groupby(["Codec", "quality"], as_index=False)[["Rate (bpp)", "PSNR (dB)"]].mean(), style="ieee")
rates.plot(enb.analysis.Line("Rate (bpp)", "PSNR (dB)", group_by="Codec", vary_line_styles=True, legend_position="title",
                             legend_column_count=3, name="rd_styles"))

# 3. The Pareto front of the configurations, over the lines of each codec family
front = enb.analysis.ParetoFront(averages["Rate (bpp)"], averages["Time (s)"], x_better="low", y_better="low",
                                 line_style="--", label="Pareto front")
tradeoff = enb.Analysis(df=averages, style="ieee")
tradeoff.plot(enb.analysis.Line("Rate (bpp)", "Time (s)", group_by="Family", vary_line_styles=True, semilog_y=True,
                                extra=front, x_min=4.25, x_max=5.3, y_min=5e-3, y_max=12, legend_column_count=3,
                                name="pareto"))
