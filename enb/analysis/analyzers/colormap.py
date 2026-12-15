#!/usr/bin/env python3
"""Analyzer of a numeric column over another one, as a colormap.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import numpy as np
import pandas as pd
from enb.analysis.analyzers.base import (Analyzer, AnalyzerSummary, _check_render_mode, _check_target_column,
    _column_label, _new_summary)
from enb.analysis.analyzers.scalar import ScalarNumericAnalyzer, ScalarNumericSummary
from enb.analysis import draw
import enb

if TYPE_CHECKING:
    from enb.analysis.analyzers.base import _ColumnToProperties, _Columns, _GroupBy
    from typing import Any
    from collections.abc import Sequence


@enb.config.aini.managed_attributes
class ScalarNumeric2DAnalyzer(ScalarNumericAnalyzer):
    """Analyzer able to process scalar numeric values located on an (x, y) plane.
    The target_columns parameter must be an iterable of tuples with
    3 elements, containing the columns with the x, y and data coordinates,
    e.g., ("column_x", "column_y", "column_data").

    Each of the three columns must contain scalar numerical data and are treated as such.

    In order to do something similar but with categorical (string) x and y axis
    (e.g., to display a table of numerical means indexed by corpus and task label)
    please see the ScalarTwoGroupAnalyzer class.
    """
    _ini_section = "enb.analysis.ScalarNumeric2DAnalyzer"

    bin_count = 50
    valid_render_modes = {"colormap"}
    _supports_facets = False
    _supports_splits = False
    selected_render_modes = {"colormap"}
    x_tick_format_str = "{:.2f}"
    y_tick_format_str = "{:.2f}"
    color_map = "inferno"
    no_data_color = (1, 1, 1, 0)
    bad_data_color = "magenta"

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        # pylint: disable=too-many-statements
        column_kwargs = Analyzer.update_render_kwargs_one_case(
            self, column_selection=column_selection,
            reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df,
            output_plot_dir=output_plot_dir,
            group_by=group_by,
            column_to_properties=column_to_properties,
            show_global=show_global,
            show_count=show_count,
            **column_kwargs)

        if "global_x_label" not in column_kwargs:
            column_kwargs["global_x_label"] = _column_label(column_to_properties, column_selection[0])

        if "global_y_label" not in column_kwargs:
            column_kwargs["global_y_label"] = None

        if render_mode == "colormap":
            for group_name, plds in column_kwargs["pds_by_group_name"].items():
                # p and pd are Element instances
                for plottable_data in (pld for pld in plds if
                                       isinstance(pld, draw.MatrixData)):
                    plottable_data.colormap_label = _column_label(column_to_properties, column_selection[2])

            histogram_pds = list(
                p for group_name, plds in
                column_kwargs["pds_by_group_name"].items()
                for p in plds if isinstance(p, draw.MatrixData))
            assert histogram_pds

            h2d = histogram_pds[0]

            if "x_tick_list" not in column_kwargs:
                column_kwargs["x_tick_list"] = list(h2d.x_values)
                column_kwargs["x_tick_label_list"] = [
                    self.x_tick_format_str.format(e) for e in h2d.x_edges]
                if len(column_kwargs["x_tick_label_list"]) > 5:
                    column_kwargs["x_tick_list"] = [
                        h2d.x_values[0],
                        0.5 * (h2d.x_values[0] + h2d.x_values[-1]),
                        h2d.x_values[-1],
                    ]
                    column_kwargs["x_tick_label_list"] = [
                        self.x_tick_format_str.format(e) for e in (
                            h2d.x_edges[0],
                            0.5 * (h2d.x_edges[0] + h2d.x_edges[-1]),
                            h2d.x_edges[-1])]

            if "y_tick_list" not in column_kwargs:
                column_kwargs["y_tick_list"] = list(h2d.y_values)
                column_kwargs["y_tick_label_list"] = [
                    self.y_tick_format_str.format(e) for e in h2d.y_edges]
                if len(column_kwargs["y_tick_label_list"]) > 5:
                    column_kwargs["y_tick_list"] = [
                        h2d.y_values[0],
                        0.5 * (h2d.y_values[0] + h2d.y_values[-1]),
                        h2d.y_values[-1],
                    ]
                    column_kwargs["y_tick_label_list"] = [
                        self.y_tick_format_str.format(e) for e in (
                            h2d.y_edges[0],
                            0.5 * (h2d.y_edges[0] + h2d.y_edges[-1]),
                            h2d.y_edges[-1])]

            if "x_min" not in column_kwargs:
                column_kwargs["x_min"] = -0.5
            if "x_max" not in column_kwargs:
                column_kwargs["x_max"] = h2d.x_values[-1]
            if "y_min" not in column_kwargs:
                column_kwargs["y_min"] = -0.5
            if "y_max" not in column_kwargs:
                column_kwargs["y_max"] = h2d.y_values[-1]
            column_kwargs["x_tick_label_angle"] = 90

            column_kwargs["left_y_label"] = True

            y_column_label = _column_label(column_to_properties, column_selection[1])

            if not column_kwargs["combine_groups"] and len(
                    column_kwargs["pds_by_group_name"]) > 1:
                for group_name, pds in column_kwargs[
                    "pds_by_group_name"].items():
                    for plottable_data in (p for p in pds
                                           if isinstance(p,
                                                         draw.MatrixData)):
                        plottable_data.colormap_label = \
                            f"{plottable_data.colormap_label}" \
                            + (
                                f" vs {column_kwargs['y_labels_by_group_name'][reference_group]}"
                                if reference_group is not None and plottable_data.colormap_label else "") \
                            + ("\n" if plottable_data.colormap_label else "") \
                            + f"{column_kwargs['y_labels_by_group_name'][group_name]}"

            # The y_labels_by_group_name key is set to the y label name; the
            # group name is shown to the right of the colorbar.
            column_kwargs["y_labels_by_group_name"] = {
                group_name: y_column_label
                for group_name in column_kwargs["pds_by_group_name"].keys()}

        return column_kwargs

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> ScalarNumeric2DSummary:
        """Dynamically build a SummaryTable instance for scalar value analysis.
        """
        # pylint: disable=too-many-arguments
        return _new_summary(ScalarNumeric2DSummary, self, full_df, target_columns, reference_group, group_by,
                            include_all_group)


class ScalarNumeric2DSummary(ScalarNumericSummary):
    """Compute the numerical summaries for a :class:`ScalarNumeric2DAnalyzer`.
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None,
                 include_all_group: bool | None) -> None:
        # pylint: disable=too-many-arguments,
        # pylint: disable=non-parent-init-called,super-init-not-called
        AnalyzerSummary.__init__(
            self=self,
            analyzer=analyzer, full_df=full_df, target_columns=target_columns,
            reference_group=reference_group, group_by=group_by,
            include_all_group=include_all_group)
        self.column_to_min_max = {}

        for column_tuple in target_columns:
            for column_name in column_tuple:
                _check_target_column(column_name, full_df, target_columns)

                if column_name in self.column_to_min_max:
                    continue

                # Add columns that compute the summary information
                self.add_scalar_description_columns(column_name=column_name)

                # The global dynamic range of all input samples (before grouping), of the differences if there is a
                # baseline: it is the color range of the surfaces and contours
                finite_series = self.reference_df[column_name].replace([np.inf, -np.inf],
                                                             np.nan,
                                                             inplace=False).dropna()
                # min() and max() only: the higher moments of scipy.stats.describe under- or overflow for values
                # of tiny or huge magnitude
                self.column_to_min_max[column_name] = [finite_series.min(), finite_series.max()] \
                    if len(finite_series) > 0 else [None, None]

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
                    # The means of the finite values: an infinite one would leave every difference infinite or
                    # undefined
                    self.reference_avg_by_column = {
                        colum: self.remove_nans(group_df[colum]).mean()
                        for colum in (t[2] for t in self.target_columns)
                    }

                    self.reference_df = self.reference_df.copy()
                    for column, avg in self.reference_avg_by_column.items():
                        self.reference_df[column] -= avg
                    break
            else:
                found_groups_str = ','.join(repr(label) for label, _ in self.split_groups())
                raise ValueError(f"Cannot find {self.reference_group} among defined groups ({found_groups_str})")
        else:
            self.reference_avg_by_column = None

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Column-setting function that computes a list of
        `enb.analysis.draw.Element elements` for this case (group, column,
        render_mode).

        See `enb.analysis.AnalyzerSummary.compute_plottable_data_one_case`
        for additional information.
        """
        if kwargs["render_mode"] == "colormap":
            return self.compute_colormap_plottable_one_case(*args, **kwargs)

        raise ValueError(f"Invalid render mode {kwargs['render_mode']}")

    def compute_colormap_plottable_one_case(self, *args, **kwargs):
        """Compute the list of `enb.analysis.draw.Element elements` for
        a single render mode.
        """
        # pylint: disable=too-many-locals
        _self, group_label, row = args
        group_df = _self.label_to_df[group_label]
        x_column_name, y_column_name, data_column_name = \
            kwargs["column_selection"]
        data_column_label = _column_label(kwargs.get("column_to_properties"), data_column_name)

        render_mode = kwargs["render_mode"]
        data_column_series = group_df[data_column_name].apply(float)
        # The rows without a value are not part of the mean of their bin
        with_value = data_column_series.notna()
        x_column_series = group_df[x_column_name][with_value].apply(float)
        y_column_series = group_df[y_column_name][with_value].apply(float)
        data_column_series = data_column_series[with_value]

        _check_render_mode(_self.analyzer, render_mode)

        # Without any finite x (or y) there is no range: the matrix, which is empty, gets that of numpy
        common_range = np.array(
            [[0.0, 1.0] if None in self.column_to_min_max[name] else list(self.column_to_min_max[name])
             for name in (x_column_name, y_column_name)])

        histogram, x_edges, y_edges = np.histogram2d(
            x=x_column_series, y=y_column_series, density=False,
            range=common_range,
            weights=data_column_series, bins=self.analyzer.bin_count)

        counts, _, _ = np.histogram2d(
            x=x_column_series, y=y_column_series, density=False,
            range=common_range,
            bins=self.analyzer.bin_count)
        histogram /= np.clip(counts, 1, None)
        histogram[counts == 0] = np.nan  # bins without data are not shown (they are not a value of zero)

        try:
            vmin = kwargs["column_to_properties"][data_column_name].plot_min
        except (TypeError, KeyError):
            vmin = None
        try:
            vmax = kwargs["column_to_properties"][data_column_name].plot_max
        except (TypeError, KeyError):
            vmax = None

        row[_column_name] = [draw.MatrixData(
            x_edges=x_edges, y_edges=y_edges, matrix_values=histogram,
            colormap_label=data_column_label,
            vmin=vmin,
            vmax=vmax,
            no_data_color=self.analyzer.no_data_color,
            bad_data_color=self.analyzer.bad_data_color,
            color_map=self.analyzer.color_map)]
