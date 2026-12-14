#!/usr/bin/env python3
"""Analyzer of pairs of numeric columns (scatter and line).
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import collections
import collections.abc
import functools
import math
import os
import warnings
import numpy as np
import pandas as pd
from enb.analysis.analyzers.base import (Analyzer, AnalyzerSummary, _analysis_csv_path, _check_render_mode,
    _check_target_column, _column_properties, _new_summary, _set_default_axis_limits, is_family_grouping,
    _GroupLevels)
from enb.analysis.analyzers.scalar import ScalarNumericSummary
from enb.analysis.analyzers import _points, _spread
from enb.analysis import draw
import enb
from enb.config import options

if TYPE_CHECKING:
    from enb.analysis.analyzers.base import _ColumnToProperties, _Columns, _GroupBy
    from typing import Any
    from collections.abc import Collection, Sequence


def _linear_fit(x_series: pd.Series, y_series: pd.Series, **line_options) -> draw.LineData | None:
    """The least squares line of the samples that have both values, from the first to the last x, with the Pearson
    correlation in its attribute `fit_r`. None if there is no line (less than two different x values)."""
    x_values = np.asarray(x_series.values, dtype=float)
    y_values = np.asarray(y_series.values, dtype=float)
    finite = np.isfinite(x_values) & np.isfinite(y_values)
    x_values, y_values = x_values[finite], y_values[finite]
    if len(x_values) < 2 or x_values.min() == x_values.max():
        enb.logger.warn("fit=True: no line can be fitted to less than two different x values.")
        return None
    x_delta, y_delta = x_values - x_values.mean(), y_values - y_values.mean()
    slope = float((x_delta * y_delta).sum() / (x_delta ** 2).sum())
    ends = [float(x_values.min()), float(x_values.max())]
    line = draw.LineData(x_values=ends, y_values=[float(y_values.mean() + slope * (x - x_values.mean())) for x in ends],
                         marker="", marker_size=0, **line_options)
    # Without any variation of y there is no correlation to speak of
    line.fit_r = None if y_values.min() == y_values.max() else float(
        (x_delta * y_delta).sum() / math.sqrt((x_delta ** 2).sum() * (y_delta ** 2).sum()))
    return line


def _rows_of_families(full_df: pd.DataFrame, families: Sequence) -> pd.DataFrame:
    """The rows of the tasks of the families, with their label in the column family_label. It is read from the
    families, so that the experiment does not need task_families, and other tasks (e.g., a lossless codec) are not
    in the plot."""
    family_of = {name: family.label for family in families for name in family.task_names}
    labels = full_df["task_name"].map(family_of)
    if not labels.notna().any():
        raise ValueError("No row belongs to any of the task families of group_by.")
    if labels.isna().any():
        enb.logger.warn(f"{int(labels.isna().sum())} of {len(full_df)} rows belong to none of the task families of "
                        f"group_by and are left out.")
    if "family_label" in full_df.columns and labels.equals(full_df["family_label"]):
        return full_df
    return full_df[labels.notna()].assign(family_label=labels[labels.notna()])


def _line_of_points(analyzer: Analyzer, x_values: Sequence, y_values: Sequence) -> draw.LineData:
    line = draw.LineData(
        x_values=x_values,
        y_values=y_values,
        alpha=analyzer.main_alpha,
        # Only a width set on purpose is used: the default of lines is thinner than main_line_width
        line_width=(analyzer.main_line_width if "main_line_width" in vars(analyzer) else 1.5),
        marker_size=analyzer.main_marker_size - 1)
    return line


def _bars(analyzer: Analyzer, x_values: Sequence, y_values: Sequence, below: Sequence, above: Sequence,
          vertical: bool) -> draw.ErrorLines:
    """The bars of the points: `below` and `above` are the lengths of each side (negative if the bar does not reach the
    point, infinite if it goes on to infinity)."""
    clip_low, clip_high = _spread.parse_spread_clip(analyzer.spread_clip)
    return draw.ErrorLines(
        x_values=x_values, y_values=y_values, marker_size=0, alpha=analyzer.secondary_alpha,
        err_neg_values=below, err_pos_values=above, line_width=analyzer.secondary_line_width, vertical=vertical,
        clip_low=clip_low, clip_high=clip_high)


def _sides(center: float, low: float, high: float) -> tuple[float, float]:
    """The lengths of the two sides of a bar from low to high around center (see :class:`enb.analysis.ErrorLines`)."""
    return center - low, high - center


def _point_plds(analyzer: Analyzer, gathered: dict[str, Any], sort: bool = True) -> list:
    """The plottable data of the points that have rows (see :mod:`enb.analysis.analyzers._points`), joined in the order
    of their x (or in the given one, with `sort` False): the line first (it gets the legend), then the bars of the points
    whose rows differ (the standard deviation, or the spread of `x_spread` and `y_spread`), and the rows."""
    points = [p for p in gathered["points"] if p["rows"]]
    lost = [p for p in points if any(isinstance(p[f"{a}_avg"], float) and math.isnan(p[f"{a}_avg"]) for a in "xy")]
    if lost:
        enb.logger.warn(f"{len(lost)} points have no finite value and are not drawn.")
        points = [p for p in points if p not in lost]
    if sort and all(isinstance(p["x_avg"], float) for p in points):
        points.sort(key=lambda p: p["x_avg"])
    plds = [_line_of_points(analyzer, [p["x_avg"] for p in points], [p["y_avg"] for p in points])]
    for axis, shown in (("x", analyzer.show_x_std), ("y", analyzer.show_y_std)):
        if analyzer.parsed_spread(axis) is not None:
            spread = [p for p in points if not p[f"{axis}_low"] == p[f"{axis}_avg"] == p[f"{axis}_high"]]
            sides = [_sides(p[f"{axis}_avg"], p[f"{axis}_low"], p[f"{axis}_high"]) for p in spread]
        else:
            spread = [p for p in points if shown and p[f"{axis}_std"] > 0]
            sides = [(p[f"{axis}_std"], p[f"{axis}_std"]) for p in spread]
        if spread:
            plds.append(_bars(analyzer, [p["x_avg"] for p in spread], [p["y_avg"] for p in spread],
                              [below for below, _ in sides], [above for _, above in sides], vertical=axis == "y"))
    x_rows, y_rows = gathered["rows"]
    if analyzer.show_individual_samples and len(x_rows):
        plds.append(draw.ScatterData(x_values=x_rows, y_values=y_rows, alpha=0.5 * analyzer.secondary_alpha,
                                     marker_size=5 * analyzer.secondary_marker_size,
                                     extra_kwargs=dict(linewidths=0)))
    return plds


def _set_limits_to_data(column_kwargs: dict[str, Any], properties: dict, given: set[str], widen: bool) -> None:
    """Set the limits of each axis (`x_min`, ...) that was not given and that the column does not define, to those of
    the points, their bars and the rows drawn, with a small margin. With `widen`, the limits already set are only moved
    so that no bar is cut (and only if there are bars)."""
    for axis in ("x", "y"):
        ends, bar_ends = [], []
        for plds in column_kwargs["pds_by_group_name"].values():
            for pld in plds:
                values = getattr(pld, f"{axis}_values")
                if isinstance(pld, draw.ErrorLines):
                    if pld.vertical == (axis == "y"):
                        low, high, _ = pld.drawn_ends()
                        bar_ends.extend(float(v) for v in (*low, *high) if math.isfinite(v))
                else:
                    ends.extend(values)
        ends = [v for v in ends if not isinstance(v, (float, np.floating)) or math.isfinite(v)]
        if widen and not bar_ends:
            continue
        ends.extend(bar_ends)
        if not ends or not all(isinstance(v, (int, float, np.number)) for v in ends):
            continue
        low, high = float(min(ends)), float(max(ends))
        margin = 0.05 * ((high - low) or abs(high) or 1)
        for name, end, extreme in ((f"{axis}_min", low - margin, min), (f"{axis}_max", high + margin, max)):
            if name in given or getattr(properties[axis], f"plot_{name[-3:]}") is not None:
                continue
            if widen:
                current = column_kwargs.get(name)
                column_kwargs[name] = end if current is None else extreme(current, end)
            else:
                column_kwargs[name] = end


def _include_clipped_bars(column_kwargs: dict[str, Any], properties: dict, given: set[str]) -> None:
    """The bars that go to infinity and are clipped to a value (spread_clip) must fit in the axes: the limits that were
    not given and that the column does not define are moved to include them."""
    for plds in column_kwargs["pds_by_group_name"].values():
        for pld in plds:
            extent = pld.clipped_extent() if isinstance(pld, draw.ErrorLines) else None
            if extent is None:
                continue
            axis = "y" if pld.vertical else "x"
            low, high = column_kwargs[f"{axis}_min"], column_kwargs[f"{axis}_max"]
            margin = 0.03 * (max(high, extent[1]) - min(low, extent[0]))
            if extent[0] < low and f"{axis}_min" not in given and properties[axis].plot_min is None:
                column_kwargs[f"{axis}_min"] = extent[0] - margin
            if extent[1] > high and f"{axis}_max" not in given and properties[axis].plot_max is None:
                column_kwargs[f"{axis}_max"] = extent[1] + margin


def _save_target_table(path: str, summary_df: pd.DataFrame, column_pair: Sequence[str], render_mode: str,
                       center: str = "mean") -> None:
    """The analysis table of a line plot with targets: one row per group and target, also those without rows. The ends
    of the spread bars are included, if they are drawn."""
    x_name, y_name = column_pair
    rows = []
    for _, row in summary_df.iterrows():
        plds = row[f"{repr(column_pair)}_render-{render_mode}"]
        for point in plds[0].target_report["points"]:
            values = {"group": row["group_label"], "target": point["target"], "rows": point["rows"]}
            for axis, name in (("x", x_name), ("y", y_name)):
                values[f"{name}_{'avg' if center == 'mean' else center}"] = point[f"{axis}_avg"]
                values[f"{name}_std"] = point[f"{axis}_std"]
                values.update({f"{name}_{end}": point[f"{axis}_{end}"]
                               for end in ("low", "high") if f"{axis}_{end}" in point})
            rows.append(values)
    pd.DataFrame(rows).to_csv(path, index=False)


@enb.config.aini.managed_attributes
class TwoNumericAnalyzer(Analyzer):
    """Analyze pairs of columns containing scalar, numeric values. Compute
    basic statistics and produce a scatter plot based on the obtained data.

    As opposed to ScalarNumericAnalyzer, target_columns should be an iterable
    of tuples with 2 column names (other elements are ignored). When
    applicable, the first column in each tuple is considered the x column,
    and the second the y column.
    """
    _ini_section = "enb.analysis.TwoNumericAnalyzer"
    # Common analyzer attributes:
    valid_render_modes = {"scatter", "line"}
    selected_render_modes = set(valid_render_modes)
    plot_title = None
    title_y = None
    show_count = True
    show_global = False
    main_marker_size = 5
    show_x_std = True
    show_y_std = True
    main_alpha = 0.5
    secondary_alpha = 0.5
    semilog_y_min_bound = 1e-5
    main_line_width = 2
    secondary_line_width = 1
    common_group_scale = True
    combine_groups = True
    show_legend = True

    # Specific analyzer attributes:
    # If True, individual data points are shown
    show_individual_samples = True
    # If True, markers of the same group in the exact same x position are
    # grouped into a single one with the average y value. Applies only in the
    # 'line' render mode.
    average_identical_x = False
    # If True, a line displaying linear regression is shown in the 'scatter'
    # render mode
    show_linear_regression = False

    # The next three apply only in the 'line' render mode. If targets or target_param is given, each group has one
    # point per target, at the mean x and y of its rows, with bars for their standard deviation (show_x_std and
    # show_y_std), and the rows themselves if show_individual_samples.
    # List of values of x (e.g., target bit rates): the point of each one gathers the rows within the tolerance.
    targets = None
    # Largest distance to a target: a number in the units of x, or a percentage of the target, e.g. "10%"
    tolerance = None
    # Name of a task parameter (in param_dict) or of a column: the rows are gathered by its value, without tolerance.
    # With targets too, only those values are plotted.
    target_param = None

    # Spread bars, instead of those of one standard deviation: "minmax" (from the smallest to the largest sample),
    # "iqr" (from the 25% to the 75% quantile) or a pair of quantiles such as (0.05, 0.95). They go through the point
    # of each group ('scatter') or through each point of the lines ('line': rows with the same x, or targets and
    # target_param). Infinite samples count: see spread_clip.
    x_spread = None
    y_spread = None
    # Statistic of the point that the bars go through: "mean" or "median"
    center = "mean"
    # Where the bars that go to infinity end: None (the edge of the axes, with an arrow head), a number (the upper
    # end) or a pair (low, high)
    spread_clip = None
    # What to draw for each group: None, or a dict group name (or "*", the rest) -> "markers", "line" or "both"
    draw_as = None
    # Labels of the groups that have several columns (raw name -> readable one), for draw_as
    _group_display = None

    def parsed_spread(self, axis: str) -> tuple | None:
        """The (checked) x_spread or y_spread, according to `axis` ("x" or "y"), see _spread.parse_spread."""
        return _spread.parse_spread(getattr(self, f"{axis}_spread"), f"{axis}_spread")

    def aggregates(self) -> bool:
        """True if an option needs each point to be computed from its rows (spreads or a center that is not the
        mean)."""
        return self.x_spread is not None or self.y_spread is not None or self.center != "mean"

    def draw_mode(self, group_label: object, default: str) -> str:
        """What draw_as says about the group: "markers", "line" or "both" (default if it says nothing)."""
        draw_as = self.draw_as or {}
        names = {str(group_label), str((self._group_display or {}).get(str(group_label), group_label))}
        for name, mode in draw_as.items():
            if name != "*" and str(name) in names:
                return mode
        return draw_as.get("*", default)

    def _check_overlay_options(self, request, modes: set) -> None:
        """Raise a ValueError if the spread, center or draw_as options are not valid for this request."""
        errors = _spread.option_errors({name: getattr(self, name)
                                        for name in ("x_spread", "y_spread", "center", "spread_clip", "draw_as")})
        if errors:
            raise ValueError(" ".join(errors))
        group_by = request.group_by
        family = bool(group_by) and not isinstance(group_by, str) and is_family_grouping(group_by)
        if "line" in modes and self.x_spread is not None and not self.uses_targets() and not family:
            raise ValueError("x_spread in a line needs targets= or target_param=: the rows with the same x are one point "
                             "of the line and have no spread in x. E.g. target_param=\"step\" makes a point of the rows "
                             "of each value of that column or task parameter.")
        draw_as = _spread.parse_draw_as(self.draw_as)
        if not draw_as:
            return
        levels = _GroupLevels.of(request.full_df, group_by,
                                 request.render_kwargs.get("group_label_separator", ", "))
        if levels is not None:
            # (accumulated: several requests of one analyzer are normalized before any of them is drawn)
            self._group_display = {**(self._group_display or {}), **levels.display}
            names = [*levels.display.values(), *levels.display]
        elif isinstance(group_by, str) and group_by in request.full_df.columns:
            names = [str(v) for v in request.full_df[group_by].dropna().unique()]
        elif family:
            names = [f.label for f in group_by]
        elif group_by is None:
            names = [self.global_group_name]
        else:
            return
        if self.show_global if request.show_global is None else request.show_global:
            names.append(self.global_group_name)
        _spread.check_group_names(draw_as, names)

    def uses_targets(self) -> bool:
        """True if the lines have one point per target (`targets` or `target_param`)."""
        return self.targets is not None or self.tolerance is not None or self.target_param is not None

    def _normalize_request(self, request) -> None:
        """In the line mode, keep the rows of the task families (if group_by has them), and with targets, check them and
        add to the dataframe what the gathering of the rows needs."""
        modes = request.selected_render_modes
        modes = {modes} if isinstance(modes, str) else set(self.selected_render_modes if modes is None else modes)
        if "line" in modes:
            if self.uses_targets():
                errors = _points.option_errors(self.targets, self.tolerance, self.target_param)
                if errors:
                    raise ValueError(" ".join(errors))
                if self.target_param is not None:
                    request.full_df = request.full_df.assign(
                        **{_points.KEY_COLUMN: _points.parameter_values(request.full_df, self.target_param)})
            group_by = request.group_by
            if group_by and not isinstance(group_by, str) and is_family_grouping(group_by) \
                    and "task_name" in request.full_df.columns:
                request.full_df = _rows_of_families(request.full_df, group_by)
        super()._normalize_request(request)
        self._check_overlay_options(request, modes)

    def _needed_columns(self, request) -> set[str] | None:
        columns = super()._needed_columns(request)
        if columns is not None and _points.KEY_COLUMN in request.full_df.columns:
            columns.add(_points.KEY_COLUMN)
        return columns

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        # Update common rendering kwargs, including the 'pds_by_group_name'
        # entry with the data to be plotted
        column_kwargs = super().update_render_kwargs_one_case(
            column_selection=column_selection, reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df, output_plot_dir=output_plot_dir,
            group_by=group_by, column_to_properties=column_to_properties,
            show_global=show_global, show_count=show_count,
            **column_kwargs)

        # Combine samples in the same x position (declared plots and plots with targets gather their rows when the
        # plottable data are made, with their spread)
        if self.average_identical_x and render_mode == "line" and self._declared is None and not self.uses_targets() \
                and not self.aggregates():
            # pylint: disable=unused-variable
            for group_name, group_pds in column_kwargs[
                "pds_by_group_name"].items():
                for plottable_data in group_pds:
                    x_to_ylist = collections.defaultdict(list)
                    for x_value, y_value in zip(
                            plottable_data.x_values, plottable_data.y_values):
                        x_to_ylist[x_value].append(y_value)

                    plottable_data.x_values = sorted(x_to_ylist.keys())
                    plottable_data.y_values = [
                        sum(x_to_ylist[x]) / len(x_to_ylist[x])
                        for x in plottable_data.x_values]

        # Update global x and y labels
        try:
            x_column_name, y_column_name = column_selection
        except TypeError as ex:
            raise SyntaxError(
                f"Passed invalid column selection to {self.__class__.__name__}: "
                f"{repr(column_selection)}") from ex
        x_column_properties = _column_properties(column_to_properties, x_column_name)
        y_column_properties = _column_properties(column_to_properties, y_column_name)

        if "global_x_label" not in column_kwargs:
            column_kwargs["global_x_label"] = \
                x_column_properties.label + \
                (f" difference vs. {reference_group}"
                 if reference_group and "scatter" in self.selected_render_modes else "")
        if "global_y_label" not in column_kwargs:
            column_kwargs["global_y_label"] = \
                y_column_properties.label + \
                (f" difference vs. {reference_group}"
                 if reference_group else "")

        given_limits = set(column_kwargs)
        properties = {"x": x_column_properties, "y": y_column_properties}
        if render_mode == "line" and self.uses_targets():
            self._report_targets(column_kwargs, x_column_name, y_column_name)
            # The axes show the points and their bars, not the rows that are left out
            _set_limits_to_data(column_kwargs, properties, given_limits, widen=False)

        # Calculate axis limits
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, x_column_name, "x",
                                 is_difference=bool(reference_group) and "scatter" in self.selected_render_modes)
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, y_column_name, "y",
                                 is_difference=bool(reference_group))

        if render_mode == "line" and self._declared is not None and not self.uses_targets():
            # Room for the bars of the rows with the same x
            _set_limits_to_data(column_kwargs, properties, given_limits, widen=True)
        _include_clipped_bars(column_kwargs, properties, given_limits)

        if len(summary_df) >= 5 and "group_row_margin" not in column_kwargs:
            column_kwargs["group_row_margin"] = 0.2 * len(summary_df)

        return column_kwargs

    def _report_targets(self, column_kwargs: dict[str, Any], x_column_name: str, y_column_name: str) -> None:
        """Say which rows and targets are not in the figure, and remove from it the groups without any point."""
        plds_by_group = column_kwargs["pds_by_group_name"]
        reports = {name: plds[0].target_report for name, plds in plds_by_group.items() if plds}
        # The rows of the group with all of them (show_global) are not counted twice
        counted = {name: report for name, report in reports.items()
                   if len(reports) == 1 or name != self.global_group_name}
        lines = _points.report_lines(counted, self.target_param)
        empty = [name for name, report in reports.items() if not any(p["rows"] for p in report["points"])]
        criterion = f"target_param={self.target_param!r}" if self.target_param is not None \
            else f"targets={_points.target_list(self.targets)}, tolerance={self.tolerance!r}"
        title = f"Line of {y_column_name!r} vs {x_column_name!r} with {criterion}"
        if len(empty) == len(reports):
            raise ValueError(f"{title}: there is no point to plot. " + " ".join(lines))
        if lines:
            enb.logger.warn("\n  - ".join([f"{title}:"] + lines))
        column_kwargs["pds_by_group_name"] = {k: v for k, v in plds_by_group.items() if k not in empty}
        if column_kwargs.get("group_name_order"):
            column_kwargs["group_name_order"] = [n for n in column_kwargs["group_name_order"] if n not in empty]

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> TwoNumericSummary:
        # pylint: disable=too-many-arguments
        return _new_summary(TwoNumericSummary, self, full_df, target_columns, reference_group, group_by,
                            include_all_group)

    def save_analysis_tables(self, group_by: _GroupBy | None, reference_group: str | tuple | None,
                             selected_render_modes: str | Collection[str] | None, summary_df: pd.DataFrame,
                             summary_table: AnalyzerSummary, target_columns: _Columns,
                             column_to_properties: _ColumnToProperties | None, **render_kwargs) -> None:
        """Save csv and tex files into enb.config.options.analysis_dir that
        summarize the results of one target_columns element. If
        enb.config.options.analysis_dir is None or empty, no analysis is
        performed.

        By default, the CSV contains the min, max, avg, std, and median of
        each group. Subclasses may overwrite this behavior.
        """
        # pylint: disable=too-many-arguments,too-many-locals
        for render_mode in selected_render_modes:
            if render_mode == "scatter":
                super().save_analysis_tables(
                    group_by=group_by,
                    reference_group=reference_group,
                    selected_render_modes={render_mode},
                    summary_df=summary_df,
                    summary_table=summary_table,
                    target_columns=target_columns,
                    column_to_properties=column_to_properties,
                    **render_kwargs)
            elif options.analysis_dir:
                for column_pair in target_columns:
                    analysis_output_path = _analysis_csv_path(
                        self, [column_pair], group_by, reference_group, render_mode)
                    os.makedirs(os.path.dirname(analysis_output_path),
                                exist_ok=True)
                    if self.uses_targets():
                        _save_target_table(analysis_output_path, summary_df, column_pair, render_mode, self.center)
                        continue
                    with open(analysis_output_path, "w", encoding="utf-8") \
                            as analysis_file:
                        for _, row in summary_df.iterrows():
                            group_name = row["group_label"]
                            x_values = row[f"{repr(column_pair)}" \
                                           f"_render-{render_mode}"][0].x_values
                            y_values = row[f"{repr(column_pair)}" \
                                           f"_render-{render_mode}"][0].y_values
                            analysis_file.write(
                                ",".join([group_name, column_pair[0]]
                                         + [str(x) for x in x_values])
                                + "\n")
                            analysis_file.write(
                                ",".join(["", column_pair[1]]
                                         + [str(y) for y in y_values])
                                + "\n")


class TwoNumericSummary(ScalarNumericSummary):
    """Summary table used in TwoNumericAnalyzer.

    For this class, target_columns must be a list of tuples, each tuple
    containing two column name, corresponding to x and y, respectively.
    Scalar analysis is provided on each column individually, as well as basic
    correlation metrics for each pair of columns.
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None,
                 include_all_group: bool | None) -> None:
        # pylint: disable=too-many-arguments,non-parent-init-called
        # pylint: disable=super-init-not-called
        AnalyzerSummary.__init__(
            self=self, analyzer=analyzer, full_df=full_df,
            target_columns=target_columns, reference_group=reference_group,
            group_by=group_by, include_all_group=include_all_group)
        self.apply_reference_bias()
        import scipy.stats  # pylint: disable=import-outside-toplevel

        # Add columns that compute the summary information
        self.column_to_stat_description = {}
        self.column_to_xmin_xmax = {}
        for x_y_names in target_columns:
            for column_name in x_y_names:
                _check_target_column(column_name, full_df, target_columns)
                if column_name in self.column_to_xmin_xmax:
                    continue
                self.add_scalar_description_columns(column_name=column_name)

                if len(full_df) == 1 or len(full_df[column_name].unique()) == 1:
                    self.column_to_xmin_xmax[column_name] = (
                        full_df[column_name].iloc[0], full_df[column_name].iloc[0])
                else:
                    try:
                        finite_series = full_df[column_name].replace(
                            [np.inf, -np.inf], np.nan, inplace=False).dropna()
                        self.column_to_xmin_xmax[
                            column_name] = scipy.stats.describe(
                            finite_series.values).minmax
                    except FloatingPointError as ex:
                        enb.logger.error(f"column_name={column_name}")
                        enb.logger.error(
                            f"full_df[column_name].values={full_df[column_name].values}")
                        raise ex

            self.add_twoscalar_description_columns(column_names=x_y_names)

        self.move_render_columns_back()

    def apply_reference_bias(self) -> None:
        """If a reference group is selected, subtract the reference_group's
        average values from all groups, so that reference_group becomes the baseline.

        The scatter and line render modes cannot be simultaneously selected
        if a reference group is selected, since the bias is applied differently
        for each mode.
        """
        if self.reference_group is not None and self.analyzer.uses_targets() \
                and "line" in self.analyzer.selected_render_modes:
            raise ValueError("A baseline (reference group) cannot be used with targets nor target_param.")
        if self.reference_group is not None:
            if self.group_by is None:
                raise ValueError(
                    f"Cannot use a not None reference_group if group_by is None "
                    f"(here is {repr(self.reference_group)})")
            if all(mode in self.analyzer.selected_render_modes for mode in ("line", "scatter")):
                raise ValueError(f"{self.analyzer.__class__.__name__} does not support using a "
                                 f"reference group (here {self.reference_group}) "
                                 f"simultaneously for the 'line' and 'scatter' render modes. "
                                 f"Please run this analyzer twice, "
                                 f"once for 'line' and another for 'scatter', "
                                 f"if both are needed.")

            if "scatter" in self.analyzer.selected_render_modes:
                self.apply_reference_bias_scatter()
            elif "line" in self.analyzer.selected_render_modes:
                self.apply_reference_bias_line()
            else:
                raise ValueError(
                    f"Unsupported render mode(s) {self.analyzer.selected_render_modes} "
                    f"in {self.analyzer.__class__.__name__}.")
        else:
            self.reference_avg_by_column = None

    def apply_reference_bias_line(self) -> None:
        """Make the reference group the baseline (if one is selected).
        For each x value, subtract the reference group's average value of each y column.

        All groups must share their x values, i.e., must be x-aligned, or a ValueError
        is raised.

        Each y-column can only be used with one x-column, or a ValueError is raised.
        """
        if self.reference_group is None:
            return
        if "line" not in self.analyzer.selected_render_modes:
            raise ValueError("This method is meant to be called for the scatter render mode,"
                             f"but {self.analyzer.selected_render_modes=}")
        self.reference_df = self.reference_df.copy()

        for group_label, group_df in self.split_groups():
            if group_label == self.reference_group:
                # Keys are the y-column names that have been processed. Values
                # are the corresponding x-columns for each y-column
                # (each y-column can only be used with one x-column)
                processed_y_to_x_columns = dict()
                reference_count_by_xvalue = dict()
                for x_column, y_column in self.target_columns:
                    if y_column in processed_y_to_x_columns:
                        if processed_y_to_x_columns[y_column] != x_column:
                            raise ValueError(
                                "Each y-column can only be used with one x-column."
                                f"However, {repr(y_column)} was used for "
                                f"{repr(x_column)} and {repr(processed_y_to_x_columns[y_column])}")
                        continue
                    processed_y_to_x_columns[y_column] = x_column

                    for x_value in group_df[x_column].unique():
                        reference_filtered_df = group_df.loc[group_df[x_column] == x_value]
                        reference_filtered_df = reference_filtered_df.loc[
                            reference_filtered_df[y_column].notna()]
                        reference_count_by_xvalue[(x_column, x_value)] = len(reference_filtered_df)
                        self.reference_df.loc[self.reference_df[x_column] == x_value, y_column] \
                            -= reference_filtered_df[y_column].mean()

                warning_shown = False
                for target_group_label, target_group_df in self.split_groups():
                    for y_column, x_column in processed_y_to_x_columns.items():
                        for x_value in target_group_df[x_column].unique():
                            target_filtered_df = target_group_df[
                                target_group_df[x_column] == x_value].notna()
                            target_count = len(target_filtered_df)
                            if not warning_shown and target_count != reference_count_by_xvalue[
                                (x_column, x_value)]:
                                enb.logger.warn(
                                    "Warning: when applying group reference bias, it was found that "
                                    f"group {repr(target_group_label)} contained {target_count} elements "
                                    f"for {x_column}={x_value} but the reference group ({self.reference_group}) "
                                    f"contained {reference_count_by_xvalue[(x_column, x_value)]}. This message is shown "
                                    f"only once per call: other columns and/or x values might have the same "
                                    f"problem.")

                break
        else:
            found_groups_str = ','.join(
                repr(label) for label, _ in self.split_groups(
                    reference_df=self.reference_df,
                    include_all_group=self.include_all_group))
            raise ValueError(f"Cannot find {self.reference_group} "
                             f"among defined groups ({found_groups_str})")

    def apply_reference_bias_scatter(self) -> None:
        """Subtract the reference group's average value of all requested x and y columns.
        """
        if self.reference_group is None:
            return
        if "scatter" not in self.analyzer.selected_render_modes:
            raise ValueError("This method is meant to be called for the scatter render mode,"
                             f"but {self.analyzer.selected_render_modes=}")

        for group_label, group_df in self.split_groups():
            if group_label == self.reference_group:
                target_columns = set()
                for column1, column2 in self.target_columns:
                    target_columns.add(column1)
                    target_columns.add(column2)

                self.reference_avg_by_column = {
                    column:
                        group_df[group_df[column].notna()][column].mean()
                    for column in target_columns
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

    def add_twoscalar_description_columns(self, column_names: Sequence[str]) -> None:
        """Add columns that compute several statistics considering two
        columns jointly, e.g., their correlation.
        """
        for descriptor in ["pearson_correlation", "pearson_correlation_pvalue",
                           "spearman_correlation",
                           "spearman_correlation_pvalue",
                           "linear_lse_slope", "linear_lse_intercept"]:
            column_properties = enb.tables.ColumnProperties(
                name=f"{column_names[0]}_{column_names[1]}_{descriptor}",
                label=f"{descriptor[:1].upper() + descriptor[1:]} "
                      f"for {column_names[0]}, {column_names[1]}".replace(
                    "_", " "))
            self.add_column_function(
                self,
                fun=functools.partial(self.set_twoscalar_description,
                                      column_selection=column_names),
                column_properties=column_properties)

    def set_twoscalar_description(self, *args, **kwargs):
        """Set basic descriptive statistics for the target column
        """
        _self, group_label, row = args
        x_column_name, y_column_name = kwargs["column_selection"]

        def compute() -> dict[str, float]:
            full_series_x = _self.label_to_df[group_label][x_column_name]
            finite_series_x = self.remove_nans(full_series_x)
            full_series_y = _self.label_to_df[group_label][y_column_name]
            finite_series_y = self.remove_nans(full_series_y)
            import scipy.stats  # pylint: disable=import-outside-toplevel
            with warnings.catch_warnings():
                warnings.filterwarnings("error")
                try:
                    pearson = scipy.stats.pearsonr(finite_series_x, finite_series_y)
                    spearman = scipy.stats.spearmanr(finite_series_x, finite_series_y)
                    lr_results = scipy.stats.linregress(finite_series_x, finite_series_y)
                    return dict(
                        pearson_correlation=pearson[0], pearson_correlation_pvalue=pearson[1],
                        spearman_correlation=spearman[0], spearman_correlation_pvalue=spearman[1],
                        linear_lse_slope=lr_results.slope, linear_lse_intercept=lr_results.intercept)
                except (RuntimeWarning, FloatingPointError, ValueError) as ex:
                    enb.logger.debug(
                        f"{self.__class__.__name__}: "
                        f"Cannot set correlation metrics for "
                        f"({x_column_name=}, {y_column_name=}, {group_label=}): "
                        f"{repr(ex)}")
                    return dict.fromkeys(
                        ("pearson_correlation", "pearson_correlation_pvalue", "spearman_correlation",
                         "spearman_correlation_pvalue", "linear_lse_slope", "linear_lse_intercept"),
                        float("inf"))

        stats = _self.cached_statistics("two", group_label, [x_column_name, y_column_name], compute)
        for name, value in stats.items():
            row[f"{x_column_name}_{y_column_name}_{name}"] = value

    def _target_plds(self, group_df: pd.DataFrame, x_column_name: str, y_column_name: str) -> list:
        """The line of a group with one point per target. The line has the attribute `target_report`, with what
        :func:`enb.analysis.analyzers._points.gather` found."""
        analyzer = self.analyzer
        if analyzer.target_param is None:
            keys = None
            targets = sorted(set(_points.target_list(analyzer.targets)))
        else:
            keys = group_df[_points.KEY_COLUMN]
            targets = _points.parameter_targets(self.reference_df[_points.KEY_COLUMN], analyzer.targets)
        gathered = _points.gather(group_df[x_column_name], group_df[y_column_name], targets,
                                  tolerance=analyzer.tolerance, keys=keys, center=analyzer.center,
                                  spreads=(analyzer.parsed_spread("x"), analyzer.parsed_spread("y")))
        plds = _point_plds(analyzer, gathered)
        plds[0].target_report = {k: v for k, v in gathered.items() if k != "rows"}
        return plds

    def _sample_line(self, x_series: pd.Series, y_series: pd.Series, mode: str) -> draw.LineData:
        """The line of a group of a scatter plot that draw_as draws as "line" or "both": through its samples (those with
        finite x and y), sorted by x."""
        pairs = sorted((float(x), float(y)) for x, y in zip(x_series.values, y_series.values)
                       if np.isfinite(x) and np.isfinite(y))
        line = _line_of_points(self.analyzer, [x for x, _ in pairs], [y for _, y in pairs])
        if mode == "line":
            line.marker = "None"
        return line

    def _scatter_plds(self, group_df: pd.DataFrame, row: dict, x_column_name: str, y_column_name: str) -> list:
        """The markers of a group of a scatter plot: its point (mean or median), its samples and its bars."""
        analyzer = self.analyzer
        aggregated = analyzer.aggregates()
        # A plot declared without standard deviations is one point per row, without the average
        average = analyzer._declared is None or analyzer.show_x_std or analyzer.show_y_std \
            or not analyzer.show_individual_samples or aggregated
        point, sides = [], []
        for axis, name, shown in (("x", x_column_name, analyzer.show_x_std), ("y", y_column_name, analyzer.show_y_std)):
            spread = analyzer.parsed_spread(axis)
            if aggregated:
                center, low, high = _spread.center_and_ends(
                    group_df[name].values, spread or (("std",) if shown else None), analyzer.center)
                point.append(center)
                sides.append(None if low is None else _sides(center, low, high))
            else:
                point.append(row[f"{name}_avg"])
                sides.append((row[f"{name}_std"], row[f"{name}_std"]) if shown else None)
        finite = not aggregated or all(math.isfinite(v) for v in point)
        if not finite:
            enb.logger.warn(f"The point of {str(row['group_label'])!r} has no finite value and is not drawn.")

        plds = []
        if average and finite:
            plds.append(draw.ScatterData(x_values=[point[0]], y_values=[point[1]], alpha=analyzer.main_alpha,
                                         marker_size=5 * analyzer.main_marker_size))
        if analyzer.show_individual_samples:
            plds.append(draw.ScatterData(
                x_values=group_df[x_column_name].values, y_values=group_df[y_column_name].values,
                alpha=analyzer.main_alpha,
                marker_size=5 * (analyzer.secondary_marker_size if average else analyzer.main_marker_size),
                extra_kwargs=dict(linewidths=0)))
        for side, vertical in zip(sides, (False, True)):
            if side is not None and finite:
                plds.append(_bars(analyzer, [point[0]], [point[1]], [side[0]], [side[1]], vertical))
        return plds

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Column-setting function that computes a list of
        `enb.analysis.draw.Element elements` for this case (group, column,
        render_mode).

        See `enb.analysis.AnalyzerSummary.compute_plottable_data_one_case`
        for additional information.
        """
        # pylint: disable=too-many-locals,too-many-locals,too-many-branches
        _self, group_label, row = args
        group_df = self.label_to_df[group_label]
        x_column_name, y_column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        reference_group = kwargs["reference_group"]
        x_column_series = group_df[x_column_name]
        y_column_series = group_df[y_column_name]
        _check_render_mode(_self.analyzer, render_mode)

        plds_this_case = []
        if render_mode == "scatter":
            mode = _self.analyzer.draw_mode(group_label, "markers")
            if mode == "markers":
                plds_this_case.extend(self._scatter_plds(group_df, row, x_column_name, y_column_name))
            else:
                plds_this_case.append(self._sample_line(x_column_series, y_column_series, mode))
            if _self.analyzer._declared is not None and _self.analyzer._declared.fit:
                fit = _linear_fit(x_column_series, y_column_series,
                                  alpha=0.9, line_width=1.2 * _self.analyzer.secondary_line_width)
                if fit is not None:
                    fit.show_r = _self.analyzer._declared.show_r
                    plds_this_case.append(fit)
            elif self.analyzer.show_linear_regression:
                x_min, x_max = row[f"{x_column_name}_min"], row[
                    f"{x_column_name}_max"]
                slope = row[f"{x_column_name}_{y_column_name}_linear_lse_slope"]
                intercept = row[
                    f"{x_column_name}_{y_column_name}_linear_lse_intercept"]

                if any(not math.isfinite(x) for x in (
                        slope, intercept, x_min, x_max)):
                    x_values = []
                    y_values = []
                else:
                    x_values = [x_min, x_max]
                    y_values = [intercept + slope * x for x in (x_min, x_max)]
                plds_this_case.append(draw.LineData(
                    x_values=x_values, y_values=y_values,
                    marker_size=0, alpha=_self.analyzer.secondary_alpha,
                    line_width=_self.analyzer.secondary_line_width))
        elif render_mode == "line":
            if self.group_by == "family_label":
                # If available, the task families given in kwargs are used
                try:
                    group_by = kwargs["task_families"]
                except KeyError:
                    group_by = self.group_by
            else:
                group_by = self.group_by

            aggregated = _self.analyzer.aggregates()
            if _self.analyzer.uses_targets():
                plds_this_case.extend(self._target_plds(group_df, x_column_name, y_column_name))
            elif (aggregated or (_self.analyzer._declared is not None and _self.analyzer.average_identical_x)) \
                    and not is_family_grouping(group_by=group_by) \
                    and pd.api.types.is_numeric_dtype(y_column_series):
                plds_this_case.extend(_point_plds(_self.analyzer, _points.same_x(
                    x_column_series, y_column_series, center=_self.analyzer.center,
                    y_spread=_self.analyzer.parsed_spread("y"))))
            elif aggregated and is_family_grouping(group_by=group_by):
                # One point per task of the family, in their order
                current_family = [f for f in group_by if f.label == group_label][0]
                plds_this_case.extend(_point_plds(_self.analyzer, _points.gather(
                    x_column_series, y_column_series, current_family.task_names, keys=group_df["task_name"],
                    center=_self.analyzer.center,
                    spreads=(_self.analyzer.parsed_spread("x"), _self.analyzer.parsed_spread("y"))), sort=False))
            elif is_family_grouping(group_by=group_by):
                # Family line plots look into the task names and produce
                # one marker per task, linking same-family tasks with a line.
                x_values = []
                y_values = []

                current_family = \
                    [f for f in group_by if f.label == group_label][0]
                for task_name in current_family.task_names:
                    task_df = group_df[group_df["task_name"] == task_name]
                    x_values.append(task_df[x_column_name].mean())
                    y_values.append(task_df[y_column_name].mean())
            else:
                # Regular line plots are sorted by x values
                x_values, y_values = zip(*sorted(zip(
                    x_column_series.values, y_column_series.values)))
            if not plds_this_case:
                plds_this_case.append(_line_of_points(_self.analyzer, x_values, y_values))
            mode = _self.analyzer.draw_mode(group_label, "both")
            if mode == "markers":
                plds_this_case[0].extra_kwargs["linestyle"] = "none"
            elif mode == "line":
                plds_this_case[0].marker = "None"
        else:
            raise SyntaxError(
                f"Invalid render mode {repr(render_mode)} not within the "
                f"supported ones for {_self.analyzer.__class__.__name__} "
                f"({repr(_self.analyzer.valid_render_modes)}")

        # Plot the reference lines only once per plot to maintain the desired alpha
        if reference_group is not None and \
                ((group_label == sorted(self.label_to_df.keys())[
                    0] and group_label != reference_group)
                 or (sorted(self.label_to_df.keys())[0] == reference_group
                     and sorted(self.label_to_df.keys())[0] == group_label)):
            if "scatter" in self.analyzer.selected_render_modes:
                plds_this_case.append(draw.VerticalLine(
                    x_position=self.reference_avg_by_column[x_column_name],
                    color="black",
                    alpha=0.3,
                    line_width=1))
                plds_this_case.append(draw.HorizontalLine(
                    y_position=self.reference_avg_by_column[y_column_name],
                    color="black",
                    alpha=0.3,
                    line_width=1))

        return plds_this_case
