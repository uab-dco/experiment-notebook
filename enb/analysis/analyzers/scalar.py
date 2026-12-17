#!/usr/bin/env python3
"""Analyzer of scalar numeric columns (histogram, hbar and boxplot).
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import functools
import math
import numpy as np
import pandas as pd
from enb.analysis.analyzers.base import (Analyzer, AnalyzerSummary, _check_render_mode, _check_target_column,
    _group_avg_tuples, _new_summary, _set_default_axis_limits, _set_default_bar_labels, _set_group_row_axis)
from enb.analysis._plotjob import PlotJob
from enb.tables import clean_column_name
from enb.analysis import draw
from ._weights import row_weights, weighted_stats
from .values import histogram_edges, symmetric_counts, symmetric_edges
import enb

if TYPE_CHECKING:
    from enb.analysis.analyzers.base import _ColumnToProperties, _Columns, _GroupBy
    from typing import Any
    from collections.abc import Sequence
    from enb.analysis.analyzers.base import PlotRequest


@enb.config.aini.managed_attributes
class ScalarNumericAnalyzer(Analyzer):
    """Analyzer subclass for scalar columns with numeric values.

    **Weights.** By default, every row weighs the same in the mean, standard deviation, histogram and cumulative
    distribution of each group. With `weight_by=<column>` (and optionally `weight_mode`), given to `get_df` or `plan`,
    the rows of each group are split by the value of that column, and every part weighs the same whatever its number
    of rows (the column can be any one of the dataframe). `weight_mode="group"` (the default with `weight_by`) uses the
    weights of the rows in the standard deviation, with the correction for weights (see
    :func:`enb.analysis.analyzers._weights.weighted_stats`); `"group_means"` gives the standard deviation of the means of
    the parts. In both, "avg" is the mean of those means, "min", "max" and "count" are those of the rows, the median is
    NaN (it is not defined for weights yet), the histogram and the CDF count each row with its weight (so the
    histogram is always in relative frequency), the horizontal bar is the weighted mean, and the extra column
    `<column>_groups` has the number of parts. The boxplot, and the histogram with counts, are refused with
    weights: select the render modes explicitly (e.g., `selected_render_modes=["histogram", "hbar"]`).
    """
    _ini_section = "enb.analysis.ScalarNumericAnalyzer"
    _supports_weights = True
    # The following attributes are directly used for analysis/plotting,
    # and can be modified before any call to get_df. These values may be
    # updated based on .ini files, see the documentation of the
    # enb.config.aini.managed_attributes decorator for more information.
    # Common analyzer attributes:
    # "cdf" (empirical cumulative distribution, one curve per group) is only drawn when selected explicitly
    valid_render_modes = {"histogram", "hbar", "boxplot", "cdf"}
    selected_render_modes = {"histogram", "hbar", "boxplot"}
    plot_title = None
    title_y = None
    show_count = True
    show_global = True
    show_x_std = True
    show_y_std = False
    main_marker_size = None
    secondary_marker_size = None
    main_alpha = 0.5
    secondary_alpha = 0.5
    semilog_y_min_bound = 1e-5
    main_line_width = 2
    secondary_line_width = 2
    common_group_scale = True
    combine_groups = False
    show_legend = False

    # Specific analyzer attributes:
    # Number of vertical bars in the displayed histograms.
    histogram_bin_count = 50
    # If not None, the histograms have bins of this width instead (the last one narrower if needed).
    histogram_bin_width = None
    # If True, 0 is at the middle of a bin of the histograms (the bins may go beyond the values).
    histogram_symmetric = False
    # If True, the bars of the histograms are the number of samples, instead of their fraction.
    histogram_show_counts = False
    # If True, the horizontal bars start at zero (unless the column or the plot give other limits).
    hbar_from_zero = False
    # If True, the value of each horizontal bar is written at its end.
    hbar_value_labels = False
    # Format of those values, e.g. "{:.0%}" (None: three significant digits).
    hbar_value_format = None
    # Fraction between 0 and 1 of the bar width for histogram.
    # Adjust for thinner or thicker vertical bars. Set to 0 to disable.
    bar_width_fraction = 1
    # If True, groups are sorted based on the average value of the column of interest.
    sort_by_average = False
    # If True, modes that allow it show the individual samples
    show_individual_samples = False

    def _weights_refused(self, modes: set[str]) -> str | None:
        """See :meth:`enb.analysis.Analyzer._weights_refused`: the boxplot (it needs weighted quartiles) and the
        histogram with counts (a weighted count means nothing)."""
        if "boxplot" in modes:
            return ('the boxplot is not available yet (it needs weighted quartiles): select the other render modes, '
                    'e.g., selected_render_modes=["histogram", "hbar"].')
        if "histogram" in modes and self.histogram_show_counts:
            return "histogram_show_counts is not available (a weighted count means nothing): use the relative frequencies."
        return None

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        """Update column_kwargs with the desired rendering arguments for this column
        and render mode. Return the updated dict.
        """
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        # A legend shown or hidden on purpose (as an option of the call or of the analyzer) is kept
        legend_given = "show_legend" in column_kwargs or "show_legend" in self.__dict__
        # Update common rendering kwargs
        column_kwargs = super().update_render_kwargs_one_case(
            column_selection=column_selection, reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df, output_plot_dir=output_plot_dir,
            group_by=group_by, column_to_properties=column_to_properties,
            show_global=show_global, show_count=show_count,
            **column_kwargs)

        # Obtain the group averages for sorting and displaying purposes
        plds_by_group = summary_df[
            self.get_render_column_name(column_selection=column_selection,
                                        selected_render_mode=render_mode)]

        # The average of each group is found differently in each mode, and each mode has its own method
        if render_mode == "histogram":
            group_avg_tuples = _group_avg_tuples(
                plds_by_group,
                lambda plds: [p.x_values[0] for p in plds if isinstance(p, draw.ScatterData)][0])
            fun = self.update_render_kwargs_one_case_histogram
        elif render_mode == "hbar":
            group_avg_tuples = _group_avg_tuples(plds_by_group, lambda plds: plds[0].y_values[0])
            fun = self.update_render_kwargs_one_case_hbar
        elif render_mode == "boxplot":
            group_avg_tuples = _group_avg_tuples(
                plds_by_group,
                lambda plds: [p.x_values[0] for p in plds if isinstance(p, draw.ErrorLines)][0])
            fun = self.update_render_kwargs_one_case_boxplot
        elif render_mode == "cdf":
            group_avg_tuples = _group_avg_tuples(
                plds_by_group, lambda plds: float(np.mean(plds[0].x_values[1:])) if plds else 0)
            fun = self.update_render_kwargs_one_case_cdf
            if not legend_given:
                column_kwargs["show_legend"] = True
        else:
            raise ValueError(f"Unsupported render mode {render_mode}")

        if self.sort_by_average:
            # The names of the groups as in pds_by_group_name, also when they are numbers
            column_kwargs["group_name_order"] = [name for name, _ in sorted(group_avg_tuples, key=lambda tup: tup[1])]

        return fun(
            column_selection=column_selection,
            reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df,
            output_plot_dir=output_plot_dir,
            group_by=group_by, column_to_properties=column_to_properties,
            show_global=show_global, show_count=show_count, **column_kwargs)

    def update_render_kwargs_one_case_histogram(
            self, column_selection: str | Sequence,
            reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        """Update rendering kwargs (e.g., labels) specifically for the
        histogram mode.
        """
        # pylint: disable=unused-argument
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        # Update specific rendering kwargs for this analyzer:
        if "global_x_label" not in column_kwargs:
            if self.main_alpha <= 0 or self.bar_width_fraction <= 0:
                column_kwargs[
                    "global_x_label"] = \
                    f"Average {column_to_properties[column_selection].label}"
            else:
                column_kwargs["global_x_label"] = column_to_properties[
                    column_selection].label

            if reference_group is not None:
                column_kwargs["global_x_label"] += f" difference vs. {reference_group}"

        if "global_y_label" not in column_kwargs:
            if self.main_alpha > 0 and self.bar_width_fraction > 0:
                column_kwargs["global_y_label"] = "Count" if self.histogram_show_counts else "Relative frequency"
                if self.secondary_alpha != 0:
                    column_kwargs["global_y_label"] += ", average" \
                        if self.show_x_std else " and average"
            elif self.secondary_alpha != 0:
                column_kwargs["global_y_label"] = "Average"
            else:
                enb.logger.warn(f"Plotting with {self.__class__.__name__} "
                                "and both bar_alpha and secondary_alpha "
                                "set to zero. Expect an empty-looking plot.")
            if self.show_x_std:
                column_kwargs["global_y_label"] += r" and $\pm 1\sigma$"

            if self.main_alpha <= 0 or self.bar_width_fraction <= 0:
                column_kwargs["global_y_label"] = ""

        if self.main_alpha <= 0 or self.bar_width_fraction <= 0:
            column_kwargs["y_tick_list"] = []
            column_kwargs["y_tick_label_list"] = []

        # Calculate axis limits
        given_limits = {name for name in ("x_min", "x_max") if name in column_kwargs}
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, column_selection, "x")
        if self.histogram_symmetric:
            _widen_to_bars(column_kwargs, column_to_properties[column_selection], given_limits)
        # Bars start at zero, also when no bin is empty
        if self.main_alpha > 0 and self.bar_width_fraction > 0 and "y_min" not in column_kwargs \
                and column_to_properties[column_selection].hist_min is None:
            column_kwargs["y_min"] = 0

        # Adjust a common scale for all subplots
        if self.common_group_scale and (
                "y_min" not in column_kwargs or "y_max" not in column_kwargs):
            with enb.logger.debug_context(
                    f"Adjusting common group scale for {repr(column_selection)}"):
                self.adjust_common_row_axes(column_kwargs=column_kwargs,
                                            column_selection=column_selection,
                                            render_mode=render_mode,
                                            summary_df=summary_df)

        # Fix the patterns used in the bars in the combined case
        if ("combine_groups" in column_kwargs and column_kwargs["combine_groups"]) \
                or ("combine_groups" not in column_kwargs and self.combine_groups):

            # Combined histograms do not allow showing means.
            column_kwargs["pds_by_group_name"] = {
                k: [pld for pld in v
                    if not isinstance(pld, draw.ScatterData)
                    and not isinstance(pld, draw.ErrorLines)]
                for k, v in column_kwargs["pds_by_group_name"].items()
            }

            # Fix pattern
            # pylint: disable=unused-variable
            for (group_name, group_pds), pattern in zip(
                    sorted(column_kwargs["pds_by_group_name"].items()),
                    enb.analysis.draw.pattern_cycle):
                for pld in group_pds:
                    if isinstance(pld, draw.BarData):
                        pld.pattern = pattern

            column_kwargs["global_y_label"] = "Count" if self.histogram_show_counts else "Relative frequency"

        # Add the reference vertical line at x=0 if needed
        if reference_group is not None:
            for name, pds in column_kwargs["pds_by_group_name"].items():
                if self.show_reference_group or name != reference_group:
                    pds.append(draw.VerticalLine(x_position=0, alpha=0.3,
                                                     color="black"))

        return column_kwargs

    def update_render_kwargs_one_case_hbar(
            self, column_selection: str | Sequence,
            reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        """Update rendering kwargs (e.g., labels) specifically for the hbarmode.
        """
        # pylint: disable=too-many-arguments,unused-argument,too-many-locals
        _set_default_bar_labels(column_kwargs, column_to_properties, column_selection, reference_group)

        # Calculate axis limits
        if self.hbar_from_zero:
            self._set_limits_from_zero(column_kwargs, column_to_properties, column_selection)
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, column_selection, "x")

        column_kwargs["combine_groups"] = True

        group_names = sorted(column_kwargs["pds_by_group_name"].keys())
        try:
            if column_kwargs["group_name_order"]:
                group_names = column_kwargs["group_name_order"]
        except KeyError:
            pass
        group_names = [n for n in reversed(group_names)
                       if reference_group is None or n != reference_group]

        pds_by_group_name = column_kwargs["pds_by_group_name"]
        column_kwargs["pds_by_group_name"] = {}
        for i, name in enumerate(group_names):
            column_kwargs["pds_by_group_name"][name] = pds_by_group_name[name]
            for pld in pds_by_group_name[name]:
                pld.x_values = (i,)
            if reference_group is not None and \
                    (self.show_reference_group or name != reference_group):
                column_kwargs["pds_by_group_name"][name].append(
                    draw.VerticalLine(x_position=0, alpha=0.3,
                                          color="black"))

        _set_group_row_axis(column_kwargs)

        # The height that fits the bars, unless the plot gives its own
        if column_kwargs.get("fig_height") is None:
            column_kwargs["fig_height"] = 0.5 + 0.5 * len(
                column_kwargs["pds_by_group_name"])

        return column_kwargs

    def _set_limits_from_zero(self, column_kwargs: dict[str, Any], column_to_properties: _ColumnToProperties | None,
                              column_name: str) -> None:
        """Set the x limits of the horizontal bars so that they start at zero, with room for their values, unless the
        column or the plot give them."""
        values = [float(v) for plds in column_kwargs["pds_by_group_name"].values() for pld in plds
                  if isinstance(pld, draw.BarData) for v in pld.y_values if np.isfinite(v)]
        if not values:
            return
        low, high = min(0.0, *values), max(0.0, *values)
        span = (high - low) or 1.0
        for key, limit, value in (("x_min", "plot_min", low - 0.15 * span if low < 0 else 0.0),
                                  ("x_max", "plot_max", high + 0.15 * span if high > 0 else 0.0)):
            if key not in column_kwargs and getattr(column_to_properties[column_name], limit) is None:
                column_kwargs[key] = value

    def update_render_kwargs_one_case_boxplot(
            self, column_selection: str | Sequence,
            reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        """Update rendering kwargs (e.g., labels) specifically for the
        boxplot mode.
        """
        # pylint: disable=unused-argument
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        _set_default_bar_labels(column_kwargs, column_to_properties, column_selection, reference_group)

        # Calculate axis limits
        forced_xmin = "x_min" in column_kwargs \
                      and column_kwargs["x_min"] is not None
        forced_xmax = "x_max" in column_kwargs \
                      and column_kwargs["x_max"] is not None
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, column_selection, "x")

        margin = 0.05 * (column_kwargs["x_max"] - column_kwargs["x_min"])
        if not forced_xmin:
            column_kwargs["x_min"] -= margin
        if not forced_xmax:
            column_kwargs["x_max"] += margin

        column_kwargs["combine_groups"] = True
        try:
            group_names = column_kwargs["group_name_order"]
        except KeyError:
            group_names = sorted(column_kwargs["pds_by_group_name"].keys())
        group_names = [n for n in reversed(group_names)
                       if self.show_reference_group or n != reference_group]

        pds_by_group_name = column_kwargs["pds_by_group_name"]
        column_kwargs["pds_by_group_name"] = {}
        for i, name in enumerate(group_names):
            column_kwargs["pds_by_group_name"][name] = pds_by_group_name[name]
            for pld in column_kwargs["pds_by_group_name"][name]:
                # All elements of a group are aligned along the same
                # horizontal position
                pld.y_values = [i] * len(pld.y_values)
            if reference_group is not None and \
                    (self.show_reference_group or name != reference_group):
                column_kwargs["pds_by_group_name"][name].append(
                    draw.VerticalLine(
                        x_position=0, alpha=0.3, color="black"))

        _set_group_row_axis(column_kwargs)

        return column_kwargs

    def _facet_column_ranges(self, request: PlotRequest, full_df: pd.DataFrame, share_x: bool) -> dict:
        """With shared x axes, the histograms of all the panels use the same bins: those of the range of the whole
        column."""
        modes = request.selected_render_modes
        modes = {modes} if isinstance(modes, str) else set(self.selected_render_modes if modes is None else modes)
        ranges = {}
        if share_x and "histogram" in modes:
            for column in request.target_columns:
                finite = full_df[column].replace([np.inf, -np.inf], np.nan).dropna() \
                    if isinstance(column, str) else []
                if len(finite) > 0:
                    ranges[column] = (finite.min(), finite.max())
        return ranges

    def _finish_merged_facet_job(self, job: PlotJob) -> PlotJob:
        """Boxplots and horizontal bars show one row per group: the position of each group is the same in all the
        panels, and their axis shows all the groups."""
        if job.render_mode not in ("boxplot", "hbar"):
            return job
        names = list(job.group_name_order)
        position = {name: len(names) - 1 - rank for rank, name in enumerate(names)}
        for panel in job.pds_by_panel.values():
            for name, plds in panel.items():
                for pld in plds:
                    if isinstance(pld, draw.VerticalLine):
                        continue
                    if job.render_mode == "boxplot":
                        pld.y_values = [position[name]] * len(pld.y_values)
                    else:
                        pld.x_values = (position[name],)
        job.y_tick_list = list(range(len(names)))
        job.y_tick_label_list = [(job.y_labels_by_group_name or {}).get(name, name) for name in reversed(names)]
        for limits in job.panel_limits.values():
            limits.update(y_min=-0.5, y_max=len(names) - 0.5)
        return job

    def update_render_kwargs_one_case_cdf(
            self, column_selection: str | Sequence,
            reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        """Update rendering kwargs specifically for the cdf mode: all groups in one subplot, one empirical
        cumulative distribution curve (fraction of samples <= x) per group, y between 0 and 1.
        """
        # pylint: disable=unused-argument,too-many-arguments
        _set_default_bar_labels(column_kwargs, column_to_properties, column_selection, reference_group)
        if not column_kwargs["global_y_label"]:
            column_kwargs["global_y_label"] = "Fraction of samples"
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, column_selection, "x")
        # A small margin so that the curves are not hidden by the axes at 0 and 1
        column_kwargs.setdefault("y_min", -0.02)
        column_kwargs.setdefault("y_max", 1.02)
        column_kwargs.setdefault("y_tick_list", [0, 0.25, 0.5, 0.75, 1])
        column_kwargs["combine_groups"] = True
        if reference_group is not None:
            for name, pds in column_kwargs["pds_by_group_name"].items():
                if self.show_reference_group or name != reference_group:
                    pds.append(draw.VerticalLine(x_position=0, alpha=0.3, color="black"))
        return column_kwargs

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> ScalarNumericSummary:
        """Dynamically build a SummaryTable instance for scalar value analysis.
        """
        # pylint: disable=too-many-arguments
        return _new_summary(ScalarNumericSummary, self, full_df, target_columns, reference_group, group_by,
                            include_all_group)


class ScalarNumericSummary(AnalyzerSummary):
    """Summary table used in ScalarValueAnalyzer, defined dynamically with
    each call to maintain independent column definitions.

    Note that dynamically in this context implies that modifying the returned
    instance's class columns does not affect the definition of other
    instances of this class.

    Note that in most cases, the columns returned by default should suffice.

    If a reference_group is provided, its average is computed and subtracted
    from all values when generating the plot.
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None,
                 include_all_group: bool | None) -> None:
        # pylint: disable=too-many-arguments
        AnalyzerSummary.__init__(
            self=self,
            analyzer=analyzer, full_df=full_df, target_columns=target_columns,
            reference_group=reference_group, group_by=group_by,
            include_all_group=include_all_group)
        self.column_to_xmin_xmax = {}

        for column_name in target_columns:
            _check_target_column(column_name, full_df, target_columns)

            # Get the finite-only data from each column
            finite_series = full_df[column_name].replace([np.inf, -np.inf],
                                                         np.nan,
                                                         inplace=False).dropna()

            if len(finite_series.values) == 0:
                enb.logger.warn(
                    f"Column {column_name} did not contain any finite value. "
                    f"Analysis tables and plots will be meaningless.")

            # Compute the global dynamic range of all input samples (before
            # grouping)
            self.column_to_xmin_xmax[column_name] = (
                min(finite_series.values), max(finite_series.values)) \
                if len(finite_series.values) > 0 else (0, 0)
            # Add columns that compute the summary information
            self.add_scalar_description_columns(column_name=column_name)

        self.move_render_columns_back()

    def apply_reference_bias(self) -> None:
        """Compute the average value of the reference group for each target
        column and subtract it from the dataframe being analyzed. If not
        reference group is present, no action is performed.
        """
        if self.reference_group is not None:
            if self.group_by is None:
                raise ValueError(
                    f"Cannot use a not-None reference_group if group_by is None "
                    f"(here is {repr(self.reference_group)})")

            for group_label, group_df in self.split_groups():
                if group_label == self.reference_group:
                    self.reference_avg_by_column = {
                        c: self.pool_mean(group_df, c, group_label) for c in self.target_columns
                    }

                    self.reference_df = self.reference_df.copy()
                    for column, avg in self.reference_avg_by_column.items():
                        self.reference_df[column] -= avg
                    break
            else:
                found_groups_str = ','.join(
                    repr(label) for label, _ in self.split_groups(
                        reference_df=self.reference_df,
                        include_all_group=self.include_all_group))
                raise ValueError(f"Cannot find {self.reference_group} "
                                 f"among defined groups ({found_groups_str})")
        else:
            self.reference_avg_by_column = None

    def pool_mean(self, group_df: pd.DataFrame, column_name: str, group_label: object = None) -> float:
        """The mean of the finite values of a column of `group_df`, with every group of the `weight_by` column weighing
        the same if the request has it."""
        series = self.remove_nans_and_report(group_df[column_name], column_name, group_label)
        weights = self.analyzer._weights
        if weights is None or not len(series):
            return series.mean()
        keys = self.finite_keys(group_df[column_name], group_df[weights.column])
        return weighted_stats(series.to_numpy(dtype=float), keys, weights.mode)["avg"]

    def finite_weights(self, group_df: pd.DataFrame, column_name: str) -> np.ndarray | None:
        """The weight of each of the finite values of a column of `group_df` (adding up to 1), or None if every row
        weighs the same."""
        weights = self.analyzer._weights
        if weights is None:
            return None
        return row_weights(self.finite_keys(group_df[column_name], group_df[weights.column]))

    def add_scalar_description_columns(self, column_name: str) -> None:
        """Add the scalar description columns for a given column_name in the
        |DataFrame| instance being analyzed.
        """
        descriptors = ["min", "max", "avg", "std", "median", "count"]
        if self.analyzer._weights is not None:
            descriptors.append("groups")
        for descriptor in descriptors:
            self.add_column_function(
                self,
                fun=functools.partial(self.set_scalar_description,
                                      column_selection=column_name),
                column_properties=enb.tables.ColumnProperties(
                    name=f"{column_name}_{descriptor}",
                    label=f"{column_name}: {descriptor}"))

    def set_scalar_description(self, *args, **kwargs):
        """Set basic descriptive statistics for the target column
        """
        _self, group_label, row = args
        column_name = kwargs["column_selection"]
        group_df = _self.label_to_df[group_label]
        full_series = group_df[column_name]
        weights = _self.analyzer._weights
        keys = None if weights is None else group_df[weights.column]
        stat_dict = _self.cached_statistics(
            "scalar", group_label, [column_name],
            lambda: _self.numeric_series_to_stat_dict(full_series, group_label=group_label, weight_keys=keys))
        for stat, value in stat_dict.items():
            row[f"{column_name}_{stat}"] = value

    def finite_keys(self, series: pd.Series, keys: pd.Series | None) -> np.ndarray | None:
        """The values of the `weight_by` column of the rows of `series` that have a finite value, in the order of
        :meth:`remove_nans`, or None if `keys` is None. Both have the same rows."""
        if keys is None:
            return None
        keep = series.replace([np.inf, -np.inf], np.nan, inplace=False).infer_objects(copy=False).notna().to_numpy()
        return keys.to_numpy()[keep]

    def numeric_series_to_stat_dict(self, series: pd.Series, group_label: str | None = None,
                                    weight_keys: pd.Series | None = None) -> dict[str, Any]:
        """Convert a series of numeric data into a dictionary of
        stats ('avg', 'min', 'max', 'std', 'count').

        :param series: series of numeric scalar data to be analyzed.
          Infinite and nan values are removed before processing.
        :param weight_keys: if not None, the value of the `weight_by` column of each row of `series`: every part of the
          rows with the same value weighs the same in 'avg' and 'std' (see
          :func:`enb.analysis.analyzers._weights.weighted_stats`), 'median' is NaN and 'groups' is the number of parts.
        :return: a dictionary of stats for `series`.
        """
        finite_series = self.remove_nans(series)
        finite_keys = self.finite_keys(series, weight_keys)

        if len(series) != len(finite_series):
            if len(finite_series) > 0:
                enb.logger.warn(
                    f"{self.__class__.__name__}: "
                    f"set_scalar_description is ignoring infinite or NaN values "
                    f"({100 * (1 - len(finite_series) / len(series)):.2f}%"
                    f" of the total)"
                    f"{' for ' + repr(group_label) if group_label else ''}.")
            else:
                enb.logger.warn(
                    f"{self.__class__.__name__}: "
                    f"set_scalar_description found only infinite or NaN values"
                    f"{' for ' + repr(group_label) if group_label else ''}. "
                    f"Several statistics will be 0 for this case.")

        stat_dict = dict()

        stat_dict["count"] = len(finite_series)

        if finite_keys is not None:
            return self._weighted_stat_dict(finite_series, finite_keys, stat_dict)

        if len(np.unique(finite_series.values)) > 1:
            description_df = finite_series.describe()
            stat_dict["min"] = description_df["min"]
            stat_dict["max"] = description_df["max"]
            stat_dict["avg"] = description_df["mean"]
            stat_dict["std"] = description_df["std"]
            stat_dict["median"] = description_df["50%"]
        elif len(finite_series.values) > 0:
            stat_dict["min"] = finite_series.values[0]
            stat_dict["max"] = finite_series.values[0]
            stat_dict["avg"] = finite_series.values[0]
            stat_dict["std"] = 0
            stat_dict["median"] = finite_series.values[0]
        else:
            stat_dict["min"] = 0
            stat_dict["max"] = 0
            stat_dict["avg"] = 0
            stat_dict["std"] = 0
            stat_dict["median"] = 0

        return stat_dict

    def _weighted_stat_dict(self, finite_series: pd.Series, finite_keys: np.ndarray,
                            stat_dict: dict[str, Any]) -> dict[str, Any]:
        """Add the statistics of `finite_series` with every group of `finite_keys` weighing the same to `stat_dict`
        (see `numeric_series_to_stat_dict`)."""
        if not len(finite_series):
            stat_dict.update(min=0, max=0, avg=0, std=0, groups=0)
        else:
            stat_dict.update(min=finite_series.min(), max=finite_series.max(),
                             **weighted_stats(finite_series.to_numpy(dtype=float), finite_keys,
                                              self.analyzer._weights.mode))
        stat_dict["median"] = float("nan")
        return stat_dict

    def _warn_no_finite_data(self, render_mode: str, column_name: str, group_label: object) -> None:
        """Warn that a group has no finite data in a column: no plottable data is produced for it."""
        enb.logger.warn(
            f"{self.__class__.__name__}, {render_mode}: "
            f"No finite data found for column {repr(column_name)}"
            f"{' for ' + repr(group_label) if group_label else ''}. "
            f"No plottable data is produced for this case.")

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Column-setting function that computes a list of
        `enb.analysis.draw.Element elements` for this case
        (group, column, render_mode).

        See `enb.analysis.AnalyzerSummary.compute_plottable_data_one_case`
        for additional information.
        """
        if kwargs["render_mode"] == "histogram":
            return self.compute_histogram_plottable_one_case(*args, **kwargs)
        if kwargs["render_mode"] == "hbar":
            return self.compute_hbar_plottable_one_case(*args, **kwargs)
        if kwargs["render_mode"] == "boxplot":
            return self.compute_boxplot_plottable_one_case(*args, **kwargs)
        if kwargs["render_mode"] == "cdf":
            return self.compute_cdf_plottable_one_case(*args, **kwargs)

        raise ValueError(f"Invalid render mode {kwargs['render_mode']}")

    def compute_histogram_plottable_one_case(self, *args, **kwargs):
        """Compute the list of `enb.analysis.draw.Element elements` for
        a single render mode.
        """
        # pylint: disable=unused-argument,too-many-locals,too-many-branches
        # pylint: disable=too-many-statements
        _self, group_label, row = args
        group_df = _self.label_to_df[group_label]
        column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        column_series = group_df[column_name].copy()

        _check_render_mode(_self.analyzer, render_mode)
        assert render_mode == "histogram"

        # Set the analysis range based on column properties if provided,
        # or the data's dynamic range.
        try:
            analysis_range = [
                _self.analyzer.column_to_properties[column_name].plot_min,
                _self.analyzer.column_to_properties[column_name].plot_max]
        except KeyError:
            analysis_range = [None, None]
        xmin_xmax = (_self.analyzer._facet_ranges or {}).get(column_name, self.column_to_xmin_xmax[column_name])
        analysis_range[0] = analysis_range[0] if analysis_range[0] is not None else xmin_xmax[0]
        analysis_range[1] = analysis_range[1] if analysis_range[1] is not None else xmin_xmax[1]
        if analysis_range[0] == analysis_range[1]:
            # Avoid unnecessary warnings from matplotlib
            analysis_range = [analysis_range[0], analysis_range[0] + 1]

        finite_only_series = self.remove_nans_and_report(column_series, column_name, group_label)
        if len(finite_only_series) == 0:
            _self._warn_no_finite_data(render_mode, column_name, group_label)
            row[_column_name] = []
            return

        if math.isinf(analysis_range[0]):
            analysis_range[0] = finite_only_series.min()
        if math.isinf(analysis_range[1]):
            analysis_range[1] = finite_only_series.max()

        # Use numpy to obtain the absolute mass distribution of the data.
        # density=False is used so that we can detect the case where some
        # data is not used.
        if self.reference_group is not None:
            finite_reference = self.remove_nans(self.reference_df[column_name])
            analysis_range = (finite_reference.min(), finite_reference.max())

        row_weight = self.finite_weights(group_df, column_name)
        if row_weight is not None and _self.analyzer.histogram_show_counts:
            raise ValueError("histogram_show_counts is not available with weight_by: a weighted count means nothing. "
                             "Use the relative frequencies.")
        if _self.analyzer.histogram_symmetric:
            bin_edges = symmetric_edges(*analysis_range, _self.analyzer.histogram_bin_count,
                                        _self.analyzer.histogram_bin_width)
            inside_mask = ((finite_only_series >= analysis_range[0]) & (finite_only_series <= analysis_range[1])).to_numpy()
            inside = finite_only_series[inside_mask]
            hist_y_values = symmetric_counts(inside, bin_edges,
                                             weights=None if row_weight is None else row_weight[inside_mask])
        else:
            bins = _self.analyzer.histogram_bin_count
            if _self.analyzer.histogram_bin_width is not None:
                bins = histogram_edges(*analysis_range, None, _self.analyzer.histogram_bin_width)
            hist_y_values, bin_edges = np.histogram(
                finite_only_series,
                bins=bins,
                range=analysis_range,
                weights=row_weight,
                density=False)

        # Verify that the histogram uses all data
        if (not np.isclose(sum(hist_y_values), 1.0) if row_weight is not None
                else sum(hist_y_values) != len(finite_only_series)):
            justified_difference = False
            error_msg = f"Not all samples are included in the scalar " \
                        f"value histogram for {column_name} " \
                        f"({sum(hist_y_values)} used out of {len(column_series)}). " \
                        f"The used range was [{analysis_range[0]}, {analysis_range[0]}]."
            if math.isinf(row[f"{column_name}_min"]) or math.isinf(
                    row[f"{column_name}_max"]):
                error_msg += " Note that infinite values have been found " \
                             "in the column, which are not included " \
                             "in the analysis."
                justified_difference = True
            if analysis_range[0] > row[f"{column_name}_min"] or analysis_range[
                1] < row[
                f"{column_name}_max"]:
                error_msg += " This is likely explained by the " \
                             "plot_min/plot_max or y_min/y_max " \
                             "values set for this analysis."
                justified_difference = True
            if justified_difference:
                enb._console.log.info(error_msg)
            else:
                raise ValueError(error_msg)

        row[_column_name] = []

        marker_y_position = 0.5
        if _self.analyzer.bar_width_fraction > 0 \
                and _self.analyzer.main_alpha > 0:
            # The relative distribution is computed based
            # on the selected analysis range only, which
            # may differ from the full column dynamic range
            # (hence the warning(s) above)
            histogram_sum = hist_y_values.sum()
            hist_x_values = 0.5 * (bin_edges[:-1] + bin_edges[1:])
            if not _self.analyzer.histogram_show_counts:
                hist_y_values = hist_y_values / histogram_sum \
                    if histogram_sum != 0 else hist_y_values

            marker_y_position = 0.5 * (
                    hist_y_values.max() + hist_y_values.min())

            # Add bars to plot
            row[_column_name].append(draw.BarData(
                x_values=hist_x_values,
                y_values=hist_y_values,
                x_label=_self.analyzer.column_to_properties[column_name].label \
                    if column_name in _self.analyzer.column_to_properties \
                    else clean_column_name(column_name),
                alpha=_self.analyzer.main_alpha,
                extra_kwargs=dict(
                    width=_self.analyzer.bar_width_fraction * (
                            np.diff(bin_edges) if _self.analyzer.histogram_bin_width is not None
                            else bin_edges[1] - bin_edges[0]))))

        # Add markers at the average points
        row[_column_name].append(draw.ScatterData(
            x_values=[row[f"{column_name}_avg"]],
            y_values=[marker_y_position],
            marker_size=4 * _self.analyzer.main_marker_size,
            alpha=_self.analyzer.main_alpha))

        # Add standard deviation error lines
        if _self.analyzer.show_x_std:
            row[_column_name].append(draw.ErrorLines(
                x_values=[row[f"{column_name}_avg"]],
                y_values=[marker_y_position],
                marker_size=0,
                alpha=_self.analyzer.main_alpha,
                err_neg_values=[row[f"{column_name}_std"]],
                err_pos_values=[row[f"{column_name}_std"]],
                line_width=_self.analyzer.main_line_width,
                vertical=False))

    def compute_hbar_plottable_one_case(self, *args, **kwargs):
        """Compute the list of `enb.analysis.draw.Element elements` for
        a single render mode.
        """
        _self, group_label, row = args
        group_df = _self.label_to_df[group_label]
        column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        column_series = group_df[column_name]

        _check_render_mode(_self.analyzer, render_mode)
        assert render_mode == "hbar"

        finite_only_series = self.remove_nans_and_report(column_series, column_name, group_label)
        if len(finite_only_series) == 0:
            _self._warn_no_finite_data(render_mode, column_name, group_label)
            row[_column_name] = []
            return
        mean = _self.pool_mean(group_df, column_name, group_label)
        value_labels = None
        if _self.analyzer.hbar_value_labels:
            number_format = _self.analyzer.hbar_value_format
            value_labels = [number_format.format(mean) if number_format
                            else draw._format_value(mean)]  # pylint: disable=protected-access
        row[_column_name] = [draw.BarData(
            x_values=(0,),
            y_values=(mean,),
            vertical=False,
            value_labels=value_labels,
            alpha=_self.analyzer.main_alpha), ]

    def compute_cdf_plottable_one_case(self, *args, **kwargs):
        """Compute the plottable data of the cdf mode for one group: a StepData with the empirical cumulative
        distribution of the finite values, starting at 0 just at the smallest value and reaching 1 at the largest.
        """
        _self, group_label, row = args
        column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        _check_render_mode(_self.analyzer, render_mode)
        assert render_mode == "cdf"
        finite_only_series = self.remove_nans_and_report(
            _self.label_to_df[group_label][column_name], column_name, group_label)
        if len(finite_only_series) == 0:
            _self._warn_no_finite_data(render_mode, column_name, group_label)
            row[_column_name] = []
            return
        values = finite_only_series.values.astype(float)
        row_weight = self.finite_weights(_self.label_to_df[group_label], column_name)
        if row_weight is None:
            values = np.sort(values)
            fractions = np.arange(1, len(values) + 1) / len(values)
        else:
            order = np.argsort(values, kind="stable")
            values = values[order]
            fractions = np.minimum(1.0, np.cumsum(row_weight[order]))
            fractions[-1] = 1.0
        row[_column_name] = [draw.StepData(
            x_values=[float(values[0])] + [float(v) for v in values],
            y_values=[0.0] + [float(f) for f in fractions],
            alpha=1 if _self.analyzer.main_alpha > 0 else 0,
            extra_kwargs=dict(linewidth=_self.analyzer.main_line_width / 2))]

    def compute_boxplot_plottable_one_case(self, *args, **kwargs):
        """Compute the list of `enb.analysis.draw.Element elements` for
        a single render mode.
        """
        _self, group_label, row = args
        group_df = _self.label_to_df[group_label]
        column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        column_series = group_df[column_name]

        _check_render_mode(_self.analyzer, render_mode)
        assert render_mode == "boxplot"

        finite_only_series = self.remove_nans_and_report(column_series, column_name, group_label)
        if len(finite_only_series) == 0:
            _self._warn_no_finite_data(render_mode, column_name, group_label)
            row[_column_name] = []
            return
        import scipy.stats  # pylint: disable=import-outside-toplevel
        # Each statistic on its own: the higher moments of scipy.stats.describe under- or overflow for values of
        # tiny, huge or almost equal magnitude, which the quartiles and the mean do not
        values = finite_only_series.to_numpy(dtype=float)
        minimum, maximum, mean = values.min(), values.max(), values.mean()
        quartiles = scipy.stats.mstats.mquantiles(values)

        q1_q3_box_width = quartiles[2] - quartiles[0]
        if q1_q3_box_width < 0:
            if abs(q1_q3_box_width) > 1e7:
                enb.logger.error(
                    f"Error plotting boxplot with {self.__class__}: "
                    f"invalid negative box width ({q1_q3_box_width}). "
                    f"Setting to 0 instead.")
            q1_q3_box_width = 0

        row[_column_name] = [
            # Box for 1st and 3rd quartiles, main
            draw.Rectangle(
                x_values=(0.5 * (quartiles[0] + quartiles[2]),), y_values=(0,),
                width=q1_q3_box_width,
                line_width=_self.analyzer.main_line_width,
                alpha=_self.analyzer.main_alpha,
                height=0.8),
            # Line for 2nd quartile (median), main
            draw.LineSegment(
                x_values=(quartiles[1],), y_values=(0,),
                line_width=_self.analyzer.main_line_width,
                alpha=_self.analyzer.main_alpha,
                length=0.8,
                vertical=True),
            # Min-max span lines (centered around mean), secondary
            draw.ErrorLines(
                x_values=(mean,),
                y_values=(0,),
                err_neg_values=(mean - minimum,),
                err_pos_values=(maximum - mean,),
                vertical=False,
                line_width=_self.analyzer.secondary_line_width,
                marker_size=_self.analyzer.secondary_marker_size,
                cap_size=2 * _self.analyzer.secondary_line_width,
                alpha=_self.analyzer.secondary_alpha),
        ]

        if _self.analyzer.show_individual_samples:
            row[_column_name].append(draw.ScatterData(
                y_values=[0] * len(finite_only_series.values),
                x_values=list(finite_only_series),
                alpha=_self.analyzer.secondary_alpha,
                marker_size=_self.analyzer.secondary_marker_size,
                marker="o",
            ))


def _widen_to_bars(column_kwargs: dict, properties: object, given_limits: set) -> None:
    """Widen the x limits so that the bars of the histograms are whole, except the limits given by the plot or the
    column."""
    bars = [element for elements in column_kwargs["pds_by_group_name"].values() for element in elements
            if isinstance(element, draw.BarData)]
    if not bars:
        return
    halves = [np.max(element.extra_kwargs["width"]) / 2 for element in bars]
    if "x_min" not in given_limits and properties.plot_min is None:
        column_kwargs["x_min"] = min(column_kwargs["x_min"],
                                     *(float(np.min(bar.x_values) - half) for bar, half in zip(bars, halves)))
    if "x_max" not in given_limits and properties.plot_max is None:
        column_kwargs["x_max"] = max(column_kwargs["x_max"],
                                     *(float(np.max(bar.x_values) + half) for bar, half in zip(bars, halves)))
