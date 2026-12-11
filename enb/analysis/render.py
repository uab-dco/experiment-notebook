#!/usr/bin/env python3
"""Render plots using matplotlib and enb.analysis.draw.PlottableData instances.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/03/09"

from typing import TYPE_CHECKING
import os
import math
import natsort
import itertools
import numpy as np
import matplotlib
import matplotlib.patheffects
import matplotlib.patches
import matplotlib.cm
import matplotlib.lines
import matplotlib.ticker
import matplotlib.transforms
from matplotlib import pyplot as plt
import enb
from enb._misc import CircularList
from enb.config import options

if TYPE_CHECKING:
    from typing import TypeAlias
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from typing import Any
    from matplotlib.artist import Artist
    from matplotlib.axes import Axes
    from matplotlib.figure import Figure
    from matplotlib.typing import ColorType, MarkerType
    from enb.tables.table import ColumnProperties
    from enb.analysis.draw import PlottableData
    _PdsByGroup: TypeAlias = Mapping[str, Sequence[PlottableData]]

matplotlib.use("Agg")

marker_cycle = CircularList(
    ["o", "X", "s", "*", "p", "P", "d", "H", "d", "<", ">", "+"])
color_cycle = CircularList([f"C{i}" for i in [0, 1, 2, 3, 6, 7, 9, 8, 5, 10]])
pattern_cycle = CircularList(["//", "\\\\", "OO", "**"])
#: Line styles given to the groups, in order, when vary_line_styles is True (lines told apart in grayscale prints)
line_style_cycle = CircularList(["-", "--", ":", "-.", (0, (5, 1, 1, 1, 1, 1)), (0, (8, 2)), (0, (1, 3)),
                                 (0, (4, 1, 1, 1, 1, 1, 1, 1))])
#: Marker values that mean "no marker": the marker cycle of combined groups does not replace them
NO_MARKER_NAMES = ("None", "", " ")


#: Rendering options that no longer exist, with the reason. Old code that sets them keeps working: they are ignored.
REMOVED_OPTIONS = {
    "global_y_label_margin": "the global y label is always placed just left of the widest tick label"}
_warned_removed_options = set()


def ignore_removed_options(options_dict: dict[str, object], owner: str = "plot options") -> None:
    """Remove from options_dict (in place) the options listed in REMOVED_OPTIONS, warning once per option
    that they are ignored. Any other unknown option raises the TypeError that Python would raise.
    """
    for name in [k for k in options_dict if k in REMOVED_OPTIONS]:
        del options_dict[name]
        if name not in _warned_removed_options:
            _warned_removed_options.add(name)
            enb.logger.warn(f"The {name} option no longer exists and is ignored ({REMOVED_OPTIONS[name]}). "
                            f"You can remove it from your {owner}.")
    if options_dict:
        raise TypeError(f"Unknown rendering options: {sorted(options_dict)}")


def render_plds_by_group(pds_by_group_name: _PdsByGroup, output_plot_path: str, column_properties: ColumnProperties,
                         global_x_label: str | None, global_y_label: str | None,
                         # General figure configuration
                         combine_groups: bool = False, color_by_group_name: Mapping[str, ColorType] | None = None,
                         group_name_order: Sequence[str] | None = None,
                         fig_width: float | None = None, fig_height: float | None = None,
                         legend_column_count: int | None = None,
                         force_monochrome_group: bool = True,
                         vary_line_styles: bool = False,
                         # Axis configuration
                         show_grid: bool | None = None, show_subgrid: bool | None = None,
                         grid_alpha: float = 0.6, subgrid_alpha: float = 0.5,
                         semilog_y: bool | None = None, semilog_y_base: float = 10,
                         semilog_y_min_bound: float = 1e-10,
                         group_row_margin: float | None = None,
                         # Axis limits
                         x_min: float | None = None, x_max: float | None = None,
                         horizontal_margin: float | None = None, vertical_margin: float | None = None,
                         y_min: float | None = None, y_max: float | None = None,
                         # Optional axis labeling
                         y_labels_by_group_name: Mapping[str, str] | None = None,
                         # Ticks
                         tick_direction: str = "in",
                         x_tick_list: Sequence | None = None, x_tick_label_list: Sequence | None = None,
                         x_tick_label_angle: float | None = 0,
                         y_tick_list: Sequence | None = None, y_tick_label_list: Sequence | None = None,
                         left_y_label: bool = False,
                         # Additional plottable data
                         extra_plds: Iterable[PlottableData] = tuple(),
                         # A function called with each of the matplotlib axes (the subplots) once they are drawn
                         modify_axes: Callable[[Axes], object] | None = None,
                         # Groups defined by several columns (see below)
                         marker_by_group_name: Mapping[str, MarkerType] | None = None,
                         grouped_legend: Mapping[str, Any] | None = None,
                         row_clusters: Iterable[tuple[str, float]] | None = None,
                         # Plot title
                         plot_title: str | None = None, title_y: float | None = None,
                         # Legend
                         show_legend: bool = True,
                         legend_position: str | None = None,
                         # Matplotlib styles
                         style_list: Sequence[str] | None = ("default",),
                         # Output files. None keeps the historical behavior: the file at
                         # output_plot_path and, if it is a .pdf, a 300 dpi transparent PNG next to it.
                         output_formats: Iterable[str] | None = None, png_dpi: int = 300,
                         deterministic_output: bool = False,
                         **removed_options) -> None:
    """Render lists of draw.PlottableData instances indexed by group
    name. Each group is rendered in a row (subplot), with a shared X axis.
    Groups can also be combined into a single row (subplot), i.e., rending
    all plottable data into that single subplot.

    When applicable, None values are substituted by default values given
    enb.config.options (guaranteed to be updated thanks to the
    @enb.parallel.parallel decorator) and the current context.

    Mandatory parameters:

    :param pds_by_group_name: dictionary of lists of PlottableData instances
    :param output_plot_path: path to the file to be created with the plot
    :param column_properties: ColumnProperties instance for the column being plotted
    :param global_x_label: x-axis label shared by all subplots (there can be
       just one subplot)
    :param global_y_label: y-axis label shared by all subplots (there can be
      just one subplot)

    General figure configuration. If None, most of these values are retrieved
    from the [enb.analysis.Analyzer] section of `*.ini` files.

    :param combine_groups: if False, each group is plotted in a different
      row. If True, all groups share the same subplot (and no group name is
      displayed).
    :param color_by_group_name: if not None, a dictionary of pyplot colors
      for the groups, indexed with the same keys as `pds_by_group_name`.
    :param group_name_order: if not None, it contains the order in which
      groups are displayed. If None, alphabetical, case-insensitive order is
      applied.
    :param fig_width: figure width. The larger the figure size, the smaller
      the text will look.
    :param fig_height: figure height. The larger the figure size, the smaller
      the text will look.
    :param legend_column_count: when the legend is shown, use this many columns.
    :param force_monochrome_group: if True, all plottable data with non-None
      color in each group is set to the same color, defined by color_cycle.
    :param vary_line_styles: if True and the groups are combined, the lines (LineData) and steps (StepData) of
      each group get their own line style from line_style_cycle (solid, dashed, dotted...), in addition to their
      color and marker, so that they can be told apart in grayscale prints. Styles given explicitly in the
      extra_kwargs of a plottable data (`linestyle`, `ls`) are kept.

    Axis configuration:

    :param show_grid: if True, or if None and options.show_grid, grid is
      displayed aligned with the major axes.
    :param show_subgrid: if True, or if None and options.show_subgrid, grid is
      displayed aligned with the minor axes.
    :param grid_alpha: transparency (between 0 and 1) of the main grid, if displayed.
    :param subgrid_alpha: transparency (between 0 and 1) of the subgrid, if displayed.
    :param semilog_y: if True, a logarithmic scale is used in the Y axis.
    :param semilog_y_base: if semilog_y is True, the logarithm base employed.
    :param semilog_y_min_bound: if semilog_y is True, make y_min the maximum
      of y_min and this value.
    :param group_row_margin: if provided, this margin is applied between rows
      of groups

    Axis limits:

    :param x_min: if not None, force plots to have this value as left end.
    :param x_max: if not None, force plots to have this value as right end.
    :param horizontal_margin: Horizontal margin to be added to the figures,
      expressed as a fraction of the horizontal dynamic range.
    :param vertical_margin: Vertical margin to be added to the figures,
      expressed as a fraction of the horizontal dynamic range.
    :param y_min: if not None, force plots to have this value as bottom end.
    :param y_max: if not None, force plots to have this value as top end.

    Optional axis labeling:

    :param y_labels_by_group_name: if not None, a dictionary of labels for
      the groups, indexed with the same keys as pds_by_group_name.
    :param tick_direction: direction of the ticks in the plot. Can be "in", "out" or "inout".
    :param x_tick_list: if not None, these ticks will be displayed in the x
      axis.
    :param x_tick_label_list: if not None, these labels will be displayed in
      the x axis. Only used when x_tick_list is not None.
    :param x_tick_label_angle: when label ticks are specified, they will be
      rotated to this angle
    :param y_tick_list: if not None, these ticks will be displayed in the y
      axis.
    :param y_tick_label_list: if not None, these labels will be displayed in
      the y axis. Only used when y_tick_list is not None.
    :param left_y_label: if True, the group label is shown to the left
      instead of to the right

    Additional plottable data:

    :param modify_axes: if not None, a callable that is called with every matplotlib axes of the figure (one per
      group, or the only one if the groups are combined) after everything was drawn and just before saving it, so
      that it can add whatever matplotlib allows (annotations, lines, text). Its figure is `axes.figure`.
    :param extra_plds: an iterable of additional PlottableData instances to
      be rendered in all subplots.

    Groups defined by several columns (set by the analyzers when `group_by` has several columns):

    :param marker_by_group_name: if not None, a dictionary of markers for the groups of the combined subplot (instead
      of one marker of the marker cycle per group).
    :param grouped_legend: if not None, a dict that replaces the legend of the groups with one that shows two levels
      separately: `colors` (label -> color), optionally `markers` (label -> marker) and the legend titles
      `color_title` and `marker_title`; `color_style` "patch" draws the colors as patches (bars).
    :param row_clusters: if not None, a list of (text, y position) pairs: each text is drawn, rotated, to the left
      of the y tick labels and centered on the y position (the label of a cluster of rows).

    Global title:

    :param plot_title: title to be displayed.
    :param title_y: y position of the title, when displayed. An attempt is made to
      automatically situate it without overlapping with the axes or the legend.
    :param show_legend: if True, legends are added to the plot when one or more
      PlottableData instances contain a label
    :param legend_position: position of the legend (if shown). It can be
      "title" to display it above the plot, or any matplotlib-recognized
      argument to the loc argument of legend().

    Matplotlib styles:

    :param style_list: list of valid style arguments recognized by
      `matplotlib.use`. Each element can be any of matplotlib's default styles
      or a path to a valid matplotlibrc. Styles are applied from left to right,
      overwriting definitions without warning. By default, matplotlib's
      "default" mode is applied.

    Output files:

    :param output_formats: if None, the figure is saved at output_plot_path and, when that is a PDF,
      also as a PNG. Otherwise, an iterable of extensions (e.g., ("pdf",) or ("pdf", "png", "svg")): one file
      with the stem of output_plot_path is saved for each of them.
    :param png_dpi: resolution of the PNG file, when one is saved.
    :param deterministic_output: if True, no creation date is written into the PDF, so that
      equal input produces byte-identical files.
    """
    # pylint: disable=too-many-arguments,too-many-locals
    ignore_removed_options(removed_options)
    with (enb.logger.debug_context(
            f"Rendering {len(pds_by_group_name)} plottable data groups "
            f"to {output_plot_path}",
            sep="...\n", msg_after=f"Done rendering into {output_plot_path}")):
        if len(pds_by_group_name) < 1:
            enb.logger.warn(
                "Warning: trying to render an empty pds_by_group_name dict. "
                f"output_plot_path={output_plot_path}, "
                f"column_properties={column_properties}. "
                f"No analysis is performed.")
            return

        # Render all gathered data with the selected configuration
        with plt.style.context([]):
            _apply_styles(style_list=style_list)
            show_grid, show_subgrid = _style_grid_defaults(style_list, show_grid, show_subgrid)

            if _has_xyz_data(pds_by_group_name):
                # Surfaces and contours: z over (x, y), in a figure of their own
                _render_xyz_figure(
                    pds_by_group_name, output_plot_path, global_x_label, global_y_label,
                    combine_groups=combine_groups, color_by_group_name=color_by_group_name,
                    group_name_order=group_name_order, fig_width=fig_width, fig_height=fig_height,
                    legend_column_count=legend_column_count, x_min=x_min, x_max=x_max, y_min=y_min, y_max=y_max,
                    horizontal_margin=horizontal_margin, vertical_margin=vertical_margin, show_grid=show_grid,
                    grid_alpha=grid_alpha, tick_direction=tick_direction, x_tick_list=x_tick_list,
                    x_tick_label_list=x_tick_label_list, y_tick_list=y_tick_list,
                    y_tick_label_list=y_tick_label_list, extra_plds=extra_plds, modify_axes=modify_axes,
                    y_labels_by_group_name=y_labels_by_group_name, plot_title=plot_title, title_y=title_y,
                    show_legend=show_legend, legend_position=legend_position, output_formats=output_formats,
                    png_dpi=png_dpi, deterministic_output=deterministic_output)
                return

            _update_legend_count(
                legend_column_count=legend_column_count,
                pds_by_group_name=pds_by_group_name)

            sorted_group_names = _get_sorted_group_names(
                group_name_order=group_name_order,
                pds_by_group_name=pds_by_group_name)

            groupname_axis_tuples = _get_groupname_axis_tuples(
                combine_groups=combine_groups,
                fig_height=fig_height,
                fig_width=fig_width,
                sorted_group_names=sorted_group_names)

            _combine_groups(
                combine_groups=combine_groups,
                vary_line_styles=vary_line_styles,
                legend_position=legend_position,
                pds_by_group_name=pds_by_group_name,
                show_legend=show_legend and grouped_legend is None,
                sorted_group_names=[t[0] for t in groupname_axis_tuples],
                y_labels_by_group_name=y_labels_by_group_name,
                marker_by_group_name=marker_by_group_name)

            _render_plottable_data(
                color_by_group_name=color_by_group_name,
                combine_groups=combine_groups,
                extra_plds=extra_plds,
                force_monochrome_group=force_monochrome_group,
                groupname_axis_tuples=groupname_axis_tuples,
                output_plot_path=output_plot_path,
                pds_by_group_name=pds_by_group_name)

            _update_axes(
                column_properties=column_properties,
                combine_groups=combine_groups,
                global_x_label=global_x_label,
                global_y_label=global_y_label,
                groupname_axis_tuples=groupname_axis_tuples,
                horizontal_margin=horizontal_margin,
                left_y_label=left_y_label, semilog_y=semilog_y,
                semilog_y_base=semilog_y_base, show_grid=show_grid,
                show_subgrid=show_subgrid,
                sorted_group_names=[t[0] for t in groupname_axis_tuples],
                vertical_margin=vertical_margin, x_max=x_max, x_min=x_min,
                tick_direction=tick_direction,
                x_tick_label_angle=x_tick_label_angle,
                x_tick_label_list=x_tick_label_list, x_tick_list=x_tick_list,
                y_labels_by_group_name=y_labels_by_group_name, y_max=y_max, y_min=y_min,
                y_tick_label_list=y_tick_label_list, y_tick_list=y_tick_list,
                group_row_margin=group_row_margin, pds_by_group_name=pds_by_group_name,
                semilog_y_min_bound=semilog_y_min_bound,
                grid_alpha=grid_alpha, subgrid_alpha=subgrid_alpha)

            if grouped_legend is not None and show_legend:
                _draw_grouped_legend(groupname_axis_tuples[0][1], grouped_legend)
            if row_clusters:
                _draw_row_clusters(groupname_axis_tuples[0][1], row_clusters)

            # Draw title at the right height of the first axis so that tight_layout works well
            # and the legend does not (typically) overlap.
            if title_y is None and show_legend and legend_position == "title" and any(
                    pd.label is not None for pd in itertools.chain(*pds_by_group_name.values())):
                title_y = 1.1
            _set_title(
                plot_title=plot_title,
                axis=groupname_axis_tuples[0][1],
                title_y=title_y)

            if modify_axes is not None:
                # Once per axes: when the groups are combined, they all share the same one
                modified = []
                for _, group_axes in groupname_axis_tuples:
                    if not any(group_axes is axes for axes in modified):
                        modified.append(group_axes)
                        modify_axes(group_axes)

            _save_figure(output_plot_path, output_formats=output_formats, png_dpi=png_dpi,
                         deterministic_output=deterministic_output)

            plt.close()


def _has_xyz_data(pds_by_group_name: _PdsByGroup) -> bool:
    """Private to render_plds_by_group. True if any group has plottable data that draws a z over (x, y) (surfaces and
    contours), which the figure of :func:`_render_xyz_figure` is made for."""
    return any(isinstance(pld, enb.analysis.draw.PlottableDataXYZ)
               for plds in pds_by_group_name.values() for pld in plds)


def _xyz_legend_handles(names: Sequence[str], plds_by_name: _PdsByGroup, colors: Mapping[str, ColorType],
                        labels: Mapping[str, str] | None) -> list[Artist]:
    """Private to render_plds_by_group. One legend entry (a proxy artist, since surfaces cannot be in a legend) per
    group of the combined axes."""
    handles = []
    for name in names:
        pld = next(p for p in plds_by_name[name] if isinstance(p, enb.analysis.draw.PlottableDataXYZ))
        color = colors[name]
        label = labels.get(name, name) if labels else name
        if isinstance(pld, enb.analysis.draw.SurfaceData) and pld.kind == "surface":
            handles.append(matplotlib.patches.Patch(facecolor=color, alpha=pld.alpha, label=label))
        elif isinstance(pld, enb.analysis.draw.SurfaceData) and pld.kind == "scatter":
            handles.append(matplotlib.lines.Line2D([], [], color=color, marker="o", linestyle="none", label=label))
        else:
            handles.append(matplotlib.lines.Line2D([], [], color=color, linewidth=pld.line_width + 0.5, label=label))
    return handles


def _render_xyz_figure(pds_by_group_name: _PdsByGroup, output_plot_path: str, global_x_label: str | None,
                       global_y_label: str | None, combine_groups: bool = True,
                       color_by_group_name: Mapping[str, ColorType] | None = None,
                       group_name_order: Sequence[str] | None = None, fig_width: float | None = None,
                       fig_height: float | None = None, legend_column_count: int | None = None,
                       x_min: float | None = None, x_max: float | None = None, y_min: float | None = None,
                       y_max: float | None = None, horizontal_margin: float | None = None,
                       vertical_margin: float | None = None, show_grid: bool | None = None, grid_alpha: float = 0.6,
                       tick_direction: str = "in", x_tick_list: Sequence | None = None,
                       x_tick_label_list: Sequence | None = None, y_tick_list: Sequence | None = None,
                       y_tick_label_list: Sequence | None = None, extra_plds: Iterable[PlottableData] = tuple(),
                       modify_axes: Callable[[Axes], object] | None = None,
                       y_labels_by_group_name: Mapping[str, str] | None = None, plot_title: str | None = None,
                       title_y: float | None = None, show_legend: bool = True, legend_position: str | None = None,
                       output_formats: Iterable[str] | None = None, png_dpi: int = 300,
                       deterministic_output: bool = False) -> None:
    """Private to render_plds_by_group.
    Draw the figure of the groups whose plottable data are :class:`enb.analysis.draw.PlottableDataXYZ` (surfaces in 3D axes,
    contours in 2D axes). The groups share one axes (a legend tells them apart) when `combine_groups` is True and the
    data allow it, or else each group has its own panel, in a grid of at most 3 panels per row with shared limits and,
    where z is mapped to colors, a shared color bar. Filled contours cannot be overlaid: they always take a panel
    per group. The options of the usual figures that do not apply here (a logarithmic y axis, ticks of group rows...)
    are ignored.
    """
    # pylint: disable=too-many-arguments,too-many-locals,too-many-branches,too-many-statements
    names = [n for n in _get_sorted_group_names(group_name_order, pds_by_group_name)
             if any(isinstance(p, enb.analysis.draw.PlottableDataXYZ) for p in pds_by_group_name[n])]
    xyz = {n: [p for p in pds_by_group_name[n] if isinstance(p, enb.analysis.draw.PlottableDataXYZ)] for n in names}
    all_xyz = [p for n in names for p in xyz[n]]
    projection = "3d" if any(p.projection == "3d" for p in all_xyz) else None
    combined = (combine_groups or len(names) == 1) and not (
        len(names) > 1 and any(p.needs_own_panel for p in all_xyz))
    colors = _get_color_by_group_name(color_by_group_name, names)
    fig_width = enb.config.ini.get_key("enb.analysis.Analyzer", "fig_width") if fig_width is None else fig_width
    fig_height = enb.config.ini.get_key("enb.analysis.Analyzer", "fig_height") if fig_height is None else fig_height

    if combined:
        panel_count, columns = 1, 1
        fig = plt.figure(figsize=(fig_width, fig_height))
    else:
        panel_count = len(names)
        columns = min(panel_count, 3)
        rows = math.ceil(panel_count / columns)
        fig = plt.figure(figsize=(fig_width * columns * 0.8, fig_height * rows * 0.8), layout="constrained")
    panel_axes = [fig.add_subplot(math.ceil(panel_count / columns), columns, i + 1, projection=projection)
                  for i in range(panel_count)]
    axes_of = {name: panel_axes[0 if combined else i] for i, name in enumerate(names)}

    # Colors: z is mapped to colors when a group has the axes (or the panel) alone, unless the element says otherwise
    for pld in all_xyz:
        if pld.color is None:
            pld.color = colors[next(n for n in names if pld in xyz[n])]
        if isinstance(pld, enb.analysis.draw.SurfaceData) and pld.color_by_z is None:
            pld.color_by_z = len(names) == 1 or not combined

    def maps_z_to_colors(pld: enb.analysis.draw.PlottableDataXYZ) -> bool:
        if isinstance(pld, enb.analysis.draw.SurfaceData):
            return bool(pld.color_by_z) and pld.kind != "wireframe"
        return bool(pld.filled)

    shared_colorbar = not combined and any(maps_z_to_colors(p) for p in all_xyz)
    if shared_colorbar:
        # The same color scale in every panel, and one color bar for all
        low = min(p.z_range()[0] for p in all_xyz)
        high = max(p.z_range()[1] for p in all_xyz)
        for pld in all_xyz:
            pld.vmin, pld.vmax = low, high
            pld.show_colorbar = False

    for name in names:
        for pld in xyz[name]:
            try:
                pld.render(axes=axes_of[name])
            except Exception as ex:
                raise Exception(f"Error rendering {pld} -- {name} -- {output_plot_path}:\n{repr(ex)}") from ex
        if not combined:
            axes_of[name].set_title((y_labels_by_group_name or {}).get(name, name), fontsize="medium")
    for axes in panel_axes:
        for pld in extra_plds:
            pld.render(axes=axes)

    # Axis limits, labels and ticks, the same in every panel
    def limits(values_by_pld: list[np.ndarray], low: float | None, high: float | None,
               margin: float | None) -> tuple[float, float] | None:
        values = np.concatenate([v[np.isfinite(v)] for v in values_by_pld]) if values_by_pld else np.array([])
        if len(values) == 0:
            return None
        low = float(values.min()) if low is None else low
        high = float(values.max()) if high is None else high
        margin = margin if margin is not None else enb.config.ini.get_key("enb.analysis.Analyzer", "horizontal_margin")
        return low - float(margin or 0) * (high - low), high + float(margin or 0) * (high - low)

    x_limits = limits([p.x_values for p in all_xyz], x_min, x_max, horizontal_margin)
    y_limits = limits([p.y_values for p in all_xyz], y_min, y_max,
                      vertical_margin if vertical_margin is not None else horizontal_margin)
    show_grid = show_grid if show_grid is not None else enb.config.ini.get_key("enb.analysis.Analyzer", "show_grid")
    for axes in panel_axes:
        if x_limits is not None and x_limits[0] != x_limits[1]:
            axes.set_xlim(*x_limits)
        if y_limits is not None and y_limits[0] != y_limits[1]:
            axes.set_ylim(*y_limits)
        if x_tick_list is not None:
            axes.set_xticks(x_tick_list, x_tick_label_list)
        if y_tick_list is not None:
            axes.set_yticks(y_tick_list, y_tick_label_list)
        if global_x_label:
            axes.set_xlabel(global_x_label)
        if global_y_label:
            axes.set_ylabel(global_y_label)
        if projection is None:
            axes.tick_params(which="both", direction=tick_direction)
            axes.minorticks_on()
            if show_grid:
                axes.grid(which="major", axis="both", alpha=grid_alpha)

    if shared_colorbar:
        first = all_xyz[0]
        fig.colorbar(matplotlib.cm.ScalarMappable(norm=first.norm(), cmap=first.colormap()), ax=panel_axes,
                     label=first.z_label, shrink=0.8)

    # One legend for the groups that share the axes
    if show_legend and combined and len(names) > 1:
        handles = _xyz_legend_handles(names, xyz, colors, y_labels_by_group_name)
        columns_count = legend_column_count if legend_column_count else 1
        if projection == "3d":
            legend = panel_axes[0].legend(handles=handles, loc="upper left" if legend_position in (None, "title")
                                          else legend_position, ncol=columns_count, edgecolor=(0, 0, 0, 0.2))
        elif legend_position in (None, "title"):
            legend = panel_axes[0].legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 1),
                                          ncol=columns_count, edgecolor=(0, 0, 0, 0.2))
        else:
            legend = panel_axes[0].legend(handles=handles, loc=legend_position, ncol=columns_count,
                                          edgecolor=(0, 0, 0, 0.2))
        legend.get_frame().set_alpha(1 if legend_position not in (None, "title") or projection == "3d" else None)

    if combined:
        _set_title(plot_title=plot_title, axis=panel_axes[0], title_y=title_y)
    else:
        plot_title = plot_title if plot_title is not None else enb.config.ini.get_key(
            "enb.analysis.Analyzer", "plot_title")
        if plot_title:
            fig.suptitle(plot_title)
    if modify_axes is not None:
        for axes in panel_axes:
            modify_axes(axes)
    _save_figure(output_plot_path, output_formats=output_formats, png_dpi=png_dpi,
                 deterministic_output=deterministic_output)
    plt.close(fig)


def panel_letter(index: int) -> str:
    """Lowercase letter of the panel with that (zero-based) index: a, b, ..., z, aa, ab, ..."""
    letters = ""
    index += 1
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("a") + remainder) + letters
    return letters


def panel_title(panel_labels: bool | str | Callable[[Any], object] | None, index: int, value: object,
                facet_column: str | None) -> str | None:
    """The title of a panel, or None if panel_labels asks for none.

    :param panel_labels: True for "(a) column = value", a format string with the fields `letter`, `index` (from 1),
      `value` and `column` (e.g. "({letter}) {value}"), a function value -> title, or False/None for no title.
    """
    if panel_labels is None or panel_labels is False:
        return None
    if callable(panel_labels):
        return str(panel_labels(value))
    if panel_labels is True:
        panel_labels = "({letter}) {column} = {value}" if facet_column else "({letter}) {value}"
    return str(panel_labels).format(letter=panel_letter(index), index=index + 1, value=value, column=facet_column)


def render_plds_by_panel(pds_by_panel: Mapping[Any, _PdsByGroup], output_plot_path: str,
                         column_properties: ColumnProperties, global_x_label: str | None, global_y_label: str | None,
                         facet_column: str | None = None, panel_limits: Mapping[Any, Mapping[str, float]] | None = None,
                         facet_columns: int | None = None, share_x: bool = True, share_y: bool = True,
                         panel_labels: bool | str | Callable[[Any], object] | None = True,
                         facet_legend: str | None = "shared", vary_line_styles: bool = False,
                         # General figure configuration
                         color_by_group_name: Mapping[str, ColorType] | None = None,
                         group_name_order: Sequence[str] | None = None,
                         fig_width: float | None = None, fig_height: float | None = None,
                         legend_column_count: int | None = None,
                         force_monochrome_group: bool = True,
                         # Axis configuration
                         show_grid: bool | None = None, show_subgrid: bool | None = None, grid_alpha: float = 0.6,
                         subgrid_alpha: float = 0.5,
                         semilog_y: bool | None = None, semilog_y_base: float = 10, semilog_y_min_bound: float = 1e-10,
                         # Axis limits
                         x_min: float | None = None, x_max: float | None = None, horizontal_margin: float | None = None,
                         vertical_margin: float | None = None,
                         y_min: float | None = None, y_max: float | None = None,
                         # Labels and ticks
                         y_labels_by_group_name: Mapping[str, str] | None = None, tick_direction: str = "in",
                         x_tick_list: Sequence | None = None, x_tick_label_list: Sequence | None = None,
                         x_tick_label_angle: float | None = 0,
                         y_tick_list: Sequence | None = None, y_tick_label_list: Sequence | None = None,
                         extra_plds: Iterable[PlottableData] = tuple(),
                         modify_axes: Callable[[Axes], object] | None = None,
                         plot_title: str | None = None, show_legend: bool = True, legend_position: str | None = None,
                         style_list: Sequence[str] | None = ("default",),
                         output_formats: Iterable[str] | None = None, png_dpi: int = 300,
                         deterministic_output: bool = False,
                         # Accepted so that the options of a PlotConfig can be passed as they are (see below)
                         combine_groups: bool = True, group_row_margin: float | None = None, left_y_label: bool = False,
                         title_y: float | None = None,
                         marker_by_group_name: Mapping[str, MarkerType] | None = None,
                         grouped_legend: Mapping[str, Any] | None = None,
                         row_clusters: Iterable[tuple[str, float]] | None = None,
                         **removed_options) -> None:
    """Render a grid of panels ("facets", or small multiples): each panel is one subplot with the groups that
    `pds_by_panel` holds for it, all drawn in the same axes (as `combine_groups=True` does in
    :func:`render_plds_by_group`). The groups have the same color and marker in every panel, the panels share their
    axes, and there is one legend above all of them.

    The arguments not described here are those of :func:`render_plds_by_group`, with the same meaning in each
    panel. `combine_groups`, `group_row_margin`, `left_y_label`, `title_y`, `marker_by_group_name`, `grouped_legend` and
    `row_clusters` are accepted and ignored.

    :param pds_by_panel: dict panel value -> dict group name -> list of PlottableData instances. The panels are
      drawn in the order of the dictionary, row by row.
    :param facet_column: name of the column that defines the panels (used in the panel titles).
    :param panel_limits: optional dict panel value -> dict with some of the keys x_min, x_max, y_min and y_max,
      that replace the arguments of those names for that panel (the analyzers use it to share limits).
    :param facet_columns: number of panels per row. If None, the smaller of the number of panels and 3.
    :param share_x: if True, all panels have the same x axis (limits, and tick labels only in the bottom panels).
    :param share_y: if True, all panels have the same y axis (limits, and tick labels only in the first column).
      The extrema are found over all the panels when the limits are not given.
    :param panel_labels: panel titles: True for "(a) column = value", a format string with the fields `letter`,
      `index` (from 1), `value` and `column` (e.g. "({letter}) {value}"), a function value -> title, or
      False/None for none.
    :param facet_legend: "shared" for a single legend above the panels (built from the unique series, and placed with
      `legend_position` if that is not "title"), "each" for a legend in each panel (inside it, since the title is
      above), or None for no legend. `show_legend=False` also hides it.
    :param fig_width: figure width, in inches (default: the `fig_width` of the ini files).
    :param fig_height: figure height. By default it grows with the number of rows.
    :param modify_axes: called once with the axes of each panel.
    """
    # pylint: disable=too-many-arguments,too-many-locals,too-many-statements,too-many-branches,unused-argument
    ignore_removed_options(removed_options)
    panels = list(pds_by_panel.items())
    panel_limits = panel_limits or {}
    group_names = {}
    for _, panel_pds in panels:
        group_names.update({name: None for name in panel_pds})
    if not panels or not group_names:
        enb.logger.warn("Trying to render facets without any data. "
                        f"output_plot_path={output_plot_path}. No plot is made.")
        return
    with enb.logger.debug_context(f"Rendering {len(panels)} panels to {output_plot_path}",
                                  sep="...\n", msg_after=f"Done rendering into {output_plot_path}"):
        with plt.style.context([]):
            _apply_styles(style_list=style_list)
            show_grid, show_subgrid = _style_grid_defaults(style_list, show_grid, show_subgrid)
            sorted_group_names = _get_sorted_group_names(group_name_order=group_name_order,
                                                         pds_by_group_name=group_names)
            ncols = min(facet_columns if facet_columns else 3, len(panels))
            nrows = math.ceil(len(panels) / ncols)
            fig_width = enb.config.ini.get_key(section="enb.analysis.Analyzer", name="fig_width") \
                if fig_width is None else fig_width
            if fig_height is None:
                # Square-ish panels (3/4 as tall as wide), plus room for the legend and the labels
                fig_height = nrows * 0.75 * fig_width / ncols + 0.6
            fig, axes = plt.subplots(nrows, ncols, sharex=bool(share_x), sharey=bool(share_y), squeeze=False,
                                     figsize=(fig_width, fig_height), layout="constrained")
            show_legend = bool(show_legend) and facet_legend in ("shared", "each")
            shared_legend = show_legend and facet_legend == "shared"
            if show_legend and facet_legend == "each" and legend_position in (None, "title"):
                legend_position = "best"
            legend_labels = {}
            panel_axes = []
            show_grid = show_grid if show_grid is not None \
                else enb.config.ini.get_key("enb.analysis.Analyzer", "show_grid")
            show_subgrid = show_subgrid if show_subgrid is not None \
                else enb.config.ini.get_key("enb.analysis.Analyzer", "show_subgrid")
            y_labels_by_group_name = y_labels_by_group_name or {}
            if share_x or share_y:
                everything = {(index, name): plds for index, (_, panel_pds) in enumerate(panels)
                              for name, plds in panel_pds.items()}
            if show_legend and not shared_legend and legend_column_count is None:
                legend_column_count = enb.config.ini.get_key("enb.analysis.Analyzer", "legend_column_count")
            colors = _get_color_by_group_name(color_by_group_name, sorted_group_names)

            for index, (value, panel_pds) in enumerate(panels):
                axis = axes[index // ncols][index % ncols]
                panel_axes.append(axis)
                panel_pds = {name: panel_pds.get(name, []) for name in sorted_group_names}
                _combine_groups(combine_groups=True, legend_position=legend_position, pds_by_group_name=panel_pds,
                                show_legend=show_legend, sorted_group_names=sorted_group_names,
                                y_labels_by_group_name=y_labels_by_group_name, vary_line_styles=vary_line_styles)
                for name, plds in panel_pds.items():
                    for pld in plds:
                        if shared_legend:
                            # The legend is made once for the figure (below)
                            legend_labels.setdefault(name, pld.label)
                            pld.legend_column_count = 0
                        elif legend_column_count:
                            pld.legend_column_count = legend_column_count
                axis_tuples = [(name, axis) for name in sorted_group_names]
                _render_plottable_data(
                    color_by_group_name=colors, combine_groups=True, extra_plds=extra_plds,
                    force_monochrome_group=force_monochrome_group, groupname_axis_tuples=axis_tuples,
                    output_plot_path=output_plot_path, pds_by_group_name=panel_pds)
                limits = dict(x_min=x_min, x_max=x_max, y_min=y_min, y_max=y_max)
                limits.update(panel_limits.get(value, {}))
                panel_y_min, panel_y_max = _get_y_lims(
                    column_properties=column_properties, semilog_y=semilog_y,
                    semilog_y_min_bound=semilog_y_min_bound, y_max=limits["y_max"], y_min=limits["y_min"])
                global_x_max, global_x_min, global_y_max, global_y_min = _get_global_extrema(
                    column_properties=column_properties,
                    pds_by_group_name=everything if (share_x or share_y) else panel_pds)
                panel_semilog_y = _update_ticks_and_grid(
                    column_properties=column_properties, combine_groups=True, global_x_max=global_x_max,
                    groupname_axis_tuples=axis_tuples, left_y_label=False, semilog_y=semilog_y,
                    semilog_y_base=semilog_y_base, show_grid=show_grid, show_subgrid=show_subgrid,
                    sorted_group_names=sorted_group_names, tick_direction=tick_direction,
                    x_tick_label_angle=x_tick_label_angle, x_tick_label_list=x_tick_label_list,
                    x_tick_list=x_tick_list, y_labels_by_group_name={}, y_max=panel_y_max, y_min=panel_y_min,
                    y_tick_label_list=y_tick_label_list, y_tick_list=y_tick_list, grid_alpha=grid_alpha,
                    subgrid_alpha=subgrid_alpha)
                _update_axis_limits(
                    global_x_max=global_x_max, global_x_min=global_x_min, global_y_max=global_y_max,
                    global_y_min=global_y_min, groupname_axis_tuples=axis_tuples,
                    horizontal_margin=horizontal_margin,
                    semilog_y=panel_semilog_y,
                    vertical_margin=vertical_margin, x_max=limits["x_max"], x_min=limits["x_min"],
                    y_max=panel_y_max, y_min=panel_y_min)
                title = panel_title(panel_labels, index, value, facet_column)
                if title is not None:
                    axis.set_title(title)

            # Unused cells of the grid, and the tick labels that the shared axes show only on their outer panels
            for index in range(len(panels), nrows * ncols):
                axes[index // ncols][index % ncols].remove()
            for index, axis in enumerate(panel_axes):
                row, column = divmod(index, ncols)
                if share_x:
                    axis.tick_params(axis="x", labelbottom=index + ncols >= len(panels))
                if share_y:
                    axis.tick_params(axis="y", labelleft=column == 0)
            if global_x_label:
                fig.supxlabel(global_x_label, fontsize=matplotlib.rcParams["axes.labelsize"])
            if global_y_label:
                fig.supylabel(global_y_label, fontsize=matplotlib.rcParams["axes.labelsize"])
            if plot_title:
                fig.suptitle(plot_title)
            if shared_legend:
                _shared_legend(fig, panel_axes, sorted_group_names, legend_labels, legend_position,
                               legend_column_count)
            if modify_axes is not None:
                for axis in panel_axes:
                    modify_axes(axis)
            _save_figure(output_plot_path, output_formats=output_formats, png_dpi=png_dpi,
                         deterministic_output=deterministic_output)
            plt.close(fig)


def _shared_legend(fig: Figure, panel_axes: list[Axes], sorted_group_names: Sequence[str],
                   legend_labels: Mapping[str, str | None], legend_position: str | None,
                   legend_column_count: int | None) -> None:
    """Private to render_plds_by_panel.
    Add to the figure one legend with an entry for each labeled group (taken from the first panel that draws it),
    in the order of the groups. It is placed above the panels unless legend_position is a matplotlib location.
    """
    handles_by_label = {}
    for axis in panel_axes:
        for handle, label in zip(*axis.get_legend_handles_labels()):
            handles_by_label.setdefault(label, handle)
    labels = [legend_labels[name] for name in sorted_group_names
              if legend_labels.get(name) is not None and legend_labels[name] in handles_by_label]
    labels = list(dict.fromkeys(labels))
    if not labels:
        return
    if not legend_column_count:
        # One row if it fits in up to 4 entries, else rows of the same length
        legend_column_count = math.ceil(len(labels) / math.ceil(len(labels) / 4))
    kwargs = dict(ncol=legend_column_count, edgecolor=(0, 0, 0, 0.2))
    if legend_position in (None, "title"):
        try:
            legend = fig.legend([handles_by_label[label] for label in labels], labels,
                                loc="outside upper center", **kwargs)
        except ValueError:
            legend = fig.legend([handles_by_label[label] for label in labels], labels,
                                loc="lower center", bbox_to_anchor=(0.5, 1), **kwargs)
    else:
        legend = fig.legend([handles_by_label[label] for label in labels], labels, loc=legend_position, **kwargs)
    legend.get_frame().set_alpha(None)
    legend.get_frame().set_facecolor((1, 1, 1, 0))


def _draw_grouped_legend(axes: Axes, grouped_legend: Mapping[str, Any]) -> None:
    """Private to render_plds_by_group.
    Add above the axes up to two legends, side by side: the colors (left) and the markers (right) of the levels
    of a group defined by several columns.
    """
    from matplotlib.lines import Line2D  # pylint: disable=import-outside-toplevel
    colors = grouped_legend.get("colors") or {}
    markers = grouped_legend.get("markers") or {}
    if colors:
        if grouped_legend.get("color_style") == "patch":
            handles = [matplotlib.patches.Patch(facecolor=color, alpha=0.6, edgecolor=color) for color in colors.values()]
        else:
            handles = [Line2D([], [], color=color, marker="o", linestyle="-", alpha=0.8) for color in colors.values()]
        # Alone, the legend is one row; next to that of the markers, one column
        columns = 1 if markers else (len(colors) if len(colors) <= 4 else math.ceil(len(colors) / 2))
        legend = axes.legend(handles, list(colors), title=grouped_legend.get("color_title"), loc="lower left",
                             bbox_to_anchor=(0, 1), frameon=False, borderaxespad=0.3, alignment="left", ncol=columns)
        if markers:
            axes.add_artist(legend)
    if markers:
        handles = [Line2D([], [], color="0.35", marker=marker, linestyle="") for marker in markers.values()]
        axes.legend(handles, list(markers), title=grouped_legend.get("marker_title"), loc="lower right",
                    bbox_to_anchor=(1, 1), frameon=False, borderaxespad=0.3, alignment="right")


def _draw_row_clusters(axes: Axes, row_clusters: Iterable[tuple[str, float]]) -> None:
    """Private to render_plds_by_group.
    Write the label of each cluster of rows (text, y position) rotated, just left of the y tick labels.
    """
    figure = axes.figure
    figure.draw_without_rendering()
    renderer = figure.canvas.get_renderer()
    boxes = [label.get_window_extent(renderer) for label in axes.yaxis.get_ticklabels()
             if label.get_visible() and label.get_text()]
    axes_box = axes.get_window_extent(renderer)
    left = min(box.x0 for box in boxes) if boxes else axes_box.x0
    pad = matplotlib.rcParams["axes.labelpad"] * figure.dpi / 72
    x_position = (left - pad - axes_box.x0) / axes_box.width
    transform = matplotlib.transforms.blended_transform_factory(axes.transAxes, axes.transData)
    for text, y_position in row_clusters:
        axes.text(x_position, y_position, text, transform=transform, rotation=90, ha="right", va="center",
                  clip_on=False)


def _get_color_by_group_name(color_by_group_name: Mapping[str, ColorType] | None,
                             sorted_group_names: Sequence[str]) -> Mapping[str, ColorType]:
    """Private to render_plds_by_group.
    Return a dictionary of colors assiged to each group.
    """
    if color_by_group_name is None:
        color_by_group_name = {}
        for i, group_name in enumerate(sorted_group_names):
            color_by_group_name[group_name] = color_cycle[
                i % len(color_cycle)]
    return color_by_group_name


def _update_legend_count(legend_column_count: int | None, pds_by_group_name: _PdsByGroup) -> int | None:
    """Private to render_plds_by_group.
    If None, update the legend_column_count using the ini
    configuration. Update the corresponding attribute
    of the PlottableData instances.
    """
    legend_column_count = legend_column_count \
        if legend_column_count is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer",
                                    "legend_column_count")
    if legend_column_count:
        for pds in pds_by_group_name.values():
            for pld in pds:
                pld.legend_column_count = legend_column_count
    return legend_column_count


def _get_y_lims(column_properties: ColumnProperties,
                semilog_y: bool | None,
                semilog_y_min_bound: float,
                y_max: float | None,
                y_min: float | None) -> tuple[float | None, float | None]:
    """Private to render_plds_by_group.
    :return: the y_max, y_min for the plot
    """
    y_min = column_properties.hist_min if y_min is None else y_min
    y_min = max(semilog_y_min_bound, y_min if y_min is not None else 0) \
        if ((column_properties is not None
             and column_properties.semilog_y)
            or semilog_y) \
        else y_min
    y_max = column_properties.hist_max if y_max is None else y_max
    return y_min, y_max


def _get_sorted_group_names(group_name_order: Sequence[str] | None,
                            pds_by_group_name: Mapping[str, object]) -> list[str]:
    """Private to render_plds_by_group.
    :return: a list of the plot's group names in the order to
      be displayed.
    """
    if group_name_order is None:
        # pylint: disable=no-member
        sorted_group_names = natsort.natsorted(pds_by_group_name.keys(),
                                               alg=natsort.IGNORECASE)
        if str(sorted_group_names[0]).lower() == enb.analysis.analyzers.base.Analyzer.global_group_name.lower():
            sorted_group_names = \
                sorted_group_names[1:] \
                + [str(n) for n in sorted_group_names[:1]]
    else:
        sorted_group_names = []
        for group_name in group_name_order:
            if group_name not in pds_by_group_name:
                enb.logger.warn(
                    f"Warning: {repr(group_name)} was provided in "
                    "group_name_order but is not one of the "
                    f"produced groups: "
                    f"{sorted(list(pds_by_group_name.keys()))}. "
                    f"Ignoring.")
            else:
                sorted_group_names.append(group_name)
        for group_name in pds_by_group_name.keys():
            if group_name not in sorted_group_names:
                if enb.logger.level_active(enb.logger.level_debug.name):
                    enb.logger.warn(
                        f"Warning: {repr(group_name)} was not provided in "
                        f"group_name_order but is one of the "
                        f"produced groups: "
                        f"{sorted(list(pds_by_group_name.keys()))}. "
                        f"Appending automatically.")
                sorted_group_names.append(group_name)
    return sorted_group_names


def _combine_groups(combine_groups: bool, legend_position: str | None, pds_by_group_name: _PdsByGroup,
                    show_legend: bool, sorted_group_names: Sequence[str],
                    y_labels_by_group_name: Mapping[str, str] | None,
                    marker_by_group_name: Mapping[str, MarkerType] | None = None,
                    vary_line_styles: bool = False) -> None:
    """Private to render_plds_by_group.
    If combine_groups is True, update the PlottableData instances
    so that they can be plotted in the same axes and the legend box
    is marked when requested.
    """
    # pylint: disable=too-many-arguments
    if combine_groups:
        for i, group_name in enumerate(sorted_group_names):
            if show_legend:
                if ((i == 0 and group_name.lower() != enb.analysis.analyzers.base.Analyzer.global_group_name.lower())
                        or len(sorted_group_names) > 1):
                    try:
                        pds_by_group_name[group_name][0].label = \
                            y_labels_by_group_name[group_name] \
                                if y_labels_by_group_name \
                                   and group_name in y_labels_by_group_name \
                                else group_name
                        pds_by_group_name[group_name][0].legend_position = \
                            legend_position
                    except IndexError:
                        # Ignore empty groups
                        continue
            for pld in pds_by_group_name[group_name]:
                if pld.marker not in NO_MARKER_NAMES:
                    pld.marker = marker_cycle[i] if not marker_by_group_name or group_name not in marker_by_group_name \
                        else marker_by_group_name[group_name]
                if vary_line_styles and isinstance(pld, (enb.analysis.draw.LineData, enb.analysis.draw.StepData)):
                    if pld.extra_kwargs is None:
                        pld.extra_kwargs = {}
                    if "linestyle" not in pld.extra_kwargs and "ls" not in pld.extra_kwargs:
                        pld.extra_kwargs["linestyle"] = line_style_cycle[i]


#: Styles meant for figures with a grid and a subgrid: name -> defaults of the rendering options
STYLES_WITH_GRID = ("ieee",)


def _style_grid_defaults(style_list: Sequence[str] | None, show_grid: bool | None,
                         show_subgrid: bool | None) -> tuple[bool | None, bool | None]:
    """The grid options not given (None) are True with a style of STYLES_WITH_GRID."""
    if any(os.path.basename(str(style)) in STYLES_WITH_GRID for style in (style_list or ())):
        return True if show_grid is None else show_grid, True if show_subgrid is None else show_subgrid
    return show_grid, show_subgrid


def _apply_styles(style_list: Sequence[str] | None) -> None:
    """Private to render_plds_by_group.
    Apply selected styles in the given order, based on a default
    context.
    """
    for style in (style_list if style_list is not None else []):
        if not style:
            enb.logger.debug(f"Ignoring empty style ({repr(style)}")
            continue
        if style.lower() == "default":
            continue
        if style in matplotlib.style.available or os.path.isfile(style):
            # Matplotlib style name or full path
            plt.style.use(style)
        elif os.path.isfile(
                os.path.join(enb.enb_installation_dir, "config",
                             "mpl_styles", os.path.basename(style))):
            # Path relative to enb's custom mpl_styles
            plt.style.use(
                os.path.join(enb.enb_installation_dir, "config",
                             "mpl_styles", os.path.basename(style)))
        elif style == "xkcd":
            _apply_xkcd_style()
        else:
            raise ValueError(f"Unrecognized style {repr(style)}.")


def _apply_xkcd_style() -> None:
    """Apply a xkcd-like style, based on that found in matplotlib, but with
    small modifications to improve visualzation.
    """
    plt.rcParams['font.family'] = ['Humor Sans', 'Comic Sans MS']
    plt.rcParams['font.size'] = 14.0
    plt.rcParams['path.sketch'] = (1, 100, 2)
    plt.rcParams['axes.linewidth'] = 1.5
    plt.rcParams['lines.linewidth'] = 2.0
    plt.rcParams['figure.facecolor'] = 'white'
    plt.rcParams['grid.linewidth'] = 0.0
    plt.rcParams['axes.unicode_minus'] = False
    plt.rcParams['xtick.major.size'] = 6
    plt.rcParams['xtick.minor.size'] = 3
    plt.rcParams['xtick.major.width'] = 2
    plt.rcParams['ytick.major.size'] = 6
    plt.rcParams['xtick.minor.size'] = 3
    plt.rcParams['ytick.major.width'] = 2


def _get_groupname_axis_tuples(combine_groups: bool, fig_height: float | None, fig_width: float | None,
                               sorted_group_names: Sequence[str]) -> list[tuple[str, Axes]]:
    """Private to render_plds_by_group.
    Return the list of axes in the order given by sorted_group_names. The
    axes are all part of the same figure, which has the specified dimensions.
    """
    # pylint: disable=too-many-arguments
    fig_width = enb.config.ini.get_key(
        section="enb.analysis.Analyzer", name="fig_width") \
        if fig_width is None else fig_width
    fig_height = enb.config.ini.get_key(
        section="enb.analysis.Analyzer", name="fig_height") \
        if fig_height is None else fig_height
    _, axis_list = plt.subplots(
        nrows=max(len(sorted_group_names),
                  1) if not combine_groups else 1,
        ncols=1, sharex=True, sharey=combine_groups,
        figsize=(fig_width,
                 max(3, 0.5 * len(sorted_group_names))
                 if fig_height is None else fig_height))
    if combine_groups:
        axis_list = [axis_list]
    elif len(sorted_group_names) == 1:
        axis_list = [axis_list]

    if combine_groups:
        assert len(axis_list) == 1
        groupname_axis_tuples = list(zip(
            sorted_group_names,
            axis_list * len(sorted_group_names)))
    else:
        groupname_axis_tuples = list(zip(
            sorted_group_names, axis_list))

    return groupname_axis_tuples


def _set_title(plot_title: str | None, axis: Axes, title_y: float | None = 1) -> None:
    """Private to render_plds_by_group.

    Set the plot's title.

    :param axis: axis whose title is set.
    :param title_y: y position of the title.
    """
    plot_title = plot_title if plot_title is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer", "plot_title")
    if plot_title:
        axis.set_title(plot_title, y=title_y)


def _get_global_extrema(column_properties: ColumnProperties, pds_by_group_name: _PdsByGroup) -> tuple:
    """Private to render_plds_by_group.
    Get the x and y extrema of the PlottableData2D instances in all groups.
    For numerical data, align to integer extrema if the maximum is above 1.
    """
    try:
        global_x_min = float("inf")
        global_x_max = float("-inf")
        global_y_min = float("inf")
        global_y_max = float("-inf")

        for pld in (plottable for pds in pds_by_group_name.values() for
                    plottable in pds):
            if not isinstance(pld, enb.analysis.draw.PlottableData2D):
                continue
            x_values = np.array(pld.x_values)
            if len(x_values) > 0:
                x_values = x_values[~np.isnan(x_values)]
            global_x_min = min(global_x_min, x_values.min() if len(
                x_values) > 0 else global_x_min)
            global_x_max = max(global_x_max, x_values.max() if len(
                x_values) > 0 else global_x_max)
            y_values = np.array(pld.y_values)
            if len(y_values) > 0:
                y_values = y_values[~np.isnan(y_values)]
            global_y_min = min(global_y_min, y_values.min() if len(
                y_values) > 0 else global_y_min)
            global_y_max = max(global_y_max, y_values.max() if len(
                y_values) > 0 else global_y_max)

        if float(global_x_max) - float(global_x_min) > 1:
            global_x_min = math.floor(global_x_min) if not math.isinf(
                global_x_min) else global_x_min
            global_x_max = math.ceil(global_x_max) if not math.isinf(
                global_x_max) else global_x_max

        if float(global_y_max) - float(global_y_min) > 1:
            global_y_min = math.floor(global_y_min) if not math.isinf(
                global_y_min) else global_y_min
            global_y_max = math.ceil(global_y_max) if not math.isinf(
                global_y_max) else global_y_max

        if column_properties:
            global_x_min = column_properties.plot_min \
                if column_properties.plot_min is not None else global_x_min
            global_x_max = column_properties.plot_max \
                if column_properties.plot_max is not None else global_x_max

        return global_x_max, global_x_min, global_y_max, global_y_min

    except TypeError:
        # Likely not numerical data - apply the min and max methods directly
        all_pds = tuple(itertools.chain(*itertools.chain(pds_by_group_name.values())))
        all_x_values = tuple(itertools.chain(pd.x_values for pd in all_pds))
        all_y_values = tuple(itertools.chain(pd.y_values for pd in all_pds))
        return max(all_x_values), min(all_x_values), max(all_y_values), min(all_y_values)


def _render_plottable_data(color_by_group_name: Mapping[str, ColorType] | None, combine_groups: bool,
                           extra_plds: Iterable[PlottableData], force_monochrome_group: bool,
                           groupname_axis_tuples: list[tuple[str, Axes]], output_plot_path: str,
                           pds_by_group_name: _PdsByGroup) -> None:
    """Private to render_plds_by_group.
    Call the render method of all plottable data and extra_plds.
    """
    # pylint: disable=too-many-arguments
    color_by_group_name = _get_color_by_group_name(
        color_by_group_name,
        [t[0] for t in groupname_axis_tuples])

    for i, (group_name, group_axes) in enumerate(groupname_axis_tuples):
        group_color = color_by_group_name[group_name]
        for pld in pds_by_group_name[group_name]:
            pld.x_label = None
            pld.y_label = None
            extra_kwargs = {}
            if force_monochrome_group:
                pld.color = group_color if pld.color is None else pld.color
            extra_kwargs.update(color=pld.color)
            try:
                pld.extra_kwargs.update(extra_kwargs)
            except AttributeError:
                pld.extra_kwargs = extra_kwargs
            try:
                pld.render(axes=group_axes)
            except Exception as ex:
                raise Exception(
                    f"Error rendering {pld} -- {group_name} "
                    f"-- {output_plot_path}:\n{repr(ex)}") from ex
        if not combine_groups or i == 0:
            for pld in extra_plds:
                pld.render(axes=group_axes)


def _update_axes(column_properties: ColumnProperties, combine_groups: bool, global_x_label: str | None,
                 global_y_label: str | None, groupname_axis_tuples: list[tuple[str, Axes]],
                 horizontal_margin: float | None, left_y_label: bool, semilog_y: bool | None, semilog_y_base: float,
                 show_grid: bool | None, show_subgrid: bool | None, sorted_group_names: Sequence[str],
                 vertical_margin: float | None, x_max: float | None, x_min: float | None, tick_direction: str,
                 x_tick_label_angle: float | None, x_tick_label_list: Sequence | None, x_tick_list: Sequence | None,
                 y_labels_by_group_name: Mapping[str, str] | None, y_max: float | None, y_min: float | None,
                 y_tick_label_list: Sequence | None, y_tick_list: Sequence | None, group_row_margin: float | None,
                 pds_by_group_name: _PdsByGroup, semilog_y_min_bound: float, grid_alpha: float,
                 subgrid_alpha: float) -> None:
    """Private to render_plds_by_group.
    Update everything about the axes after rendering all PlottableData
    instances.
    """
    # pylint: disable=too-many-arguments,too-many-locals
    y_min, y_max = _get_y_lims(
        column_properties=column_properties,
        semilog_y=semilog_y,
        semilog_y_min_bound=semilog_y_min_bound,
        y_max=y_max,
        y_min=y_min)

    global_x_max, global_x_min, global_y_max, global_y_min = _get_global_extrema(
        column_properties=column_properties,
        pds_by_group_name=pds_by_group_name)

    show_grid = show_grid if show_grid is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer", "show_grid")
    show_subgrid = show_subgrid if show_subgrid is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer", "show_subgrid")

    y_labels_by_group_name = {g: g for g in sorted_group_names} \
        if y_labels_by_group_name is None else y_labels_by_group_name

    semilog_y = _update_ticks_and_grid(
        column_properties=column_properties,
        combine_groups=combine_groups,
        global_x_max=global_x_max,
        groupname_axis_tuples=groupname_axis_tuples,
        left_y_label=left_y_label,
        semilog_y=semilog_y,
        semilog_y_base=semilog_y_base,
        show_grid=show_grid,
        show_subgrid=show_subgrid,
        sorted_group_names=sorted_group_names,
        tick_direction=tick_direction,
        x_tick_label_angle=x_tick_label_angle,
        x_tick_label_list=x_tick_label_list,
        x_tick_list=x_tick_list,
        y_labels_by_group_name=y_labels_by_group_name,
        y_max=y_max,
        y_min=y_min,
        y_tick_label_list=y_tick_label_list,
        y_tick_list=y_tick_list,
        grid_alpha=grid_alpha,
        subgrid_alpha=subgrid_alpha)

    _update_axis_limits(
        global_x_max=global_x_max,
        global_x_min=global_x_min,
        global_y_max=global_y_max,
        global_y_min=global_y_min,
        groupname_axis_tuples=groupname_axis_tuples,
        horizontal_margin=horizontal_margin,
        semilog_y=semilog_y,
        vertical_margin=vertical_margin,
        x_max=x_max,
        x_min=x_min,
        y_max=y_max,
        y_min=y_min)

    label_axes = _update_axis_labels(
        global_x_label=global_x_label,
        global_y_label=global_y_label,
        groupname_axis_tuples=groupname_axis_tuples)

    _adjust_subplot_position(
        group_row_margin=group_row_margin,
        pds_by_group_name=pds_by_group_name)

    if label_axes is not None:
        _place_global_y_label(label_axes, groupname_axis_tuples)


def _update_ticks_and_grid(column_properties: ColumnProperties, combine_groups: bool, global_x_max,
                           groupname_axis_tuples: list[tuple[str, Axes]], left_y_label: bool, semilog_y: bool | None,
                           semilog_y_base: float, show_grid: bool | None, show_subgrid: bool | None,
                           sorted_group_names: Sequence[str], tick_direction: str, x_tick_label_angle: float | None,
                           x_tick_label_list: Sequence | None, x_tick_list: Sequence | None,
                           y_labels_by_group_name: Mapping[str, str], y_max: float | None, y_min: float | None,
                           y_tick_label_list: Sequence | None, y_tick_list: Sequence | None, grid_alpha: float,
                           subgrid_alpha: float) -> bool | None:
    """Private to render_plds_by_group.
    Set the ticks, grid and subgrid of the plot.
    """
    # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
    for (group_name, group_axes) in groupname_axis_tuples:
        if y_min != y_max:
            group_axes.set_ylim(
                y_min if y_min is not None and not math.isinf(y_min)
                else None,
                y_max if y_max is not None and not math.isinf(y_max)
                else None)

        semilog_y = semilog_y or (
            column_properties.semilog_y
            if column_properties else False)

        if semilog_y:
            # A base given for the plot (not the default one) wins over that of the column
            base_y = column_properties.semilog_y_base \
                if column_properties is not None and semilog_y_base == 10 else semilog_y_base
            group_axes.semilogy(base=base_y)
            if combine_groups or len(sorted_group_names) <= 2:
                numticks = 11
            elif len(sorted_group_names) <= 5 \
                    and not column_properties.semilog_y:
                numticks = 6
            elif len(sorted_group_names) <= 10:
                numticks = 4
            else:
                numticks = 3
            group_axes.get_yaxis().set_major_locator(
                matplotlib.ticker.LogLocator(
                    base=base_y, numticks=numticks))
            group_axes.grid(True, "major", axis="y", alpha=0.2)
        else:
            group_axes.get_yaxis().set_major_locator(
                matplotlib.ticker.MaxNLocator(nbins="auto",
                                              integer=False))
            group_axes.get_yaxis().set_minor_locator(
                matplotlib.ticker.AutoMinorLocator())
        if not combine_groups:
            if not left_y_label:
                group_axes.get_yaxis().set_label_position("right")
            group_axes.set_ylabel(
                y_labels_by_group_name[group_name]
                if group_name in y_labels_by_group_name
                else enb.tables.table.clean_column_name(group_name),
                rotation=0 if not left_y_label else 90,
                ha="left" if not left_y_label else "center",
                va="center" if not left_y_label else "bottom")

        if column_properties \
                and column_properties.hist_label_dict is not None:
            x_tick_values = sorted(column_properties.hist_label_dict.keys())
            x_tick_label_list = [column_properties.hist_label_dict[x] for x
                                 in x_tick_values]

        subgrid_axis = None  # no minor ticks (and no subgrid) when both axes have custom tick labels
        plt.sca(group_axes)
        plt.xticks(x_tick_list, x_tick_label_list,
                   rotation=x_tick_label_angle)
        plt.yticks(y_tick_list, y_tick_label_list)
        if x_tick_label_list is None and y_tick_label_list is None:
            plt.minorticks_on()
            subgrid_axis = "both"
        elif x_tick_label_list is None:
            plt.minorticks_on()
            plt.tick_params(which="minor", left=False)
            subgrid_axis = "x"
        elif y_tick_label_list is None:
            plt.minorticks_on()
            plt.tick_params(which="minor", bottom=False)
            subgrid_axis = "y"

        plt.tick_params(which="both", direction=tick_direction)

        try:
            if global_x_max < 1e-2:
                x_tick_label_angle = 90 if x_tick_label_angle is None else x_tick_label_angle
        except TypeError:
            # Likely not numerical data - skip adjustments
            pass
        if show_grid:
            plt.grid(which="major", axis="both", alpha=grid_alpha)
        if show_subgrid and subgrid_axis is not None:
            plt.grid(which="minor", axis=subgrid_axis, alpha=subgrid_alpha)

    return semilog_y


def _update_axis_limits(global_x_max, global_x_min, global_y_max, global_y_min,
                        groupname_axis_tuples: list[tuple[str, Axes]], horizontal_margin: float | None,
                        semilog_y: bool | None, vertical_margin: float | None, x_max: float | None, x_min: float | None,
                        y_max: float | None, y_min: float | None) -> None:
    """Private to render_plds_by_group.
    Adjust the plot limits.
    """
    # pylint: disable=too-many-arguments,too-many-locals

    try:
        # Set the axis limits
        xlim = [global_x_min, global_x_max]
        ylim = [global_y_min, global_y_max]
        xlim[0] = xlim[0] if x_min is None else x_min
        xlim[1] = xlim[1] if x_max is None else x_max
        ylim[0] = ylim[0] if y_min is None else y_min
        ylim[1] = ylim[1] if y_max is None else y_max
        # Translate relative margin to absolute margin
        horizontal_margin = horizontal_margin \
            if horizontal_margin is not None \
            else enb.config.ini.get_key("enb.analysis.Analyzer", "horizontal_margin")
        vertical_margin = vertical_margin \
            if vertical_margin is not None \
            else enb.config.ini.get_key("enb.analysis.Analyzer", "vertical_margin")
        h_margin = horizontal_margin * (xlim[1] - xlim[0])
        v_margin = vertical_margin * (ylim[1] - ylim[0])
        xlim = [xlim[0] - h_margin, xlim[1] + h_margin]
        ylim = [ylim[0] - v_margin, ylim[1] + v_margin]
        # Apply changes to the figure
        if xlim[0] != xlim[1] and not math.isnan(
                xlim[0]) and not math.isnan(xlim[1]):
            plt.xlim(*xlim)
            current_axis = plt.gca()
            for group_axes in [t[1] for t in groupname_axis_tuples]:
                plt.sca(group_axes)
                plt.xlim(*xlim)
            plt.sca(current_axis)
        # pylint: disable=too-many-boolean-expressions
        if ylim[0] != ylim[1] \
                and not math.isnan(ylim[0]) \
                and not math.isnan(ylim[1]) \
                and (not semilog_y or (ylim[0] > 0 and ylim[1] > 0)):
            plt.ylim(*ylim)
            current_axis = plt.gca()
            for group_axes in [t[1] for t in groupname_axis_tuples]:
                plt.sca(group_axes)
                plt.ylim(*ylim)
            plt.sca(current_axis)
    except TypeError:
        # Likely not numerical data
        pass


def _update_axis_labels(global_x_label: str | None, global_y_label: str | None,
                        groupname_axis_tuples: list[tuple[str, Axes]]) -> Axes | None:
    """Private to render_plds_by_group.
    Update the axes labels. Return the axes holding the global y label, or None if there is none.
    """
    label_axes = None
    if global_x_label or global_y_label:
        # The x axis needs to be placed on the last horizontal group
        # so that it can be correctly aligned
        current_axis = plt.gca()
        for group_axes in [t[1] for t in groupname_axis_tuples][-1:]:
            plt.sca(group_axes)
            plt.xlabel(global_x_label)
        plt.sca(current_axis)

        # Add an otherwise transparent subplot for global labels
        if global_y_label is not None:
            label_axes = plt.gcf().add_subplot(111, frame_on=False)
            plt.tick_params(labelcolor="none", bottom=False, left=False)
            plt.grid(False)
            plt.minorticks_off()
            plt.ylabel(global_y_label)
    return label_axes


def _place_global_y_label(label_axes: Axes, groupname_axis_tuples: list[tuple[str, Axes]]) -> None:
    """Private to render_plds_by_group.
    Place the global y label (held by the otherwise empty label_axes) just left of the widest tick label of the
    groups, `axes.labelpad` points away from it. Otherwise, matplotlib measures the distance from the tick
    labels of label_axes, which are hidden and unrelated to the real ones.
    The position is an axes fraction, so it does not depend on the resolution used to save the figure.
    """
    figure = label_axes.figure
    figure.draw_without_rendering()
    renderer = figure.canvas.get_renderer()
    left_edges = []
    for _, group_axes in groupname_axis_tuples:
        boxes = [text.get_window_extent(renderer) for text in group_axes.yaxis.get_ticklabels()
                 if text.get_visible() and text.get_text()]
        left_edges.append(min(box.x0 for box in boxes) if boxes else group_axes.get_window_extent(renderer).x0)
    label_window = label_axes.get_window_extent(renderer)
    if not left_edges or label_window.width <= 0:
        return
    pad = matplotlib.rcParams["axes.labelpad"] * figure.dpi / 72
    label_axes.yaxis.set_label_coords((min(left_edges) - pad - label_window.x0) / label_window.width, 0.5)


def _adjust_subplot_position(group_row_margin: float | None, pds_by_group_name: Mapping[str, object]) -> None:
    """Private to render_plds_by_group.
    Adjust the subplot row separation (when multiple groups are shown).
    """
    group_row_margin = group_row_margin \
        if group_row_margin is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer",
                                    "group_row_margin")
    group_row_margin = float(group_row_margin) \
        if group_row_margin is not None else group_row_margin
    if group_row_margin is None and len(pds_by_group_name) > 5:
        if len(pds_by_group_name) <= 7:
            group_row_margin = 0.5
        elif len(pds_by_group_name) <= 12:
            group_row_margin = 0.6
        else:
            group_row_margin = 0.7
        enb.logger.debug(
            "The `group_row_margin` option was likely too small to display all "
            f"{len(pds_by_group_name)} groups: automatically adjusting to {group_row_margin}. "
            "You can set  your desired value at the [enb.analysis.Analyzer] "
            "section in your *.ini files, or passing e.g., `group_row_margin=0.9` "
            "to your Analyzer get_df() or adjusting the figure height with `fig_height`.")
    if group_row_margin is not None:
        plt.subplots_adjust(hspace=group_row_margin)


def _save_figure(output_plot_path: str, output_formats: Iterable[str] | None = None, png_dpi: int = 300,
                 deterministic_output: bool = False) -> None:
    """Private to render_plds_by_group.
    Save the final figure. By default (output_formats is None), into the PDF path and, if
    output_plot_path ends in .pdf, also as a PNG.
    """
    if os.path.dirname(output_plot_path):
        os.makedirs(os.path.dirname(output_plot_path), exist_ok=True)
    pdf_kwargs = dict(metadata={"CreationDate": None, "ModDate": None}) if deterministic_output else {}
    if output_formats is None:
        plt.savefig(output_plot_path, bbox_inches="tight", **(
            pdf_kwargs if output_plot_path.endswith(".pdf") else {}))
        if output_plot_path.endswith(".pdf"):
            plt.savefig(output_plot_path[:-3] + "png",
                        bbox_inches="tight", dpi=png_dpi, transparent=True)
    else:
        stem = os.path.splitext(output_plot_path)[0]
        for extension in output_formats:
            extension = extension.lstrip(".").lower()
            if extension == "png":
                plt.savefig(f"{stem}.png", bbox_inches="tight", dpi=png_dpi, transparent=True)
            elif extension == "pdf":
                plt.savefig(f"{stem}.pdf", bbox_inches="tight", **pdf_kwargs)
            else:
                plt.savefig(f"{stem}.{extension}", bbox_inches="tight")
    enb.logger.debug(f"Saved plot to {output_plot_path}")
