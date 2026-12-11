#!/usr/bin/env python3
"""Mock: empirical CDF of the PSNR per codec, with the new `cdf` render mode of ScalarNumericAnalyzer
(declarative form: ``enb.analysis.CDF("psnr_db", group_by="codec")``) and the new `vary_line_styles` option.
Drawn entirely by enb."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _mockdata as M  # noqa: E402
import enb  # noqa: E402

scratch = M.scratch_dir("ecdf")
enb.config.options.analysis_dir = scratch
df = M.lossy_df()
df = df[df.quality == 4]

analyzer = enb.analysis.ScalarNumericAnalyzer()
analyzer.get_df(full_df=df, target_columns=["psnr_db"], group_by="codec", selected_render_modes=["cdf"],
                column_to_properties={"psnr_db": enb.tables.ColumnProperties("psnr_db", label="PSNR (dB)")},
                **M.enb_render_options(scratch, vary_line_styles=True, legend_position="lower right",
                                       legend_column_count=1, show_count=False))
print(M.collect(scratch, "ecdf"))
