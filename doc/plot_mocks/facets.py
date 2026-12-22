#!/usr/bin/env python3
"""Mock: small multiples (facets) for a full-width IEEE figure (7.16 in): the same rate-distortion plot for each value
of a column (here, the image complexity class), side by side, sharing the y axis and one legend for all.
Proposed as one keyword of any plot spec, ``enb.analysis.Line("bpp", "psnr_db", group_by="codec", facet="complexity")``,
which needs a grid of subplots (columns) in enb.analysis.draw (today it only stacks one row per group).
This mock is plain matplotlib with the `ieee` style of enb."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _mockdata as M  # noqa: E402
import matplotlib  # noqa: E402

matplotlib.use("Agg")
from matplotlib import pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

df = M.lossy_df()
complexity = df.groupby("image").bpp.mean().rank(pct=True)
df["complexity"] = pd.cut(df.image.map(complexity), [0, 1 / 3, 2 / 3, 1], labels=["Low", "Medium", "High"])
markers = ["o", "X", "s", "*", "p"]
styles = ["-", "--", ":", "-.", (0, (5, 1, 1, 1, 1, 1))]
codecs = list(M.LOSSY_CODECS)

with plt.style.context(M.IEEE_STYLE):
    figure, axes_list = plt.subplots(1, 3, sharey=True, figsize=(M.TWO_COLUMNS, 2.0))
    for axes, (name, facet_df) in zip(axes_list, df.groupby("complexity", observed=True)):
        avg = facet_df.groupby(["codec", "quality"], as_index=False)[["bpp", "psnr_db"]].mean()
        for i, codec in enumerate(codecs):
            line = avg[avg.codec == codec]
            axes.plot(line.bpp, line.psnr_db, marker=markers[i], linestyle=styles[i], markersize=3, label=codec)
        axes.set_title(f"{name} complexity ({facet_df.image.nunique()} images)")
        axes.set_xlabel("Rate (bpp)")
        axes.grid(alpha=0.4)
        axes.tick_params(direction="in", which="both")
        axes.minorticks_on()
    axes_list[0].set_ylabel("PSNR (dB)")
    handles, labels = axes_list[0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="lower center", bbox_to_anchor=(0.5, 0.98), ncol=len(codecs))
    figure.tight_layout(w_pad=0.6)
    print(M.save_matplotlib(figure, "facets"))
