#!/usr/bin/env python3
"""Make the example figures of the "Groups defined by several columns" part of the documentation (analyzing_data.rst).

The data are synthetic: the compressed data rate of 3 codecs on 3 sample types. The figures are drawn with the same
declarative code that the page shows, in the `ieee` style and at the width of one column of IEEE papers (3.5 in).

Usage (from this folder, with enb importable):
    python3 multi_group_by_example.py
Writes source/_static/multi_group_by_boxplot.png and source/_static/multi_group_by_scatter.png.
"""
import os
import shutil
import tempfile

import numpy as np
import pandas as pd

import enb

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "source", "_static")


def synthetic_results():
    """One row per file, codec and sample type."""
    rng = np.random.default_rng(11)
    rows = []
    for codec, gain in (("BZIP2 level 5", 0.3), ("LZMA level 1", 0.1), ("LZMA level 9", 0.0)):
        for type_name, rate in (("u8be", 5.8), ("s16be", 9.0), ("u16le", 15.5)):
            for _ in range(24):
                size = (5e4 if type_name == "u8be" else 1e5) * (1 + rng.uniform(-0.3, 0.3))
                rows.append(dict(task_label=codec, type_name=type_name, size_bytes=size,
                                 bpppc=rate + gain + rng.normal(0, 0.5)))
    return pd.DataFrame(rows)


def main():
    results = synthetic_results()
    with tempfile.TemporaryDirectory() as tmp:
        enb.config.options.plot_dir = os.path.join(tmp, "plots")
        enb.config.options.analysis_dir = ""
        analysis = enb.Analysis(df=results, style="ieee")
        analysis.plot(enb.analysis.Boxplot("bpppc", group_by=["task_label", "type_name"], fig_width=3.5,
                                           global_x_label="Compressed data rate (bpppc)"))
        analysis.plot(enb.analysis.Scatter("size_bytes", "bpppc", group_by=["task_label", "type_name"], fig_width=3.5,
                                           show_individual_samples=False, global_x_label="Size (bytes)",
                                           global_y_label="Compressed data rate (bpppc)"))
        analysis.run()
        os.makedirs(STATIC, exist_ok=True)
        for request, name in zip(analysis.requests, ("boxplot", "scatter")):
            shutil.copy(request.output_paths[0][:-3] + "png", os.path.join(STATIC, f"multi_group_by_{name}.png"))
    print(f"Written {STATIC}/multi_group_by_*.png")


if __name__ == "__main__":
    main()
