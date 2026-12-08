"""Synthetic, seeded data and small helpers shared by the plot mock scripts of this folder (see doc/plot_ideas.md).

The data imitate two typical enb experiments:

- `lossy_df()`: a lossy image compression experiment, one row per (image, codec, quality parameter), with the rate
  (bpp), the PSNR (dB) and the compression time (s).
- `lossless_df()`: a lossless experiment over several codec families and effort levels, one row per (image, codec
  configuration), with the rate (bpp), the compression time (s) and the corpus of the image.
- `sweep_df()`: a parameter sweep (block size) with repeated runs, one row per (codec, block size, run), with the
  throughput (MB/s).

Outputs (PNG and PDF) are written next to the scripts; everything else (enb's analysis tables) goes to a scratch
folder outside the repository (ENB_MOCK_TMP, by default ~/tmp/enb/plotideas_tmp).
"""
import glob
import os
import shutil

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = os.environ.get("ENB_MOCK_TMP", os.path.expanduser("~/tmp/enb/plotideas_tmp"))

#: IEEE column widths, in inches
ONE_COLUMN = 3.5
TWO_COLUMNS = 7.16
#: Resolution of the PNG previews (the PDF is the real output)
PNG_DPI = 200

LOSSY_CODECS = {
    # name: (PSNR offset in dB, relative time)
    "JPEG": (29.0, 1.0),
    "JPEG 2000": (31.0, 3.0),
    "JPEG XL": (32.2, 4.5),
    "HEVC Intra": (32.8, 20.0),
    "Proposed": (33.6, 9.0),
}


def lossy_df(image_count=40, seed=1):
    """One row per (image, codec, quality)."""
    rng = np.random.default_rng(seed)
    complexity = rng.uniform(0.6, 1.4, image_count)
    rows = []
    for codec, (offset, relative_time) in LOSSY_CODECS.items():
        for quality in range(1, 7):
            for image, c in enumerate(complexity):
                bpp = 0.125 * 2 ** (quality - 1) * c * rng.lognormal(0, 0.08)
                psnr = offset + 6.02 * np.log2(bpp / c) * 0.85 - 3 * (c - 1) + rng.normal(0, 0.6)
                time = 0.01 * relative_time * (1 + 0.3 * bpp) * c * rng.lognormal(0, 0.25)
                rows.append(dict(image=f"img{image:02d}", codec=codec, quality=quality,
                                 bpp=bpp, psnr_db=psnr, compression_time_s=time))
    return pd.DataFrame(rows)


LOSSLESS_FAMILIES = {
    # family: (levels, best bpp, bpp gain per level, base time, time growth per level)
    "gzip": ([1, 3, 6, 9], 4.9, 0.06, 0.020, 1.35),
    "bzip2": ([1, 5, 9], 4.5, 0.03, 0.090, 1.05),
    "Zstandard": ([1, 3, 9, 15, 19], 4.8, 0.045, 0.006, 1.45),
    "LZMA": ([0, 3, 6, 9], 4.3, 0.04, 0.120, 1.25),
    "Brotli": ([1, 5, 9, 11], 4.7, 0.05, 0.010, 1.55),
}


def lossless_df(image_count=30, seed=2):
    """One row per (image, codec configuration)."""
    rng = np.random.default_rng(seed)
    complexity = rng.uniform(0.8, 1.2, image_count)
    corpus = rng.choice(["Natural", "Medical", "Satellite", "Synthetic"], image_count)
    corpus_factor = {"Natural": 1.0, "Medical": 0.85, "Satellite": 1.12, "Synthetic": 0.55}
    rows = []
    for family, (levels, bpp0, gain, time0, growth) in LOSSLESS_FAMILIES.items():
        for level in levels:
            for image in range(image_count):
                c = complexity[image] * corpus_factor[corpus[image]]
                bpp = (bpp0 + 1.2 - gain * level * 1.5) * c * rng.lognormal(0, 0.03)
                time = time0 * growth ** level * rng.lognormal(0, 0.15)
                rows.append(dict(image=f"img{image:02d}", corpus=corpus[image], family=family, level=level,
                                 codec=f"{family} {level}", bpp=bpp, compression_time_s=time))
    return pd.DataFrame(rows)


def sweep_df(runs=8, seed=3):
    """One row per (codec, block size, run): throughput in MB/s, with run-to-run noise."""
    rng = np.random.default_rng(seed)
    rows = []
    for codec, (peak, best_log2, spread) in {"Baseline": (120, 6, 2.5), "SIMD": (310, 7, 2.0),
                                              "GPU": (520, 10, 1.6)}.items():
        for log2_block in range(4, 13):
            for run in range(runs):
                mean = peak * np.exp(-((log2_block - best_log2) / spread) ** 2 / 2)
                rows.append(dict(codec=codec, block_size=2 ** log2_block, log2_block=log2_block, run=run,
                                 throughput_mbps=max(1.0, mean * rng.lognormal(0, 0.06 + 0.02 * (codec == "GPU")))))
    return pd.DataFrame(rows)


def scratch_dir(name):
    """A fresh scratch folder for the enb outputs of one mock."""
    path = os.path.join(TMP, name)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    return path


def collect(scratch, name):
    """Copy the (single) PDF and PNG that enb wrote below `scratch` to <this folder>/<name>.{pdf,png}."""
    for extension in ("pdf", "png"):
        found = sorted(glob.glob(os.path.join(scratch, "**", f"*.{extension}"), recursive=True),
                       key=os.path.getmtime)
        if not found:
            raise FileNotFoundError(f"No {extension} produced in {scratch}")
        shutil.copyfile(found[-1], os.path.join(HERE, f"{name}.{extension}"))
    return os.path.join(HERE, f"{name}.png")


def enb_render_options(scratch, **extra):
    """Rendering options common to all the enb-based mocks: IEEE style, one column, PDF + PNG preview."""
    options = dict(output_plot_dir=scratch, style_list=["ieee"], fig_width=ONE_COLUMN, fig_height=2.3,
                   show_grid=True, show_subgrid=False, output_formats=("pdf", "png"), png_dpi=PNG_DPI)
    options.update(extra)
    return options


def save_matplotlib(figure, name):
    """Save a plain matplotlib figure as <this folder>/<name>.{pdf,png} (for the mocks not drawn by enb yet)."""
    figure.savefig(os.path.join(HERE, f"{name}.pdf"), bbox_inches="tight", metadata={"CreationDate": None})
    figure.savefig(os.path.join(HERE, f"{name}.png"), bbox_inches="tight", dpi=PNG_DPI)
    return os.path.join(HERE, f"{name}.png")


IEEE_STYLE = os.path.join(os.path.dirname(os.path.dirname(HERE)), "enb", "config", "mpl_styles", "ieee")
