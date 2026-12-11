#!/usr/bin/env python3
"""Mock: clustered (grouped) bars with error bars: the mean rate of each codec (bars, with a hatch pattern each for
grayscale prints) in each corpus (clusters), with +/- one standard deviation. Proposed as a second grouping
column of the `hbar` mode, vertical version: ``enb.analysis.Bars("bpp", group_by="codec", by="corpus")`` (`by` names the
clusters; the only new keyword). This mock is drawn by enb's renderer with BarData + ErrorLines built by hand."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _mockdata as M  # noqa: E402
import enb  # noqa: E402

scratch = M.scratch_dir("grouped_bars")
df = M.lossless_df()
df = df[df.codec.isin(["gzip 6", "bzip2 9", "Zstandard 3", "LZMA 6"])]
corpora = ["Natural", "Medical", "Satellite", "Synthetic"]
codecs = ["gzip 6", "bzip2 9", "Zstandard 3", "LZMA 6"]
patterns = ["", "////", "....", "xxxx"]
width = 0.8 / len(codecs)

pds_by_group_name = {}
for i, codec in enumerate(codecs):
    stats = df[df.codec == codec].groupby("corpus")["bpp"].agg(["mean", "std"]).reindex(corpora)
    x_values = [c + (i - (len(codecs) - 1) / 2) * width for c in range(len(corpora))]
    pds_by_group_name[codec] = [
        enb.analysis.BarData(x_values=x_values, y_values=list(stats["mean"]), pattern=patterns[i], alpha=1,
                             extra_kwargs=dict(width=width, linewidth=0.5)),
        enb.analysis.ErrorLines(x_values=x_values, y_values=list(stats["mean"]), err_neg_values=list(stats["std"]),
                                err_pos_values=list(stats["std"]), vertical=True, alpha=1, line_width=0.6,
                                cap_size=1.5, marker_size=0, color="black")]

enb.analysis.render_plds_by_group(
    pds_by_group_name, os.path.join(scratch, "grouped_bars.pdf"),
    column_properties=enb.tables.ColumnProperties("bpp"),
    global_x_label=None, global_y_label="Rate (bpp)", group_name_order=codecs,
    combine_groups=True, legend_position="title", legend_column_count=4, style_list=["ieee"],
    fig_width=M.ONE_COLUMN, fig_height=2.1, show_grid=False, show_subgrid=False,
    x_tick_list=list(range(len(corpora))), x_tick_label_list=corpora, x_min=-0.5, x_max=len(corpora) - 0.5,
    y_min=0, y_max=8, output_formats=("pdf", "png"), png_dpi=M.PNG_DPI, deterministic_output=True,
    modify_axes=lambda ax: ax.grid(axis="y", alpha=0.4))
print(M.collect(scratch, "grouped_bars"))
