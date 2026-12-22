#!/usr/bin/env python3
"""Mock: mean and 95% confidence interval of a measurement over a swept parameter (throughput vs. block size,
8 repeated runs per point), one line per codec, with error bars. Proposed as an option of the `line` mode of
TwoNumericAnalyzer, ``enb.analysis.Line("log2_block", "throughput_mbps", group_by="codec", error="ci95")``, which would
average the y values of each x (as `average_identical_x` does today) and add the bars.
This mock is drawn by enb's renderer (`enb.analysis.render_plds_by_group`) with LineData + ErrorLines built by hand."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _mockdata as M  # noqa: E402
import enb  # noqa: E402
import scipy.stats  # noqa: E402

scratch = M.scratch_dir("sweep_ci")
df = M.sweep_df()
pds_by_group_name = {}
for codec, codec_df in df.groupby("codec"):
    stats = codec_df.groupby("log2_block")["throughput_mbps"].agg(["mean", "std", "count"]).reset_index()
    half_width = scipy.stats.t.ppf(0.975, stats["count"] - 1) * stats["std"] / stats["count"] ** 0.5
    pds_by_group_name[codec] = [
        enb.analysis.LineData(x_values=list(stats.log2_block), y_values=list(stats["mean"]), alpha=1,
                              line_width=1, marker_size=3.5),
        enb.analysis.ErrorLines(x_values=list(stats.log2_block), y_values=list(stats["mean"]),
                                err_neg_values=list(half_width), err_pos_values=list(half_width),
                                vertical=True, alpha=1, line_width=0.6, cap_size=1.5, marker_size=0)]

ticks = list(range(4, 13))
enb.analysis.render_plds_by_group(
    pds_by_group_name, os.path.join(scratch, "sweep_ci.pdf"), column_properties=enb.tables.ColumnProperties("throughput_mbps"),
    global_x_label="Block size (samples)", global_y_label="Throughput (MB/s)",
    combine_groups=True, vary_line_styles=True, legend_position="upper left", style_list=["ieee"],
    fig_width=M.ONE_COLUMN, fig_height=2.3, show_grid=True, show_subgrid=False,
    x_tick_list=ticks, x_tick_label_list=[f"$2^{{{t}}}$" for t in ticks],
    y_min=0, y_max=600, legend_column_count=3,
    output_formats=("pdf", "png"), png_dpi=M.PNG_DPI, deterministic_output=True)
print(M.collect(scratch, "sweep_ci"))
