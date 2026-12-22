#!/usr/bin/env python3
"""Mock: violin plots with the individual samples (strip, jittered) and the median and quartiles, one row per codec:
the shape of a skewed distribution (here, compression time), which a box plot hides. Proposed as a new render mode of
ScalarNumericAnalyzer, ``enb.Violin("compression_time_s", group_by="codec")``; the samples are already an option of
the boxplot mode (`show_individual_samples`). The `Violin` plottable data below is the prototype of the class that
would go into enb.analysis; the figure is drawn by enb's renderer."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _mockdata as M  # noqa: E402
import enb  # noqa: E402
import numpy as np  # noqa: E402


class Violin(enb.analysis.PlottableData2D):
    """Kernel density of the samples (x_values) drawn around the row y_values[0], with the median (white dot),
    the interquartile range (thick line) and, optionally, the samples jittered vertically."""

    def __init__(self, samples, row, show_samples=True, width=0.8, **kwargs):
        super().__init__(x_values=list(samples), y_values=[row] * len(samples), **kwargs)
        self.row, self.show_samples, self.width = row, show_samples, width

    def render(self, axes=None):
        samples = np.asarray(self.x_values, dtype=float)
        try:
            parts = axes.violinplot([samples], positions=[self.row], orientation="horizontal", widths=self.width,
                                    showextrema=False, points=200)
        except TypeError:  # matplotlib < 3.10
            parts = axes.violinplot([samples], positions=[self.row], vert=False, widths=self.width,
                                    showextrema=False, points=200)
        for body in parts["bodies"]:
            body.set_facecolor(self.color)
            body.set_edgecolor("black")
            body.set_linewidth(0.4)
            body.set_alpha(0.45)
        q1, median, q3 = np.percentile(samples, [25, 50, 75])
        axes.plot([q1, q3], [self.row, self.row], color="black", linewidth=2.2, solid_capstyle="butt", zorder=3)
        axes.plot([median], [self.row], marker="o", color="white", markeredgecolor="black", markersize=3.5,
                  markeredgewidth=0.5, zorder=4)
        if self.show_samples:
            jitter = np.random.default_rng(0).uniform(-0.12, 0.12, len(samples))
            axes.scatter(samples, self.row + jitter, s=1.5, color="black", alpha=0.5, linewidths=0, zorder=2)


scratch = M.scratch_dir("violin_strip")
df = M.lossy_df()
df = df[df.quality == 4]
codecs = sorted(df.codec.unique(), key=lambda c: df[df.codec == c].compression_time_s.median())
pds_by_group_name = {codec: [Violin(1000 * df[df.codec == codec].compression_time_s, row=i)]
                     for i, codec in enumerate(codecs)}
enb.analysis.render_plds_by_group(
    pds_by_group_name, os.path.join(scratch, "violin_strip.pdf"),
    column_properties=enb.tables.ColumnProperties("compression_time_ms"),
    global_x_label="Compression time (ms)", global_y_label=None, group_name_order=codecs, combine_groups=True,
    show_legend=False, style_list=["ieee"], fig_width=M.ONE_COLUMN, fig_height=2.2, show_grid=False,
    y_tick_list=list(range(len(codecs))), y_tick_label_list=[f"{c} ({len(pds_by_group_name[c][0].x_values)})"
                                                              for c in codecs],
    y_min=-0.6, y_max=len(codecs) - 0.4, x_min=0, x_max=1050 * df.compression_time_s.max(), output_formats=("pdf", "png"), png_dpi=M.PNG_DPI,
    deterministic_output=True, modify_axes=lambda ax: ax.grid(axis="x", alpha=0.4))
print(M.collect(scratch, "violin_strip"))
