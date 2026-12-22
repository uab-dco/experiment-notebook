#!/usr/bin/env python3
"""Mock: trade-off plot (compression time vs. rate of every codec configuration, one line per codec family through
its effort levels) with the Pareto front of all the configurations highlighted by the new
`enb.analysis.ParetoFront` (circled points and the staircase that bounds the dominated region).
Declarative form: ``enb.analysis.Line("bpp", "compression_time_s", group_by="family", semilog_y=True,
extra=enb.analysis.ParetoFront(avg.bpp, avg.compression_time_s, x_better="low", y_better="low"))``.
Drawn entirely by enb."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _mockdata as M  # noqa: E402
import enb  # noqa: E402

scratch = M.scratch_dir("pareto")
enb.config.options.analysis_dir = scratch
avg = M.lossless_df().groupby(["family", "level"], as_index=False)[["bpp", "compression_time_s"]].mean()
front = enb.analysis.ParetoFront(avg.bpp, avg.compression_time_s, x_better="low", y_better="low",
                                 line_style="--", line_width=0.6, label="Pareto front")

analyzer = enb.analysis.TwoNumericAnalyzer()
analyzer.main_alpha = 1
analyzer.get_df(full_df=avg, target_columns=[("bpp", "compression_time_s")], group_by="family",
                selected_render_modes=["line"],
                column_to_properties={
                    "bpp": enb.tables.ColumnProperties("bpp", label="Rate (bpp)"),
                    "compression_time_s": enb.tables.ColumnProperties(
                        "compression_time_s", label="Compression time (s)", semilog_y=True)},
                **M.enb_render_options(scratch, vary_line_styles=True, legend_position="title",
                                       legend_column_count=3, extra_plds=[front], fig_height=2.5, semilog_y=True,
                                       y_min=3e-3, y_max=10))
print(M.collect(scratch, "pareto"))
