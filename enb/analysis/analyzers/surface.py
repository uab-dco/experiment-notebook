#!/usr/bin/env python3
"""Analyzer of a numeric column over two others (surface and contour).
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import difflib
import math
import numbers
import pandas as pd
from enb.analysis.analyzers.base import (Analyzer, _check_render_mode, _check_target_column, _column_label,
    _column_properties, _new_summary, _set_default_axis_limits)
from enb.analysis.analyzers.colormap import ScalarNumeric2DSummary
from enb.tables import clean_column_name
from enb.analysis import draw
import enb

if TYPE_CHECKING:
    from enb.analysis.analyzers.base import _ColumnToProperties, _Columns, _GroupBy
    from typing import Any
    from collections.abc import Sequence


@enb.config.aini.managed_attributes
class ScalarNumeric3DAnalyzer(Analyzer):
    """Analyzer of a numeric column z that depends on two continuous numeric columns x and y (e.g., an efficiency
    profile). `target_columns` is a list of tuples with 3 column names, ``("column_x", "column_y", "column_z")``.

    The render modes are "surface" (a 3D axes, see `kind`) and "contour" (iso-lines in a 2D axes, see `levels` and
    `filled`). The (x, y) samples can lie on a grid or be scattered (they are triangulated); the samples with the
    same (x, y) are replaced by their mean z. With `group_by`, the groups share the axes (surfaces with transparency,
    iso-lines of one color per group) when `combine_groups` is True, except for filled contours, and otherwise
    each group has its own panel.

    The attributes below can be set on the analyzer, in the declarative specs (`enb.Surface("x", "y", "z", kind="wireframe")`)
    and in the `.ini` files.
    """
    _ini_section = "enb.analysis.ScalarNumeric3DAnalyzer"
    valid_render_modes = {"surface", "contour"}
    selected_render_modes = {"surface", "contour"}
    _supports_facets = False
    _supports_splits = False
    combine_groups = True
    show_count = False
    fig_width = 6.0
    fig_height = 5.0
    # Matplotlib colormap of z (color of the surface, filled contours, color bar)
    color_map = "viridis"
    # "surface" mode: "surface" (filled mesh), "wireframe" (mesh lines only) or "scatter" (one 3D point per sample)
    kind = "surface"
    # "surface" mode: elevation and azimuth of the point of view in degrees (None: matplotlib's, 30 and -60)
    elev = None
    azim = None
    # Limits of the z axis and of the colormap (None: the plot_min and plot_max of the z column, or else the range of z)
    z_min = None
    z_max = None
    # "surface" mode: transparency of the surface (None: 0.9 for one group, 0.55 for several groups)
    alpha = None
    # "contour" mode: number of levels, or list of the z values of the levels
    levels = 8
    # "contour" mode: fill the regions between levels with colors (and show a color bar)
    filled = False
    # "contour" mode: write the value of each level on its lines, with this format ("{:g}", "{:.2f}" or "%.2f")
    label_levels = True
    label_format = "{:g}"
    # "contour" mode: mark the position of the samples with small dots
    show_points = False

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        # pylint: disable=too-many-arguments
        column_kwargs = super().update_render_kwargs_one_case(
            column_selection=column_selection, reference_group=reference_group, render_mode=render_mode,
            summary_df=summary_df, output_plot_dir=output_plot_dir, group_by=group_by,
            column_to_properties=column_to_properties, show_global=show_global, show_count=show_count,
            **column_kwargs)
        x_column, y_column, _ = column_selection
        if "global_x_label" not in column_kwargs:
            column_kwargs["global_x_label"] = _column_label(column_to_properties, x_column)
        if "global_y_label" not in column_kwargs:
            column_kwargs["global_y_label"] = _column_label(column_to_properties, y_column)
        # Groups without enough samples to draw have no plottable data
        column_kwargs["pds_by_group_name"] = {name: plds for name, plds in column_kwargs["pds_by_group_name"].items()
                                              if plds}
        if not column_kwargs["pds_by_group_name"]:
            raise ValueError(f"{self.__class__.__name__}: there is nothing to draw for {column_selection} "
                             f"({render_mode} mode): no group has enough finite samples with different (x, y) positions.")
        # The label and limits of the z column (the summary does not see the column properties)
        z_column = column_selection[2]
        z_properties = _column_properties(column_to_properties, z_column)
        z_min = self.z_min if self.z_min is not None else z_properties.plot_min
        z_max = self.z_max if self.z_max is not None else z_properties.plot_max
        for plds in column_kwargs["pds_by_group_name"].values():
            for pld in plds:
                pld.z_label = z_properties.label
                pld.vmin = z_min if z_min is not None else pld.vmin
                pld.vmax = z_max if z_max is not None else pld.vmax
                if isinstance(pld, draw.SurfaceData):
                    pld.z_min, pld.z_max = z_min, z_max
        for size in ("fig_width", "fig_height"):
            if size not in column_kwargs:
                column_kwargs[size] = getattr(self, size)
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, x_column, "x")
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, y_column, "y")
        return column_kwargs

    def check_options(self) -> None:
        """Raise a ValueError if an option of the analyzer has an invalid value."""
        if self.kind not in draw.SurfaceData.valid_kinds:
            close = difflib.get_close_matches(str(self.kind), draw.SurfaceData.valid_kinds, n=1)
            raise ValueError(f"Invalid kind={self.kind!r}: it must be one of "
                             f"{', '.join(repr(k) for k in draw.SurfaceData.valid_kinds)}."
                             + (f" Did you mean {close[0]!r}?" if close else ""))
        levels = self.levels
        if isinstance(levels, numbers.Integral):
            valid = levels >= 1
        else:
            try:
                valid = len(levels) >= 1 and all(math.isfinite(float(level)) for level in levels)
            except (TypeError, ValueError):
                valid = False
        if not valid:
            raise ValueError(f"Invalid levels={levels!r}: it must be a positive number of levels or a non-empty "
                             f"list of z values.")

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> ScalarNumeric3DSummary:
        self.check_options()
        for column_selection in target_columns:
            if isinstance(column_selection, str) or len(column_selection) != 3:
                raise ValueError(f"{self.__class__.__name__} needs three columns (x, y, z) per plot, "
                                 f"got {column_selection!r}.")
            for column in column_selection:
                _check_target_column(column, full_df, target_columns)
                if not pd.api.types.is_numeric_dtype(full_df[column].infer_objects()):  # object: e.g. int and float
                    raise ValueError(f"The column {column!r} is not numeric: {self.__class__.__name__} needs "
                                     f"numeric x, y and z columns.")
        return _new_summary(ScalarNumeric3DSummary, self, full_df, target_columns, reference_group, group_by,
                            include_all_group)


class ScalarNumeric3DSummary(ScalarNumeric2DSummary):
    """Compute the numerical summaries and the surfaces and contours of a :class:`ScalarNumeric3DAnalyzer`."""

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Set the plottable data of one group: a :class:`enb.analysis.draw.SurfaceData` ("surface" mode) or a
        :class:`enb.analysis.draw.ContourData` ("contour" mode). A group with too few samples to triangulate has none
        (and a warning says so)."""
        # pylint: disable=too-many-locals
        _self, group_label, row = args
        group_df = _self.label_to_df[group_label]
        x_column, y_column, z_column = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        _check_render_mode(_self.analyzer, render_mode)
        analyzer = _self.analyzer
        # The label and the limits of the z column are completed by the analyzer, which knows its properties
        z_min, z_max = analyzer.z_min, analyzer.z_max
        data_min, data_max = _self.column_to_min_max[z_column]
        common = dict(
            x_values=group_df[x_column].values, y_values=group_df[y_column].values, z_values=group_df[z_column].values,
            z_label=clean_column_name(z_column), color_map=analyzer.color_map,
            vmin=z_min if z_min is not None else data_min, vmax=z_max if z_max is not None else data_max)
        if render_mode == "surface":
            alpha = analyzer.alpha if analyzer.alpha is not None else (0.9 if len(_self.label_to_df) == 1 else 0.55)
            pld = draw.SurfaceData(kind=analyzer.kind, elev=analyzer.elev, azim=analyzer.azim,
                                       z_min=z_min, z_max=z_max, alpha=alpha, **common)
        else:
            pld = draw.ContourData(levels=analyzer.levels, filled=analyzer.filled,
                                       label_levels=analyzer.label_levels, label_format=analyzer.label_format,
                                       show_points=analyzer.show_points, **common)
        needed = 1 if render_mode == "surface" and analyzer.kind == "scatter" else 3
        try:
            if len(pld.finite_points()[0]) < needed:
                raise ValueError(f"only {len(pld.finite_points()[0])} finite sample(s)")
            if needed == 3 and pld.grid() is None:
                pld.triangulation()
        except ValueError as ex:
            enb.logger.warn(f"{_self.analyzer.__class__.__name__}: nothing is drawn for the group {group_label!r} "
                            f"({render_mode} of {z_column!r} over {x_column!r} and {y_column!r}): {ex}")
            row[_column_name] = []
            return
        row[_column_name] = [pld]
