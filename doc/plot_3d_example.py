#!/usr/bin/env python3
"""Produces the figures of the manual sections "3D surfaces" and "Contour lines (efficiency profiles)"
(doc/source/analyzing_data.rst) with the declarative interface, on synthetic data. Run it from an empty folder (it writes
`plots/` and `analysis/` there); the PNG files are copied to doc/source/_static/plot_modes/ by hand."""
import numpy as np
import pandas as pd

import enb


def efficiency(log_block, step, scale):
    """A smooth profile with one maximum: the efficiency of a codec as a function of two parameters."""
    return scale * (60 * np.exp(-((log_block - 4.5) ** 2 / 2.5 + (step - 6) ** 2 / 14)) + 8)


rng = np.random.default_rng(3)
CODECS = {"Codec A": 1.0, "Codec B": 0.6}

# Measured on a regular grid of parameters, with a different noise for each of the 4 images of the corpus
blocks, steps = np.meshgrid(np.arange(2, 7.1, 0.5), np.arange(1, 13.1, 1.5))
gridded = pd.concat([
    pd.DataFrame({"Log2 block size": blocks.ravel(), "Quantization step": steps.ravel(), "Image": image,
                  "Codec": codec,
                  "Throughput (MB per s)": efficiency(blocks.ravel(), steps.ravel(), scale)
                                       * rng.normal(1, 0.03, blocks.size)})
    for image in range(4) for codec, scale in CODECS.items()], ignore_index=True)

# Measured at random parameters (an optimizer or a random search does not visit a grid)
count = 400
random_blocks = rng.uniform(2, 7, count)
random_steps = rng.uniform(1, 13, count)
scattered = pd.concat([
    pd.DataFrame({"Log2 block size": random_blocks, "Quantization step": random_steps, "Codec": codec,
                  "Throughput (MB per s)": efficiency(random_blocks, random_steps, scale) * rng.normal(1, 0.01, count)})
    for codec, scale in CODECS.items()], ignore_index=True)

A, B, C = "Log2 block size", "Quantization step", "Throughput (MB per s)"

# 1. A surface over a grid (the samples of the 4 images with the same parameters are averaged), one codec
grid = enb.Analysis(df=gridded[gridded.Codec == "Codec A"], style="ieee")
grid.plot(enb.analysis.Surface(A, B, C, name="surface_grid", fig_width=4.5, fig_height=3.8, elev=28, azim=-125))

# 2. Surfaces over scattered samples, one per codec in the same axes
groups = enb.Analysis(df=scattered, style="ieee")
groups.plot(enb.analysis.Surface(A, B, C, group_by="Codec", name="surface_groups", fig_width=4.5, fig_height=3.8,
                                 elev=24, azim=-130, legend_column_count=2))
# 3. The same data, as a wireframe and as points
groups.plot(enb.analysis.Surface(A, B, C, kind="wireframe", name="surface_wireframe", fig_width=4.5, fig_height=3.8,
                                 elev=28, azim=-125, where="Codec == 'Codec A'"))

# 4. Iso-lines with their values (an efficiency profile), one color per codec
groups.plot(enb.analysis.Contour(A, B, C, group_by="Codec", levels=[10, 20, 40, 60], name="contour_groups",
                                 fig_width=4.5, fig_height=3.6, label_format="{:g}", legend_column_count=2))

# 5. Filled contours, one panel per codec with a common color scale
groups.plot(enb.analysis.Contour(A, B, C, group_by="Codec", filled=True, levels=10, show_points=True,
                                 name="contour_filled", fig_width=3.4, fig_height=3.2))
