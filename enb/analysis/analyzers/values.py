"""Plots of columns whose cells are not single numbers: true/false values, text, lists and dictionaries.

:class:`CellValueAnalyzer` is used by the plots of :class:`enb.analysis.Analysis` (e.g., :class:`enb.analysis.Histogram`)
when the type of the column requires it. Plots of numbers keep their own analyzers.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

from typing import TYPE_CHECKING
import collections
import dataclasses
import math
import os

import numpy as np
import pandas as pd

import enb
from enb.config import options
from enb.analysis import draw, _inputs
from enb.analysis._inputs import BOOL, DICT, LIST, NUMBER, TEXT, InputTypeError, describe_types
from enb.analysis._plotjob import PlotJob
from enb.analysis.analyzers import _points
from .base import (Analyzer, AnalyzerSummary, PlotRequest, _analysis_csv_path, _column_label, get_groupby_str)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
    from typing import Any

#: Name of the render mode of each kind of plot
MODES = {"scatter": "values_scatter", "line": "values_line", "meanbars": "values_meanbars",
         "boxplot": "values_boxplot", "histogram": "values_histogram", "cdf": "values_cdf",
         "colormap": "values_colormap"}
_PLOT_NAMES = dict(values_scatter="Scatter", values_line="Line", values_meanbars="MeanBars", values_boxplot="Boxplot",
                   values_histogram="Histogram", values_cdf="CDF", values_colormap="Colormap")
_HISTOGRAM_MODES = ("counts", "pairs")
_HISTOGRAM_SHOWS = ("frequency", "sum", "mean")
_HISTOGRAM_STYLES = ("bars", "stacked", "heatmap")
#: Largest number of distinct integers of lists that are counted one by one (without bins= or bin_width=)
_MAX_INTEGER_VALUES = 50


@dataclasses.dataclass
class _Axis:
    """An axis of the plots: numbers are placed at their value, anything else is a label at positions 0, 1, ..."""
    #: None for numbers, else the labels in order
    labels: list | None = None
    #: Sorted distinct values of a numeric axis (empty if there are none or too many to make ticks of them)
    values: list = dataclasses.field(default_factory=list)

    @property
    def categorical(self) -> bool:
        return self.labels is not None

    def position(self, key: object) -> float:
        if self.labels is None:
            return float(key)
        return float(self.labels.index(_label(key)))

    @property
    def positions(self) -> list[float]:
        return [float(i) for i in range(len(self.labels))] if self.categorical else [float(v) for v in self.values]

    @property
    def names(self) -> list[str]:
        if self.categorical:
            return list(self.labels)
        names = [_label(v) for v in self.values]
        # Numbers that differ only after the digits of the short labels are written in full
        return names if len(set(names)) == len(names) else [repr(float(v)) for v in self.values]

    @property
    def finite_values(self) -> list:
        """The values of a numeric axis that have a place on it."""
        return [v for v in self.values if np.isfinite(v)]

    def limits(self, margin: float = 0.08) -> tuple[float, float]:
        if self.categorical:
            return -0.5, len(self.labels) - 0.5
        values = self.finite_values
        if not values:
            return 0.0, 1.0
        low, high = float(min(values)), float(max(values))
        extra = margin * (high - low) if high > low else 0.5
        return low - extra, high + extra

    def ticks(self) -> dict[str, list]:
        """The tick options of the x axis (none for numeric axes with many values: matplotlib chooses them)."""
        if not self.categorical and not (0 < len(self.finite_values) <= 15):
            return {}
        ticks = [(position, name) for position, name in zip(self.positions, self.names) if np.isfinite(position)]
        return dict(x_tick_list=[position for position, _ in ticks], x_tick_label_list=[name for _, name in ticks])


def _label(value: object) -> str:
    """The text of a key or value used as a label."""
    if isinstance(value, (float, np.floating)):
        return f"{value:g}"
    return str(value)


def _is_bool(value: object) -> bool:
    return isinstance(value, (bool, np.bool_))


def _scalar_kind(values: Iterable, what: str, accepted: Sequence[str]) -> str:
    """The type of a collection of values of cells (of lists, or of dictionaries): NUMBER if there are none."""
    found = set()
    for value in values:
        kind = _inputs.value_kind(value)
        if kind not in accepted:
            raise InputTypeError(f"{what} {value!r:.40} is not accepted: they must be {describe_types(accepted)}.")
        found.add(kind)
    if found <= {NUMBER}:
        return NUMBER
    if found == {BOOL}:
        return BOOL
    if found == {NUMBER, BOOL}:
        return NUMBER
    if len(found) > 1:
        raise InputTypeError(f"{what}s mix {describe_types(sorted(found))}: they must be of one type.")
    return next(iter(found))


def _axis_of(keys: Iterable, order: Sequence | None, what: str) -> _Axis:
    """The axis of a collection of keys (or x values), given in order of appearance."""
    distinct = list(dict.fromkeys(keys))
    numeric = bool(distinct) and all(_inputs.value_kind(k) == NUMBER for k in distinct)
    if numeric:
        if order is not None:
            raise ValueError(f"order= gives the order of labels, but the {what} are numbers, which are placed at "
                             f"their value.")
        return _Axis(values=sorted(distinct))
    if distinct and all(_is_bool(k) for k in distinct):
        distinct = sorted(distinct)
    labels = list(dict.fromkeys(_label(k) for k in distinct))
    if order is not None:
        wanted = [_label(k) for k in order]
        unknown = [name for name in wanted if name not in labels]
        if unknown:
            enb.logger.warn(f"order= has {unknown}, which are not {what} of the data ({labels}). Ignoring them.")
        labels = list(dict.fromkeys([name for name in wanted if name in labels] + labels))
    return _Axis(labels=labels)


def _cells(df: pd.DataFrame, column: str) -> list:
    """The values of the column that are not missing."""
    return [value for value in df[column] if not _inputs.is_missing(value)]


def _items(cell: object) -> list[tuple[object, object]]:
    """The (key, value) pairs of a dictionary, or (position, value) of a list, without the missing values."""
    pairs = cell.items() if hasattr(cell, "items") else enumerate(cell)
    return [(key, value) for key, value in pairs if not _inputs.is_missing(value)]


def _number(value: float) -> str:
    """Short text of a value, to be written on the figures."""
    return draw._format_value(value)  # pylint: disable=protected-access


def _percent(value: float) -> str:
    return f"{value:.0%}"


@enb.config.aini.managed_attributes
class CellValueAnalyzer(Analyzer):
    """Analyzer of columns whose cells are true/false values, text, lists or dictionaries: it computes what each kind of
    plot shows (see the plot classes of :mod:`enb.analysis`) and draws it. Its CSV and LaTeX tables have one row per
    (group, key, series) with the value shown.
    """
    _ini_section = "enb.analysis.CellValueAnalyzer"
    valid_render_modes = set(MODES.values())
    selected_render_modes = {"values_histogram"}

    show_global = False
    show_count = True
    combine_groups = True
    show_legend = True
    #: Lists and dictionaries are not shared with the workers as Arrow data: requests are reduced in the main process
    serial_summary = True
    #: Marker and line options of the scatter and line plots
    main_marker_size = 5
    main_alpha = 0.75
    main_line_width = 1.5
    #: Line of two columns: the rows with the same x make one point, at the mean of their y (False joins all the rows)
    average_identical_x = True
    #: Bars of one standard deviation on those points: None (for numbers, not for shares of true), True or False
    show_y_std = None
    #: Also draw, faintly, the rows of those points
    show_individual_samples = False
    #: Write on the bars the value that they show
    show_values = True
    #: Colors of the heatmaps of histograms, and of the colormaps of dictionaries
    heatmap_color_map = "Blues"
    color_map = "inferno"

    # What the plot specification gives (see enb.analysis.plots)
    _input_order = None
    _input_mode = None
    _input_show = None
    _input_bins = None
    _input_bin_width = None
    _input_symmetric = False
    _input_style = None

    #: What _prepare_request finds in the whole data of the request (shared by all panels of facet_by)
    _layout = None

    def __init__(self, csv_support_path: str | None = None, column_to_properties: Mapping | None = None,
                 progress_report_period: float | None = None) -> None:
        super().__init__(csv_support_path=csv_support_path, column_to_properties=column_to_properties,
                         progress_report_period=progress_report_period)

    # -- the whole data ------------------------------------------------------------------------------------------

    def _prepare_request(self, request: PlotRequest) -> pd.DataFrame:
        """Find what all figures of the request share: the categories, their order, and the bins."""
        # pylint: disable=attribute-defined-outside-init
        if request.reference_group is not None:
            raise ValueError("baseline= is only available in plots of numbers.")
        modes = request.selected_render_modes
        modes = [modes] if isinstance(modes, str) else sorted(self.selected_render_modes if modes is None else modes)
        if len(modes) != 1 or len(request.target_columns) != 1:
            raise ValueError(f"{type(self).__name__} draws one column selection and render mode per request.")
        mode, selection = modes[0], request.target_columns[0]
        columns = [selection] if isinstance(selection, str) else list(selection)
        for column in columns:
            if column not in request.full_df.columns:
                raise ValueError(f"{_PLOT_NAMES[mode]}: {column!r} is not a column of the table.")
        if len(columns) == 2:
            missing = request.full_df[columns[0]].map(_inputs.is_missing) \
                | request.full_df[columns[1]].map(_inputs.is_missing)
        else:
            missing = request.full_df[columns[0]].map(_inputs.is_missing)
        df = request.full_df[~missing]
        if missing.any():
            enb.logger.warn(f"{_PLOT_NAMES[mode]} of {', '.join(columns)}: {int(missing.sum())} rows without a value "
                            f"are not plotted.")
        if not len(df):
            raise ValueError(f"{_PLOT_NAMES[mode]} of {', '.join(columns)}: there is no value to plot.")
        layout = dict(mode=mode, columns=columns)
        getattr(self, f"_prepare_{mode[len('values_'):]}")(layout, df)
        self._layout = layout
        return df

    def _finish_request(self, request: PlotRequest) -> None:
        self._layout = None

    def _prepare_points(self, layout: dict, df: pd.DataFrame) -> None:
        """Scatter and line: the axes of the points."""
        columns, name = layout["columns"], _PLOT_NAMES[layout["mode"]]
        if len(columns) == 2:
            x_values, y_values = df[columns[0]].tolist(), df[columns[1]].tolist()
            x_kind = _inputs.column_kind(df[columns[0]], columns[0], name)
            y_kind = _inputs.column_kind(df[columns[1]], columns[1], name)
            layout["x_axis"] = _axis_of(x_values, self._input_order, f"values of {columns[0]!r}")
        else:
            cells = df[columns[0]].tolist()
            is_list = _inputs.column_kind(df[columns[0]], columns[0], name) == LIST
            pairs = [pair for cell in cells for pair in _items(cell)]
            y_values = [value for _, value in pairs]
            y_kind = _scalar_kind(y_values, f"{name} of {columns[0]!r}: the value", (NUMBER, BOOL))
            x_kind = LIST if is_list else DICT
            layout["x_axis"] = _axis_of([key for key, _ in pairs], self._input_order, "keys")
        layout.update(x_kind=x_kind, y_kind=y_kind)
        if y_kind == BOOL:
            layout["y_axis"] = _Axis(labels=["False", "True"])
        else:
            layout["y_axis"] = _Axis(values=sorted(dict.fromkeys(y_values)))

    _prepare_scatter = _prepare_points
    _prepare_line = _prepare_points

    def _prepare_keys(self, layout: dict, df: pd.DataFrame, accepted: Sequence[str]) -> None:
        """MeanBars and boxplot: the keys (or positions) and the type of the values."""
        column, name = layout["columns"][0], _PLOT_NAMES[layout["mode"]]
        is_list = _inputs.column_kind(df[column], column, name) == LIST
        pairs = [pair for cell in df[column] for pair in _items(cell)]
        if not pairs:
            raise ValueError(f"{name} of {column!r}: there is no value to plot.")
        layout["value_kind"] = _scalar_kind([v for _, v in pairs], f"{name} of {column!r}: the value", accepted)
        layout["x_axis"] = _axis_of([k for k, _ in pairs], self._input_order, "keys")
        layout["x_kind"] = LIST if is_list else DICT

    def _prepare_meanbars(self, layout: dict, df: pd.DataFrame) -> None:
        self._prepare_keys(layout, df, (NUMBER, BOOL))

    def _prepare_boxplot(self, layout: dict, df: pd.DataFrame) -> None:
        self._prepare_keys(layout, df, (NUMBER,))

    def _prepare_histogram(self, layout: dict, df: pd.DataFrame) -> None:
        """Histogram: the kind of counting, the categories and the series."""
        # pylint: disable=too-many-branches,too-many-statements
        column = layout["columns"][0]
        where = f"Histogram of {column!r}"
        kind = _inputs.column_kind(df[column], column, "Histogram")
        cells = df[column].tolist()
        mode, show, style = self._input_mode, self._input_show or "frequency", self._input_style
        for option, value, valid in (("mode", mode, (None,) + _HISTOGRAM_MODES), ("show", show, _HISTOGRAM_SHOWS),
                                     ("style", style, (None,) + _HISTOGRAM_STYLES)):
            if value not in valid:
                raise ValueError(f"{where}: {option}={value!r} is not valid; it must be one of "
                                 f"{', '.join(repr(v) for v in valid if v is not None)}.")
        if kind == DICT and mode is None:
            raise ValueError(f'{where}: a dictionary column needs mode="counts" (its cells are value -> count) or '
                             f'mode="pairs" (its cells are key -> value).')
        if kind != DICT and mode is not None:
            raise ValueError(f"{where}: mode= only applies to dictionary columns.")
        if self._input_bins is not None and self._input_bin_width is not None:
            raise ValueError(f"{where}: give bins= or bin_width=, not both.")
        layout.update(show=show, style=style or "bars")
        binned_option = self._input_bins is not None or self._input_bin_width is not None

        if kind in (BOOL, TEXT):
            if show == "mean":
                raise ValueError(f'{where}: show="mean" needs lists or dictionaries (the mean per row).')
            layout.update(counting="scalar", categories=_axis_of(cells, self._input_order, "values"))
        elif kind == LIST:
            values = [value for cell in cells for _, value in _items(cell)]
            value_kind = _scalar_kind(values, f"{where}: the value", (NUMBER, BOOL, TEXT))
            layout.update(counting="lists", **self._value_categories(values, value_kind, where))
        else:
            pairs = [pair for cell in cells for pair in _items(cell)]
            values = [value for _, value in pairs]
            nested = any(_inputs.value_kind(v) == DICT for v in values)
            if nested:
                if mode != "counts" or not all(_inputs.value_kind(v) == DICT for v in values):
                    raise InputTypeError(f'{where}: dictionaries of dictionaries are counts (outer key -> inner key -> '
                                         f'count) and need mode="counts".')
                if style not in (None, "heatmap"):
                    raise ValueError(f'{where}: dictionaries of dictionaries are only shown with style="heatmap".')
                inner = [pair for value in values for pair in _items(value)]
                _scalar_kind([v for _, v in inner], f"{where}: the count", (NUMBER,))
                outer = _axis_of([k for k, _ in pairs], self._input_order, "keys")
                inner_keys = list(dict.fromkeys(k for k, _ in inner))
                if self._input_order is None and set(map(_label, inner_keys)) <= set(outer.names):
                    # The same order in rows and columns, so that the matrix is square
                    categories = _Axis(labels=[n for n in outer.names if n in set(map(_label, inner_keys))])
                else:
                    categories = _axis_of(inner_keys, self._input_order, "keys")
                if not categories.categorical:
                    categories = _Axis(labels=categories.names)
                layout.update(counting="nested", categories=categories, series=outer.names, style="heatmap")
            elif mode == "counts":
                _scalar_kind(values, f'{where}: with mode="counts", the count', (NUMBER,))
                layout.update(counting="keys", categories=_axis_of([k for k, _ in pairs], self._input_order, "keys"))
            else:
                flat = [v for value in values
                        for v in ((x for _, x in _items(value)) if _inputs.value_kind(value) == LIST else (value,))]
                value_kind = _scalar_kind(flat, f"{where}: the value", (NUMBER, BOOL, TEXT))
                lists = any(_inputs.value_kind(v) == LIST for v in values)
                if value_kind == NUMBER and not lists:
                    # The numbers of each key are added
                    layout.update(counting="keys",
                                  categories=_axis_of([k for k, _ in pairs], self._input_order, "keys"))
                else:
                    keys = list(dict.fromkeys(_label(k) for k, _ in pairs))
                    layout.update(counting="per_key", series=keys,
                                  **self._value_categories(flat, value_kind, where))

        if self._input_symmetric and (kind in (BOOL, TEXT) or (layout.get("counting") == "keys")
                                      or (layout.get("categories") is not None
                                          and layout["categories"].categorical)):
            raise ValueError(f"{where}: symmetric= only applies to numbers.")
        if binned_option and layout.get("edges") is None:
            raise ValueError(f"{where}: bins= and bin_width= only apply to numbers.")
        if layout.get("edges") is not None and layout["style"] != "bars":
            raise ValueError(f'{where}: binned numbers are only shown with style="bars".')

    def _value_categories(self, values: list, value_kind: str, where: str) -> dict:
        """How the values of lists (or of the dictionaries of one key) are counted: by value, or in bins."""
        if value_kind != NUMBER:
            return dict(categories=_axis_of(values, self._input_order, "values"), edges=None)
        finite = np.array([v for v in values if np.isfinite(v)], dtype=float)
        if not len(finite):
            raise ValueError(f"{where}: there is no finite value.")
        binned = self._input_bins is not None or self._input_bin_width is not None
        if not binned and np.all(finite == np.round(finite)) and len(np.unique(finite)) <= _MAX_INTEGER_VALUES:
            return dict(categories=_Axis(values=[int(v) for v in np.unique(finite)]), edges=None)
        edges_of_range = symmetric_edges if self._input_symmetric else histogram_edges
        return dict(categories=None, edges=edges_of_range(finite.min(), finite.max(), self._input_bins,
                                                          self._input_bin_width))

    def _prepare_cdf(self, layout: dict, df: pd.DataFrame) -> None:
        column = layout["columns"][0]
        where = f"CDF of {column!r}"
        kind = _inputs.column_kind(df[column], column, "CDF")
        if kind == DICT:
            if self._input_mode != "counts":
                raise ValueError(f'{where}: a dictionary column needs mode="counts" (its cells are value -> count).')
            pairs = [pair for cell in df[column] for pair in _items(cell)]
            _scalar_kind([k for k, _ in pairs], f"{where}: the value (key)", (NUMBER,))
            _scalar_kind([v for _, v in pairs], f"{where}: the count", (NUMBER,))
            values = [k for k, _ in pairs]
        else:
            if self._input_mode is not None:
                raise ValueError(f"{where}: mode= only applies to dictionary columns.")
            values = [value for cell in df[column] for _, value in _items(cell)]
            _scalar_kind(values, f"{where}: the value", (NUMBER,))
        layout.update(counting=kind, x_axis=_Axis(values=sorted(dict.fromkeys(float(v) for v in values))))

    def _prepare_colormap(self, layout: dict, df: pd.DataFrame) -> None:
        column = layout["columns"][0]
        where = f"Colormap of {column!r}"
        if _inputs.column_kind(df[column], column, "Colormap") != DICT:
            raise InputTypeError(f"{where}: with one column, Colormap needs dictionaries with (x, y) keys.")
        pairs = [pair for cell in df[column] for pair in _items(cell)]
        for key, _ in pairs:
            if not isinstance(key, tuple) or len(key) != 2:
                raise InputTypeError(f"{where}: the keys must be pairs (x, y), not {key!r:.40}.")
        _scalar_kind([v for _, v in pairs], f"{where}: the value", (NUMBER, BOOL))
        order = self._input_order
        layout.update(x_axis=_axis_of([k[0] for k, _ in pairs], order, "x keys"),
                      y_axis=_axis_of([k[1] for k, _ in pairs], order, "y keys"))
        values = [np.mean(v) for _, v in self._colormap_values(df, column).items()] or [0.0]
        layout.update(vmin=float(min(values)), vmax=float(max(values)))

    @staticmethod
    def _colormap_values(df: pd.DataFrame, column: str) -> dict:
        found = collections.defaultdict(list)
        for cell in df[column]:
            for key, value in _items(cell):
                if np.isfinite(value):
                    found[key].append(float(value))
        return found

    # -- the analysis of one dataframe (the whole one, or that of a panel) ----------------------------------------

    def _groups(self, df: pd.DataFrame, group_by: object, show_global: bool) -> list[tuple[str, pd.DataFrame]]:
        summary = AnalyzerSummary(analyzer=self, full_df=df, target_columns=[], reference_group=None,
                                  group_by=group_by, include_all_group=show_global)
        summary._was_get_df_called = True  # pylint: disable=protected-access  (only its grouping is used)
        groups = []
        for label, group_df in summary.split_groups(reference_df=df, include_all_group=show_global):
            if isinstance(label, tuple):
                label = ", ".join(map(_label, label))
            groups.append((_label(label), group_df))
        return groups

    def _reduce_request_df(self, full_df: pd.DataFrame, target_columns: Sequence, selected_render_modes: object,
                           output_plot_dir: str | None, group_by: object, reference_group: object,
                           column_to_properties: Mapping | None, show_global: bool | None,
                           show_count: bool | None, **render_kwargs) -> tuple[pd.DataFrame, list[PlotJob]]:
        # pylint: disable=too-many-arguments,too-many-locals
        layout = self._layout
        mode, selection = layout["mode"], target_columns[0]
        show_count = self.show_count if show_count is None else show_count
        show_global = self.show_global if show_global is None else show_global
        render_kwargs.pop("group_layout", None)
        render_kwargs.pop("group_label_separator", None)
        render_kwargs.pop("show_reference_group", None)
        groups = self._groups(full_df, group_by, show_global)

        figure = _Figure(
            labels={column: _column_label(column_to_properties, column) for column in layout["columns"]},
            group_names=[name for name, _ in groups],
            counts={name: len(group_df) for name, group_df in groups},
            show_count=show_count and group_by is not None,
            grouped=group_by is not None)
        figure.kwargs.update(combine_groups=self.combine_groups, show_legend=self.show_legend and figure.grouped,
                             x_discrete=False, y_discrete=False)
        kind = mode[len("values_"):]
        getattr(self, f"_build_{kind}")(layout, groups, figure)

        kwargs = dict(figure.kwargs)
        for name in ("show_grid", "show_subgrid", "grid_alpha", "subgrid_alpha", "tick_direction", "legend_position",
                     "plot_title", "title_y", "semilog_y", "x_tick_label_angle", "legend_column_count"):
            value = getattr(self, name, None)
            if value is not None:
                kwargs.setdefault(name, value)
        if self.style_list is not None:
            kwargs["style_list"] = self.style_list
        for name, value in render_kwargs.items():
            if name == "extra_plds":
                kwargs[name] = [*value]
            elif name == "combine_groups" and not value and len(kwargs["pds_by_group_name"]) > 1:
                raise ValueError(f"{_PLOT_NAMES[mode]} of this type of column draws the groups together: "
                                 f"combine_groups=False is not available.")
            elif name != "combine_groups":
                kwargs[name] = value
            elif kwargs["combine_groups"] is False and len(kwargs["pds_by_group_name"]) > 1:
                raise ValueError(f"{_PLOT_NAMES[mode]} of this type of column draws each group in its own subplot: "
                                 f"facet_by cannot be used with group_by.")
        if kwargs["combine_groups"] is False and len(kwargs["pds_by_group_name"]) == 1:
            kwargs.setdefault("y_labels_by_group_name", {name: "" for name in kwargs["pds_by_group_name"]})

        output_path = self.get_output_pdf_path(column_selection=selection, group_by=group_by, reference_group=None,
                                               output_plot_dir=output_plot_dir, render_mode=mode)
        properties = enb.tables.ColumnProperties(name=layout["columns"][-1])
        job = PlotJob.from_render_kwargs(
            dict(kwargs, output_plot_path=output_path, column_properties=properties),
            label=f"{type(self).__name__} {selection} {mode}"
                  f"{' by ' + get_groupby_str(group_by) if group_by else ''}")
        job.render_mode = mode

        summary_df = pd.DataFrame(figure.rows, columns=["group_label", "group_size", "key", "series", "value"])
        self._save_table(summary_df, selection, group_by, mode, figure)
        return summary_df, [job]

    def _save_table(self, summary_df: pd.DataFrame, selection: object, group_by: object, mode: str,
                    figure: "_Figure") -> None:
        if not options.analysis_dir:
            return
        path = _analysis_csv_path(self, selection, group_by, None, mode)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        titles = dict(group_label="Group", group_size="Rows", key=figure.key_title, series=figure.series_title,
                      value=figure.value_title)
        table = summary_df[[c for c in summary_df.columns if not summary_df[c].isna().all()]].copy()
        names = []
        for column in table.columns:
            # The labels of the columns of the data may repeat each other
            name = titles[column]
            while name in names:
                name += " "
            names.append(name)
        table.columns = names
        table.to_csv(path, index=False)
        table.style.format(escape="latex", precision=self.latex_decimal_count).format_index(
            r"\textbf{{{}}}", escape="latex", axis=1).hide(axis="index").to_latex(path[:-4] + ".tex")

    # -- what each kind of plot draws -------------------------------------------------------------------------------

    def _set_point_axes(self, layout: dict, figure: "_Figure") -> None:
        columns = layout["columns"]
        x_axis, y_axis = layout["x_axis"], layout["y_axis"]
        kwargs = figure.kwargs
        if len(columns) == 2:
            kwargs.update(global_x_label=figure.labels[columns[0]], global_y_label=figure.labels[columns[1]])
        else:
            kwargs.update(global_x_label="Position" if layout["x_kind"] == LIST else "",
                          global_y_label=figure.labels[columns[0]])
        kwargs.update(x_min=x_axis.limits()[0], x_max=x_axis.limits()[1], **x_axis.ticks(),
                      x_discrete=x_axis.categorical, y_discrete=y_axis.categorical)
        if y_axis.categorical:
            kwargs.update(y_min=-0.5, y_max=1.5, y_tick_list=[0, 1], y_tick_label_list=y_axis.labels)
        else:
            low, high = y_axis.limits()
            kwargs.update(y_min=low, y_max=high)
        if x_axis.categorical and len(x_axis.labels) > 8:
            kwargs["fig_width"] = 0.6 * len(x_axis.labels)
        figure.key_title = figure.labels[columns[0]] if len(columns) == 2 else \
            "Position" if layout["x_kind"] == LIST else "Key"
        figure.value_title = figure.labels[columns[-1]]

    def _points(self, layout: dict, group_df: pd.DataFrame) -> list[tuple[object, object]]:
        """The (x, y) values of the points of a group."""
        columns = layout["columns"]
        if len(columns) == 2:
            return list(zip(group_df[columns[0]], group_df[columns[1]]))
        return [pair for cell in group_df[columns[0]] for pair in _items(cell)]

    def _build_scatter(self, layout: dict, groups: list, figure: "_Figure") -> None:
        # pylint: disable=too-many-locals
        x_axis, y_axis = layout["x_axis"], layout["y_axis"]
        spots = {}  # (x, y) -> {group: rows}
        points = {}
        for name, group_df in groups:
            points[name] = []
            for x, y in self._points(layout, group_df):
                position = x_axis.position(x), float(y)
                points[name].append(position)
                spots.setdefault(position, collections.Counter())[name] += 1
                figure.row(name, x_axis.names[int(position[0])] if x_axis.categorical else x, None, y)
        self._set_point_axes(layout, figure)

        # Positions that are discrete: rows on the same spot are shown as countable blocks of dots
        discrete = x_axis.categorical or y_axis.categorical or len(layout["columns"]) == 1
        coinciding = any(sum(counter.values()) > 1 for counter in spots.values())
        both_discrete = x_axis.categorical and y_axis.categorical
        pds = {}
        if discrete and (coinciding or both_discrete):
            limit = 50 if y_axis.categorical else 10
            rows_per_dot = _rows_per_dot(spots.values(), limit)
            slots = {spot: sum(math.ceil(c / rows_per_dot) for c in counter.values())
                     for spot, counter in spots.items()}
            used, writers = collections.Counter(), {}
            for name in figure.group_names:
                mine = [spot for spot, counter in spots.items() if counter[name]]
                starts = []
                for spot in mine:
                    starts.append(used[spot])
                    used[spot] += math.ceil(spots[spot][name] / rows_per_dot)
                    writers.setdefault(spot, name)
                pds[name] = [draw._DotBlocks(  # pylint: disable=protected-access
                    x_values=[s[0] for s in mine], y_values=[s[1] for s in mine],
                    counts=[spots[s][name] for s in mine], starts=starts,
                    totals=[sum(spots[s].values()) for s in mine], slots=[slots[s] for s in mine],
                    written=[writers[s] == name and (both_discrete or sum(spots[s].values()) > 1) for s in mine],
                    rows_per_dot=rows_per_dot)] if mine else []
            if rows_per_dot > 1:
                note = f"one dot = {rows_per_dot} rows"
                label = figure.kwargs["global_x_label"]
                figure.kwargs["global_x_label"] = f"{label} ({note})" if label else note
            figure.kwargs.setdefault("show_grid", False)
        else:
            for name in figure.group_names:
                pds[name] = [draw.ScatterData(
                    x_values=[p[0] for p in points[name]], y_values=[p[1] for p in points[name]],
                    alpha=self.main_alpha, marker_size=self.main_marker_size ** 2)]
        figure.series(pds)

    def _build_line(self, layout: dict, groups: list, figure: "_Figure") -> None:
        # pylint: disable=too-many-locals
        x_axis = layout["x_axis"]
        # As in the lines of numbers, the rows with the same x make one point (of true/false values, their share of true)
        average = self.average_identical_x and len(layout["columns"]) == 2
        share = average and layout["y_kind"] == BOOL
        show_y_std = not share if self.show_y_std is None else self.show_y_std
        pds, ends = {}, []
        for name, group_df in groups:
            points = sorted((x_axis.position(x), float(y)) for x, y in self._points(layout, group_df))
            x_values, y_values = [p[0] for p in points], [p[1] for p in points]
            spread = []
            if average:
                gathered = _points.same_x(pd.Series(x_values, dtype=float), pd.Series(y_values, dtype=float))
                found = gathered["points"]
                x_values, y_values = [p["x_avg"] for p in found], [p["y_avg"] for p in found]
                spread = _points.spread_plds(self, found, gathered["rows"], False, show_y_std)
                if show_y_std:
                    ends.extend(p["y_avg"] + side * p["y_std"] for p in found if p["y_std"] > 0 for side in (-1, 1))
            for x, y in zip(x_values, y_values):
                figure.row(name, x_axis.names[int(x)] if x_axis.categorical else x, None, y)
            pds[name] = [draw.LineData(x_values=x_values, y_values=y_values, alpha=self.main_alpha,
                                       line_width=self.main_line_width, marker_size=self.main_marker_size), *spread]
        self._set_point_axes(layout, figure)
        kwargs = figure.kwargs
        if share:
            label = f"Share of true: {figure.labels[layout['columns'][1]]}"
            kwargs.update(global_y_label=label, y_min=-0.05, y_max=1.05)
            del kwargs["y_tick_list"], kwargs["y_tick_label_list"]
            figure.value_title = label
        if ends:
            margin = 0.05 * (kwargs["y_max"] - kwargs["y_min"])
            if min(ends) < kwargs["y_min"]:
                kwargs["y_min"] = min(ends) - margin
            if max(ends) > kwargs["y_max"]:
                kwargs["y_max"] = max(ends) + margin
        figure.series(pds)

    def _key_labels(self, layout: dict, figure: "_Figure") -> None:
        column = layout["columns"][0]
        x_axis = layout["x_axis"]
        low, high = _bar_limits(x_axis.positions)
        figure.kwargs.update(global_x_label="Position" if layout["x_kind"] == LIST else "",
                             global_y_label=figure.labels[column], x_min=low, x_max=high, **x_axis.ticks(),
                             x_discrete=x_axis.categorical)
        if x_axis.categorical and len(x_axis.labels) > 8:
            figure.kwargs["fig_width"] = 0.6 * len(x_axis.labels)
        figure.key_title = "Position" if layout["x_kind"] == LIST else "Key"

    def _build_meanbars(self, layout: dict, groups: list, figure: "_Figure") -> None:
        # pylint: disable=too-many-locals
        column, x_axis = layout["columns"][0], layout["x_axis"]
        boolean = layout["value_kind"] == BOOL
        self._key_labels(layout, figure)
        if boolean:
            figure.kwargs["global_y_label"] = f"Share of true: {figure.labels[column]}"
        figure.value_title = figure.kwargs["global_y_label"]
        means = {}
        for name, group_df in groups:
            found = collections.defaultdict(list)
            for cell in group_df[column]:
                for key, value in _items(cell):
                    if np.isfinite(value):  # as in the other plots, infinite values are left out
                        found[x_axis.position(key)].append(float(value))
            means[name] = {position: float(np.mean(values)) for position, values in found.items()}
            for position in sorted(found):
                figure.row(name, x_axis.names[x_axis.positions.index(position)], None, means[name][position])
        width, offsets = _side_by_side(x_axis.positions, len(groups))
        total = sum(len(m) for m in means.values())
        pds = {}
        for (name, _), offset in zip(groups, offsets):
            positions = sorted(means[name])
            values = [means[name][p] for p in positions]
            texts = [(_percent if boolean else _number)(v) for v in values] \
                if self.show_values and total <= 30 else None
            pds[name] = [draw.BarData(x_values=[p + offset for p in positions], y_values=values,
                                      value_labels=texts, extra_kwargs=dict(width=width))]
        everything = [v for m in means.values() for v in m.values()]
        low, high = min([0.0, *everything]), max([0.0, *everything])
        if boolean:
            high = max(high, 1.0)
        span = (high - low) or 1.0
        figure.kwargs.update(y_min=low - (0.12 * span if low < 0 else 0), y_max=high + 0.12 * span)
        figure.series(pds)

    def _build_boxplot(self, layout: dict, groups: list, figure: "_Figure") -> None:
        import scipy.stats.mstats  # pylint: disable=import-outside-toplevel
        # pylint: disable=too-many-locals
        column, x_axis = layout["columns"][0], layout["x_axis"]
        self._key_labels(layout, figure)
        figure.value_title = figure.labels[column]
        width, offsets = _side_by_side(x_axis.positions, len(groups))
        pds, everything = {}, []
        for (name, group_df), offset in zip(groups, offsets):
            found = collections.defaultdict(list)
            for cell in group_df[column]:
                for key, value in _items(cell):
                    if np.isfinite(value):
                        found[x_axis.position(key)].append(float(value))
            pds[name] = []
            for position in sorted(found):
                values = found[position]
                everything.extend(values)
                quartiles = [float(q) for q in scipy.stats.mstats.mquantiles(values)]
                mean, low, high = float(np.mean(values)), min(values), max(values)
                center = position + offset
                pds[name].extend([
                    draw.Rectangle(x_values=(center,), y_values=(0.5 * (quartiles[0] + quartiles[2]),), width=width,
                                   height=max(0.0, quartiles[2] - quartiles[0]), line_width=1.5, alpha=0.75),
                    draw.LineSegment(x_values=(center,), y_values=(quartiles[1],), length=width, vertical=False,
                                     line_width=1.5, alpha=0.75),
                    draw.ErrorLines(x_values=(center,), y_values=(mean,), err_neg_values=(max(0.0, mean - low),),
                                    err_pos_values=(max(0.0, high - mean),), vertical=True, marker_size=3,
                                    cap_size=2, line_width=1, alpha=0.6)])
                for statistic, value in (("min", low), ("q1", quartiles[0]), ("median", quartiles[1]),
                                         ("mean", mean), ("q3", quartiles[2]), ("max", high)):
                    figure.row(name, x_axis.names[x_axis.positions.index(position)], statistic, value)
        figure.series_title = "Statistic"
        if everything:  # not if all values are infinite, or there is no group
            span = (max(everything) - min(everything)) or 1.0
            figure.kwargs.update(y_min=min(everything) - 0.08 * span, y_max=max(everything) + 0.08 * span)
        figure.series(pds)

    def _counts(self, layout: dict, group_df: pd.DataFrame) -> tuple[list[str], np.ndarray]:
        """(series names, matrix series x categories) of one group: what is counted or added."""
        # pylint: disable=too-many-locals
        column, counting = layout["columns"][0], layout["counting"]
        categories, edges = layout.get("categories"), layout.get("edges")
        size = len(edges) - 1 if edges is not None else len(categories.positions)
        # Numbers are found by their value: the same number may be given as an integer, a float or true/false, and
        # different numbers may have the same short label
        positions = None if edges is not None else {
            key: i for i, key in enumerate(categories.names if categories.categorical else categories.positions)}

        def position(value: object) -> int:
            return positions[_label(value) if categories.categorical else float(value)]


        def counted(values: list) -> np.ndarray:
            if edges is not None:
                finite = [v for v in values if np.isfinite(v)]
                if self._input_symmetric:
                    return symmetric_counts(finite, edges).astype(float)
                return np.histogram(finite, bins=edges)[0].astype(float)
            found = np.zeros(size)
            for value in values:
                if _is_bool(value) or isinstance(value, str) or np.isfinite(value):
                    found[position(value)] += 1
            return found

        cells = group_df[column].tolist()
        if counting == "scalar":
            return [""], counted(cells)[None, :]
        if counting == "lists":
            return [""], counted([v for cell in cells for _, v in _items(cell)])[None, :]
        if counting == "keys":
            found = np.zeros(size)
            for cell in cells:
                for key, value in _items(cell):
                    if np.isfinite(value):
                        found[position(key)] += value
            return [""], found[None, :]
        matrix = np.zeros((len(layout["series"]), size))
        series = {name: i for i, name in enumerate(layout["series"])}
        if counting == "nested":
            for cell in cells:
                for outer, inner in _items(cell):
                    for key, count in _items(inner):
                        if np.isfinite(count):
                            matrix[series[_label(outer)], position(key)] += count
        else:
            found = collections.defaultdict(list)
            for cell in cells:
                for key, value in _items(cell):
                    if _inputs.value_kind(value) == LIST:
                        found[_label(key)].extend(v for _, v in _items(value))
                    else:
                        found[_label(key)].append(value)
            for key, values in found.items():
                matrix[series[key]] = counted(values)
        return layout["series"], matrix

    def _build_histogram(self, layout: dict, groups: list, figure: "_Figure") -> None:
        # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        column, counting, show, style = layout["columns"][0], layout["counting"], layout["show"], layout["style"]
        categories, edges = layout.get("categories"), layout.get("edges")
        per_key = counting in ("per_key", "nested")
        if not groups:  # no row has a group: an empty figure, as the other plots make
            figure.kwargs.update(global_x_label="", global_y_label=figure.labels[column])
            figure.series({})
            return

        matrices = {}
        for name, group_df in groups:
            series_names, matrix = self._counts(layout, group_df)
            if show == "frequency":
                totals = matrix.sum(axis=1, keepdims=True)
                matrix = np.divide(matrix, totals, out=np.zeros_like(matrix), where=totals != 0)
            elif show == "mean":
                matrix = matrix / len(group_df)
            matrices[name] = series_names, matrix
        value_title = dict(frequency="Relative frequency", sum="Count", mean="Mean count per row")[show]
        if counting == "keys" and show != "frequency" and self._input_mode == "pairs":
            value_title = f"{'Sum' if show == 'sum' else 'Mean per row'} of {figure.labels[column]}"
        text = _percent if show == "frequency" else _number

        category_names = [f"[{low:g}, {high:g})" for low, high in zip(edges[:-1], edges[1:])] \
            if edges is not None else categories.names
        figure.key_title = "Bin" if edges is not None else \
            "Key" if counting == "keys" else "Value"
        figure.series_title = "Key" if per_key else "Series"
        figure.value_title = value_title
        for name, (series_names, matrix) in matrices.items():
            for i, series_name in enumerate(series_names):
                for c, category in enumerate(category_names):
                    figure.row(name, category, series_name if per_key else None, float(matrix[i, c]))

        # Panels: (name, series, matrix). Per key, one panel per group; else the groups are the series of one panel
        if per_key:
            panels = [(name, *matrices[name]) for name in figure.group_names]
        else:
            panels = [("All", figure.group_names, np.vstack([matrices[n][1] for n in figure.group_names]))]
        series_names = panels[0][1]
        labels = {name: name for name in series_names}
        if not per_key:
            labels = {name: figure.group_label(name) for name in series_names}
        kwargs = figure.kwargs
        x_label = figure.labels[column] if counting in ("scalar", "lists") else ""
        several = len(panels) > 1
        top = max(float(m.max()) if m.size else 0 for _, _, m in panels) or 1.0

        if style == "heatmap":
            vmax = 1.0 if show == "frequency" else top
            # The first category at the top
            names = category_names[::-1]
            pds = {}
            for panel, _, matrix in panels:
                flipped = matrix[:, ::-1]
                pld = draw.MatrixData(
                    x_edges=list(range(len(series_names) + 1)), y_edges=list(range(len(category_names) + 1)),
                    matrix_values=flipped, color_map=self.heatmap_color_map, vmin=0, vmax=vmax,
                    colormap_label=value_title, cell_text=[[text(v) for v in row] for row in flipped])
                pld.aspect = "auto"
                pds[panel] = [pld]
            x_names = [labels[n] for n in series_names]
            kwargs.update(x_tick_list=list(range(len(series_names))), x_tick_label_list=x_names,
                          y_tick_list=list(range(len(category_names))), y_tick_label_list=names,
                          x_discrete=True, y_discrete=True,
                          x_min=-0.5, x_max=len(series_names) - 0.5, y_min=-0.5, y_max=len(category_names) - 0.5,
                          global_x_label="", global_y_label=x_label, combine_groups=False, show_legend=False,
                          show_grid=False, fig_width=max(4.0, 0.7 * len(series_names) + 2),
                          fig_height=max(3.0, 0.4 * len(category_names) + 1))
            if not several:
                kwargs["y_labels_by_group_name"] = {panels[0][0]: ""}
            figure.panels(pds, several)
            return

        colors = draw.color_cycle
        if style == "stacked":
            positions = [float(i) for i in range(len(series_names))]
            pds, legend = {}, {}
            for panel, _, matrix in panels:
                bottom = np.zeros(len(series_names))
                elements = []
                for c, category in enumerate(category_names):
                    elements.append(draw.BarData(
                        x_values=positions, y_values=matrix[:, c].tolist(), color=colors[c],
                        extra_kwargs=dict(width=0.6, bottom=bottom.tolist())))
                    legend[category] = colors[c]
                    bottom = bottom + matrix[:, c]
                pds[panel] = elements
            height = max(float(m.sum(axis=1).max()) for _, _, m in panels) or 1.0
            kwargs.update(x_tick_list=positions, x_tick_label_list=[labels[n] for n in series_names], x_discrete=True,
                          x_min=-0.5, x_max=len(series_names) - 0.5, y_min=0, y_max=height * 1.05,
                          global_x_label="", global_y_label=value_title, show_legend=True)
            if several:
                figure.panels(pds, several)
                kwargs.update(grouped_legend=dict(colors=legend, color_style="patch"))
            else:
                elements = pds[panels[0][0]]
                figure.series({category: [element] for category, element in zip(category_names, elements)},
                              names=category_names, counted=False)
            return

        # style == "bars"
        if edges is not None:
            positions = [float(low + high) / 2 for low, high in zip(edges[:-1], edges[1:])]
            widths = [float(w) for w in np.diff(edges)]
            kwargs.update(x_min=float(edges[0]), x_max=float(edges[-1]))
            offsets = [0.0] * len(series_names)
        else:
            positions = categories.positions
            width, offsets = _side_by_side(positions, len(series_names))
            widths = width
            low, high = _bar_limits(positions)
            kwargs.update(x_min=low, x_max=high, **categories.ticks(), x_discrete=categories.categorical)
        written = self.show_values and len(positions) * len(series_names) <= 20

        def bars(values: np.ndarray, offset: float, **more) -> draw.BarData:
            x_values, width_of = [p + offset for p in positions], widths
            if edges is not None and per_key:
                # The series of each bin side by side
                index, count = more.pop("index"), len(series_names)
                width_of = [w / count for w in widths]
                x_values = [p + (index - (count - 1) / 2) * w for p, w in zip(positions, width_of)]
            more.pop("index", None)
            return draw.BarData(x_values=x_values, y_values=values.tolist(),
                                value_labels=[text(v) if v else "" for v in values] if written else None,
                                extra_kwargs=dict(width=width_of), **more)

        kwargs.update(global_x_label=x_label, global_y_label=value_title, y_min=0, y_max=top * 1.15)
        if edges is None and categories.categorical and len(category_names) > 8:
            kwargs["fig_width"] = max(5.0, 0.6 * len(category_names))
        if per_key and several:
            pds = {panel: [bars(matrix[i], offsets[i], color=colors[i], index=i) for i in range(len(series_names))]
                   for panel, _, matrix in panels}
            figure.panels(pds, several)
            kwargs.update(grouped_legend=dict(colors={n: colors[i] for i, n in enumerate(series_names)},
                                              color_style="patch"), show_legend=True)
        elif edges is not None and len(series_names) > 1:
            # One row per group, as the histograms of numbers
            matrix = panels[0][2]
            figure.panels({name: [bars(matrix[i], 0.0, color=colors[i])] for i, name in enumerate(series_names)},
                          True)
        else:
            matrix = panels[0][2]
            pds = {name: [bars(matrix[i], offsets[i], index=i)] for i, name in enumerate(series_names)}
            if per_key:
                kwargs["show_legend"] = True
                figure.series(pds, names=series_names, counted=False)
            else:
                figure.series(pds)

    def _build_cdf(self, layout: dict, groups: list, figure: "_Figure") -> None:
        column, x_axis = layout["columns"][0], layout["x_axis"]
        pds = {}
        for name, group_df in groups:
            weights = collections.Counter()
            for cell in group_df[column]:
                if layout["counting"] == DICT:
                    for value, count in _items(cell):
                        if np.isfinite(count):
                            weights[float(value)] += count
                else:
                    for _, value in _items(cell):
                        weights[float(value)] += 1
            values = sorted(v for v in weights if np.isfinite(v))
            total = sum(weights[v] for v in values)
            if not total:
                pds[name] = []
                continue
            fractions = np.cumsum([weights[v] for v in values]) / total
            for value, fraction in zip(values, fractions):
                figure.row(name, value, None, float(fraction))
            margin = 0.05 * (x_axis.finite_values[-1] - x_axis.finite_values[0]) or 0.5
            pds[name] = [draw.StepData(
                x_values=[values[0] - margin, *values, x_axis.finite_values[-1] + margin],
                y_values=[0.0, *map(float, fractions), float(fractions[-1])],
                extra_kwargs=dict(linewidth=self.main_line_width))]
        low, high = x_axis.limits(0.05)
        figure.kwargs.update(global_x_label=figure.labels[column], global_y_label="Fraction of samples",
                             x_min=low, x_max=high, y_min=0, y_max=1.05)
        figure.key_title, figure.value_title = figure.labels[column], "Fraction of samples"
        figure.series(pds)

    def _build_colormap(self, layout: dict, groups: list, figure: "_Figure") -> None:
        # pylint: disable=too-many-locals
        column = layout["columns"][0]
        x_axis, y_axis = layout["x_axis"], layout["y_axis"]

        def edges_of(axis: _Axis) -> list[float]:
            if axis.categorical:
                return [i - 0.5 for i in range(len(axis.labels) + 1)]
            values = np.array(axis.values, dtype=float)
            if len(values) == 1:
                return [values[0] - 0.5, values[0] + 0.5]
            middles = (values[:-1] + values[1:]) / 2
            return [float(2 * values[0] - middles[0]), *map(float, middles), float(2 * values[-1] - middles[-1])]

        x_edges, y_edges = edges_of(x_axis), edges_of(y_axis)
        pds = {}
        for name, group_df in groups:
            matrix = np.full((len(x_edges) - 1, len(y_edges) - 1), np.nan)
            for key, values in self._colormap_values(group_df, column).items():
                i = x_axis.positions.index(x_axis.position(key[0]))
                j = y_axis.positions.index(y_axis.position(key[1]))
                matrix[i, j] = float(np.mean(values))
                figure.row(name, x_axis.names[i], y_axis.names[j], matrix[i, j])
            texts = None
            if self.show_values and matrix.size <= 100:
                texts = [[_number(v) if np.isfinite(v) else "" for v in row] for row in matrix]
            vmin, vmax = layout["vmin"], layout["vmax"]
            if vmin == vmax:
                vmin, vmax = vmin - 0.5, vmax + 0.5
            pld = draw.MatrixData(x_edges=x_edges, y_edges=y_edges, matrix_values=matrix, color_map=self.color_map,
                                  vmin=vmin, vmax=vmax, colormap_label=figure.labels[column], cell_text=texts,
                                  true_edges=True)
            pds[name] = [pld]
        ticks = x_axis.ticks()
        y_ticks = {key.replace("x_", "y_"): value for key, value in y_axis.ticks().items()}
        figure.kwargs.update(global_x_label="", global_y_label="", x_min=x_edges[0], x_max=x_edges[-1],
                             y_min=y_edges[0], y_max=y_edges[-1], combine_groups=False, show_legend=False,
                             show_grid=False, **ticks, **y_ticks,
                             x_discrete=x_axis.categorical, y_discrete=y_axis.categorical)
        figure.key_title, figure.series_title, figure.value_title = "x", "y", figure.labels[column]
        if len(groups) == 1:
            figure.kwargs["y_labels_by_group_name"] = {groups[0][0]: ""}
        figure.panels(pds, len(groups) > 1)


class _Figure:
    """What is collected while the elements of one figure are made: the options of the renderer and the rows of the
    table."""

    def __init__(self, labels: dict, group_names: list[str], counts: dict, show_count: bool, grouped: bool) -> None:
        self.labels, self.group_names, self.counts = labels, group_names, counts
        self.show_count, self.grouped = show_count, grouped
        self.kwargs: dict[str, Any] = {}
        self.rows: list = []
        self.key_title, self.series_title, self.value_title = "Key", "Series", "Value"

    def row(self, group: str, key: object, series: object, value: object) -> None:
        self.rows.append((group, self.counts.get(group), key, series, value))

    def group_label(self, name: str) -> str:
        return f"{name} ({self.counts[name]})" if self.show_count and name in self.counts else name

    def series(self, pds: dict, names: list[str] | None = None, counted: bool = True) -> None:
        """Set the data of a figure whose series are drawn together: by default, the groups."""
        names = list(pds) if names is None else names
        self.kwargs.update(pds_by_group_name={name: pds[name] for name in names}, group_name_order=list(names),
                           y_labels_by_group_name={name: self.group_label(name) if counted else name
                                                   for name in names})
        if len(names) == 1 and not self.grouped and counted:
            self.kwargs["show_legend"] = False

    def panels(self, pds: dict, several: bool) -> None:
        """Set the data of a figure with a row per group (if several)."""
        self.kwargs["pds_by_group_name"] = pds
        self.kwargs["group_name_order"] = list(pds)
        if several:
            self.kwargs["combine_groups"] = False
            self.kwargs["y_labels_by_group_name"] = {name: self.group_label(name) for name in pds}


def _rows_per_dot(counters: Iterable[collections.Counter], limit: int) -> int:
    """The smallest of 1, 2, 5, 10, 20, 50... rows per dot with which no spot needs more than `limit` dots."""
    counters = list(counters)
    for power in range(12):
        for step in (1, 2, 5):
            rows = step * 10 ** power
            needed = max(sum(math.ceil(c / rows) for c in counter.values()) for counter in counters)
            # With more groups than dots, one dot per group is the fewest possible
            if needed <= max(limit, max(len(counter) for counter in counters)):
                return rows
    return rows


def _bar_limits(positions: Sequence[float]) -> tuple[float, float]:
    """Axis limits that leave room for the bars or boxes at the given positions."""
    gaps = np.diff(sorted(set(positions)))
    gap = float(gaps.min()) if len(gaps) else 1.0
    return min(positions) - gap / 2, max(positions) + gap / 2


def _side_by_side(positions: Sequence[float], count: int) -> tuple[float, list[float]]:
    """(width, offsets) of `count` bars or boxes side by side at each of the positions."""
    gaps = np.diff(sorted(set(positions)))
    gap = float(gaps.min()) if len(gaps) else 1.0
    width = 0.8 * gap / max(count, 1)  # no group if no row has one
    return width, [(i - (count - 1) / 2) * width for i in range(count)]


def symmetric_edges(low: float, high: float, bins: int | None, bin_width: float | None) -> np.ndarray:
    """The edges of the bins of a histogram of values in [low, high] with 0 at the middle of a bin: the edges are at
    (k + 1/2) * width for integers k, also when no value is near 0. The width is `bin_width`, or else the one that
    covers the values with at most `bins` bins (50 by default). The first and last bins may go beyond the values."""
    low, high = float(low), float(high)
    if bin_width is not None:
        if not bin_width > 0:
            raise ValueError(f"bin_width must be positive, not {bin_width!r}.")
        width = float(bin_width)
    else:
        bins = 50 if bins is None else bins
        if int(bins) != bins or bins < 1:
            raise ValueError(f"bins must be a positive integer, not {bins!r}.")
        if bins == 1:
            width = 2 * max(abs(low), abs(high)) or 1.0
        else:
            width = (high - low) / (int(bins) - 1) or 1.0
    # The bin of each end, taking a value on an edge to the bin nearer to 0
    first, last = (int(math.copysign(max(0, math.ceil(abs(value) / width - 0.5 - 1e-9)), value))
                   for value in (low, high))
    if last - first + 1 > 100000:
        raise ValueError(f"bin_width={width} makes {last - first + 1} bins between {low} and {high}: "
                         f"use a larger one.")
    return (np.arange(first, last + 2) - 0.5) * width


def symmetric_counts(values: Sequence, edges: np.ndarray, weights: Sequence | None = None) -> np.ndarray:
    """How many values are in each bin of symmetric_edges (the sum of their `weights`, if given). A value on an edge
    counts in the bin nearer to 0, so that values symmetric around 0 give a symmetric histogram."""
    return np.histogram(np.asarray(values, dtype=float) * (1 - 1e-9), bins=edges, weights=weights)[0]


def histogram_edges(low: float, high: float, bins: int | None, bin_width: float | None) -> np.ndarray:
    """The edges of the bins of a histogram of values in [low, high]: `bins` equal bins (50 by default), or bins of
    `bin_width` starting at low, the last one narrower if needed."""
    low, high = float(low), float(high)
    if low == high:
        width = bin_width or 1.0
        return np.array([low - width / 2, low + width / 2])
    if bin_width is not None:
        if not bin_width > 0:
            raise ValueError(f"bin_width must be positive, not {bin_width!r}.")
        # At least one bin, also when the values differ less than the margin for rounding
        count = max(1, math.ceil((high - low) / bin_width - 1e-9))
        if count > 100000:
            raise ValueError(f"bin_width={bin_width} makes {count} bins between {low} and {high}: use a larger one.")
        return np.array([low + i * bin_width for i in range(count)] + [high])
    bins = 50 if bins is None else bins
    if int(bins) != bins or bins < 1:
        raise ValueError(f"bins must be a positive integer, not {bins!r}.")
    return np.linspace(low, high, int(bins) + 1)
