#!/usr/bin/env python3
"""Make the example figure of the "Facets" section of the documentation (analyzing_data.rst).

The data are synthetic: the rate-distortion curve of 4 codecs on 3 corpora. The figure is drawn with the same
declarative code that the page shows, in the `ieee` style and at the full page width of IEEE papers (7.16 in).

Usage (from this folder, with enb importable):
    python3 facets_example.py
Writes source/_static/facets_example.png.
"""
import os
import shutil
import tempfile

import numpy as np
import pandas as pd

import enb

HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT = os.path.join(HERE, "source", "_static", "facets_example.png")


def synthetic_results():
    """One row per codec, corpus and quality setting: bits per pixel and PSNR."""
    rng = np.random.default_rng(7)
    rows = []
    for corpus, difficulty in (("aerial", 0.0), ("medical", 4.0), ("satellite", -3.0)):
        for codec, gain in (("JPEG", 0.0), ("JPEG 2000", 2.5), ("CCSDS 122", 2.0), ("Learned", 4.0)):
            for bpp in (0.25, 0.5, 1, 1.5, 2, 3, 4):
                psnr = 28 + difficulty + gain + 5.5 * np.log2(bpp + 0.5) + rng.normal(0, 0.15)
                rows.append(dict(corpus=corpus, codec=codec, bpp=bpp, psnr=psnr))
    return pd.DataFrame(rows)


def main():
    results = synthetic_results()
    with tempfile.TemporaryDirectory() as tmp:
        enb.config.options.plot_dir = os.path.join(tmp, "plots")
        enb.config.options.analysis_dir = ""
        analysis = enb.Analysis(df=results, style="ieee")
        analysis.plot(enb.analysis.Line(
            "bpp", "psnr", group_by="codec", facet_by="corpus",
            fig_width=7.16, fig_height=2.5, show_grid=True,
            show_individual_samples=False, show_x_std=False, show_y_std=False, main_alpha=1,
            x_min=0, x_max=4.25, y_min=22, y_max=49,
            global_x_label="Bits per pixel", global_y_label="PSNR (dB)"))
        analysis.run()
        os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
        shutil.copy(analysis.requests[0].output_paths[0][:-3] + "png", OUTPUT)
    print(f"Written {OUTPUT}")


if __name__ == "__main__":
    main()
