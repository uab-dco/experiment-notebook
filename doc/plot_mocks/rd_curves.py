#!/usr/bin/env python3
"""Mock: rate-distortion curves (average PSNR vs. average rate per quality parameter, one curve per codec),
print-ready: opaque lines, one marker and one line style per codec (`vary_line_styles=True`, new), legend inside.
Declarative form: ``enb.analysis.Line("bpp", "psnr_db", group_by="codec", average_identical_x=True,
vary_line_styles=True)`` on the table averaged per (codec, quality). Drawn entirely by enb."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _mockdata as M  # noqa: E402
import enb  # noqa: E402

scratch = M.scratch_dir("rd_curves")
enb.config.options.analysis_dir = scratch
df = M.lossy_df().groupby(["codec", "quality"], as_index=False)[["bpp", "psnr_db"]].mean()

analyzer = enb.analysis.TwoNumericAnalyzer()
analyzer.main_alpha = 1
analyzer.get_df(full_df=df, target_columns=[("bpp", "psnr_db")], group_by="codec", selected_render_modes=["line"],
                column_to_properties={"bpp": enb.tables.ColumnProperties("bpp", label="Rate (bpp)"),
                                      "psnr_db": enb.tables.ColumnProperties("psnr_db", label="PSNR (dB)")},
                **M.enb_render_options(scratch, vary_line_styles=True, legend_position="lower right",
                                       legend_column_count=1, x_min=0, x_max=4.5))
print(M.collect(scratch, "rd_curves"))
