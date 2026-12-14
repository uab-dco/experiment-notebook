#!/usr/bin/env python3
"""Produces the figures of the manual about reference lines, model overlays and spread bars
(doc/source/analyzing_data.rst) with the declarative interface, on synthetic data. enb changes to the folder of the
script, so `plots/` and `analysis/` are written next to it (do not commit them); the PNG files are copied to
doc/source/_static/plot_modes/ by hand."""
import numpy as np
import pandas as pd

import enb
from enb.analysis import HorizontalLine, Line, Scatter, VerticalLine

rng = np.random.default_rng(7)
RATE, PSNR = "Rate (bpp)", "PSNR (dB)"

# ---------------------------------------------------------------------------------------------------------------
# Rate-distortion measurements: two codecs, six quality levels, three corpora, five images each (one row per image)
rows = []
for corpus, offset in (("Natural", 0.0), ("Satellite", -3.0), ("Medical", 4.0)):
    for codec, gain in (("Codec A", 0.0), ("Codec B", 1.2)):
        for quality in range(1, 7):
            for _ in range(5):
                rate = 0.35 * quality * rng.lognormal(0, 0.05)
                rows.append({"Corpus": corpus, "Codec": codec, "Quality": quality, RATE: rate,
                             PSNR: 27 + offset + gain + 7.5 * np.log2(rate + 0.6) + rng.normal(0, 0.4)})
measured = pd.DataFrame(rows)

# 1. Reference lines with a label (their entry in the legend) and a style of their own
curves = enb.Analysis(df=measured, style="ieee")
curves.plot(Line(RATE, PSNR, group_by="Codec", target_param="Quality", fig_width=3.5, fig_height=2.8, name="refs",
                 extra=[HorizontalLine(38, label="Target 38 dB", color="0.3", line_style="--"),
                        VerticalLine(1.5, label="Budget 1.5 bpp", color="C3", line_style="-.", line_width=1.5)]))

# 2. In facets, a reference per panel: a dict panel value -> number, or a function of the data of the panel
curves.plot(Line(RATE, PSNR, group_by="Codec", target_param="Quality", facet_by="Corpus", fig_width=7.16,
                 fig_height=2.6, name="refs_facets",
                 extra=[HorizontalLine({"Natural": 38, "Satellite": 33, "Medical": 42}, label="Target", color="0.3",
                                       line_style="--"),
                        HorizontalLine(lambda panel: panel[PSNR].mean(), label="Mean of the panel", color="0.3",
                                       line_style=":")]))

# 3. A model curve (line only) over simulated points (markers only): one group each
model_rate = np.linspace(0.5, 4.0, 40)
simulated_rate = np.repeat(np.arange(0.5, 4.01, 0.5), 6)
overlay = pd.concat([
    pd.DataFrame({"Series": "Simulation", RATE: simulated_rate,
                  "SQNR (dB)": 6.02 * simulated_rate - 1.5 + rng.normal(0, 0.5, simulated_rate.size)}),
    pd.DataFrame({"Series": "Model", RATE: model_rate, "SQNR (dB)": 6.02 * model_rate - 1.53})], ignore_index=True)
models = enb.Analysis(df=overlay, style="ieee")
models.plot(Line(RATE, "SQNR (dB)", group_by="Series", fig_width=3.5, fig_height=2.8, name="model_overlay",
                 draw_as={"Simulation": "markers", "Model": "line"}, vary_line_styles=True, main_alpha=1,
                 extra=HorizontalLine(20, label="Saturation", color="0.3", line_style="--"), legend_column_count=3))

# ---------------------------------------------------------------------------------------------------------------
# Quantizers: SQNR and rate of each image, per quantization step. The smallest steps are lossless for some images
# (infinite SQNR)
rows = []
for family, shift in (("Uniform", 0.0), ("Dead zone", -0.35)):
    for exponent in range(0, 6):
        for image in range(12):
            rate = max(0.2, 5.6 - exponent + shift + rng.normal(0, 0.35) + 0.12 * image / 12)
            sqnr = 6.02 * rate + rng.normal(0, 1.2)
            if exponent == 0 and image % 3 == 0:
                sqnr = np.inf
            rows.append({"Quantizer": family, "Step": 2 ** exponent, "Rate (bit/sample)": rate, "SQNR (dB)": sqnr})
quantizers = pd.DataFrame(rows)
spread = enb.Analysis(df=quantizers, style="ieee")

# 4. The range of the SQNR (min to max) and of the rate at every quantization step; the bars that go to infinity
# end in an arrow at the edge of the axes
spread.plot(Line("Rate (bit/sample)", "SQNR (dB)", group_by="Quantizer", target_param="Step", x_spread="minmax",
                 y_spread="minmax", fig_width=3.5, fig_height=3.0, name="spread_minmax"))

# 5. The same, with the infinite end clipped to a constant, and the median instead of the mean
spread.plot(Line("Rate (bit/sample)", "SQNR (dB)", group_by="Quantizer", target_param="Step", x_spread="minmax",
                 y_spread="minmax", spread_clip=60, center="median", fig_width=3.5, fig_height=3.0,
                 name="spread_clip"))

# 6. Scatter: one point per codec with the interquartile range in x and the 5-95% range in y, around the median
timing = pd.concat([
    pd.DataFrame({"Codec": codec, "Time (s)": rng.lognormal(np.log(t), 0.5, 60),
                  "Rate (bpp)": rng.normal(rate, spread_rate, 60)})
    for codec, t, rate, spread_rate in (("Codec A", 0.3, 4.4, 0.25), ("Codec B", 1.1, 4.0, 0.35),
                                        ("Codec C", 4.0, 3.7, 0.2))], ignore_index=True)
quantiles = enb.Analysis(df=timing, style="ieee")
quantiles.plot(Scatter("Time (s)", "Rate (bpp)", group_by="Codec", x_spread="iqr", y_spread=(0.05, 0.95),
                       center="median", show_individual_samples=False, fig_width=3.5, fig_height=2.8,
                       name="spread_quantiles"))
