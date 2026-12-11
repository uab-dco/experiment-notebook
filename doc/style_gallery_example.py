#!/usr/bin/env python3
"""Produces the figures of the style carousel in doc/source/analyzing_data.rst ("Using styles"): the same plot in a few
very different styles. Run it from an empty folder (it writes `plots/` there); the PNGs are copied to
doc/source/_static/style_gallery/ by hand."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "plot_mocks"))
import _mockdata  # pylint: disable=wrong-import-position
import enb  # pylint: disable=wrong-import-position

lossy = _mockdata.lossy_df().rename(columns={"bpp": "Rate (bpp)", "psnr_db": "PSNR (dB)", "codec": "Codec"})
rates = lossy.groupby(["Codec", "quality"], as_index=False)[["Rate (bpp)", "PSNR (dB)"]].mean()

# enb saves transparent PNGs by default; here the background of each style is wanted, so every save is made opaque
# (the worker processes are forked later, and inherit this)
import matplotlib.pyplot as plt  # pylint: disable=wrong-import-position
_savefig = plt.savefig
plt.savefig = lambda *args, **kwargs: _savefig(*args, **{**kwargs, "transparent": False})

STYLES = [None, "ieee", "dark_background", "seaborn-v0_8-darkgrid", "ggplot", "grayscale"]
for style in STYLES:
    name = style or "default"
    analysis = enb.Analysis(df=rates, style=style)
    analysis.plot(enb.analysis.Line("Rate (bpp)", "PSNR (dB)", group_by="Codec", legend_position="title",
                                    legend_column_count=3, fig_width=5, fig_height=3.4, name=f"style_{name}"))
