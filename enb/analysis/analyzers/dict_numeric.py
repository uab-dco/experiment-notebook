#!/usr/bin/env python3
"""Analyzer of columns with dictionaries of numbers (line), and key binning.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import collections
import collections.abc
import functools
import math
import numbers
import warnings
import numpy as np
import pandas as pd
from enb.analysis.analyzers.base import Analyzer, AnalyzerSummary, _check_render_mode, _new_summary
from enb.analysis import draw
from enb.analysis._inputs import is_missing
import enb

if TYPE_CHECKING:
    from enb.analysis.analyzers.base import _ColumnToProperties, _Columns, _GroupBy
    from typing import Any
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
    from enb.analysis.analyzers.base import PlotRequest


@enb.config.aini.managed_attributes
class DictNumericAnalyzer(Analyzer):
    """Analyzer for columns with associated ColumnProperties having
    has_dict=True. Dictionaries are expected to have numeric entries.
    """
    _ini_section = "enb.analysis.DictNumericAnalyzer"
    # Common analyzer attributes:
    valid_render_modes = {"line"}
    selected_render_modes = set(valid_render_modes)
    plot_title = None
    title_y = None
    show_count = True
    show_global = True
    show_x_std = True
    show_y_std = True
    main_marker_size = None
    secondary_marker_size = None
    # Marker of the main lines: any matplotlib marker, or "None" for lines without markers. When groups are combined
    # in one subplot (combine_groups=True), the markers of the groups are replaced by a cycle of markers, except "None".
    main_marker = "o"
    main_alpha = 0.5
    secondary_alpha = 0.5
    semilog_y_min_bound = 1e-5
    main_line_width = 2
    secondary_line_width = 2
    common_group_scale = True
    combine_groups = False
    show_legend = False

    # Specific analyzer attributes:
    show_individual_samples = True
    # False: the keys are plotted next to each other, in order, whatever their values. True: numeric keys are placed
    # at their value, so that the distances between them are to scale (ignored if a key_to_x mapping is given).
    x_by_key_value = False
    # If not None, the order of the keys that are labels (those in it first, then the others), instead of sorted
    # order: the lines follow it, and there is a tick per key.
    key_order = None
    # Columns of dictionaries are not stored in the shared Arrow data (they would be turned into structs):
    # requests are always reduced in the main process.
    serial_summary = True

    def __init__(self, csv_support_path: str | None = None,
                 column_to_properties: _ColumnToProperties | None = None,
                 progress_report_period: float | None = None,
                 combine_keys_callable: Callable | None = None) -> None:
        """
        :param csv_support_path: support path where results are to be stored.
          If None, results are not automatically made persistent.
        :param column_to_properties: dictionary mapping column names to
          ther properties
        :param progress_report_period: period with which progress reports
          are emitted by the parallel computation of the analysis table.
        :param combine_keys_callable: if not None, it must be a callable that
          takes dictionary with numeric values and return another one with
          possibly different keys (e.g., merging several dict keys into one).
        """
        super().__init__(csv_support_path=csv_support_path,
                         column_to_properties=column_to_properties,
                         progress_report_period=progress_report_period)
        self.combine_keys_callable = combine_keys_callable
        # Overwritten with every analyzed request (see _prepare_request)
        self.column_name_to_keys = {}

    def plan(self, full_df: pd.DataFrame, target_columns: _Columns,
             selected_render_modes: str | Collection[str] | None = None, output_plot_dir: str | None = None,
             group_by: _GroupBy | None = None, reference_group: str | tuple | None = None,
             column_to_properties: _ColumnToProperties | None = None, show_global: bool | None = None,
             show_count: bool | None = None, key_to_x: Mapping | None = None, **render_kwargs) -> PlotRequest:
        """Queue the analysis of columns containing dictionaries with numeric data
        (see :meth:`enb.analysis.Analyzer.plan`; `get_df` accepts the same parameters).

        :param full_df: full DataFrame instance with data to be plotted
          and/or analyzed.
        :param target_columns: columns to be analyzed, each with dictionary values.
        :param selected_render_modes: a potentially empty list of mode names,
          all of which must be in self.valid_render_modes. Each mode represents
          a type of analysis or plotting.
        :param group_by: if not None, the name of the column to be used for
          grouping.
        :param reference_group: if not None, the reference group name against
          which data are to be analyzed.
        :param output_plot_dir: path of the directory where the plot/plots
          is/are to be saved. If None, the default output plots path given by
          `enb.config.options` is used.
        :param column_to_properties: dictionary with ColumnProperties
          entries.
        :param show_global: if True, a group containing all elements is also
          included in the analysis
        :param key_to_x: if provided, it can be a mapping between the keys
          found in the column data dictionaries, and the x value in which they
          should be plotted.
        :return: the queued :class:`enb.analysis.PlotRequest`
        """
        # pylint: disable=too-many-arguments,arguments-differ
        request = super().plan(
            full_df=full_df, target_columns=target_columns, selected_render_modes=selected_render_modes,
            output_plot_dir=output_plot_dir, group_by=group_by, reference_group=reference_group,
            column_to_properties=column_to_properties, show_global=show_global, show_count=show_count,
            **render_kwargs)
        request.analyzer_state["key_to_x"] = dict(key_to_x) if key_to_x is not None else None
        return request

    def get_df(self, full_df: pd.DataFrame, target_columns: _Columns,
               selected_render_modes: str | Collection[str] | None = None, output_plot_dir: str | None = None,
               group_by: _GroupBy | None = None, reference_group: str | tuple | None = None,
               column_to_properties: _ColumnToProperties | None = None, show_global: bool | None = None,
               show_count: bool | None = None, key_to_x: Mapping | None = None, **render_kwargs) -> pd.DataFrame:
        """Analyze and plot columns containing dictionaries with numeric data
        (:meth:`plan` followed by the rendering of that single request; the parameters are those of :meth:`plan`).

        :return: a |DataFrame| instance with analysis results
        """
        # pylint: disable=too-many-arguments,arguments-differ
        return self._render_now(self.plan(
            full_df=full_df, target_columns=target_columns, selected_render_modes=selected_render_modes,
            output_plot_dir=output_plot_dir, group_by=group_by, reference_group=reference_group,
            column_to_properties=column_to_properties, show_global=show_global, show_count=show_count,
            key_to_x=key_to_x, **render_kwargs))

    def _prepare_request(self, request: PlotRequest) -> pd.DataFrame:
        """Combine the keys of the dictionaries (once, so that the key_to_x mapping is shared across all
        groups) and set the per-request state used while analyzing and rendering."""
        # pylint: disable=attribute-defined-outside-init
        self.key_to_x = request.analyzer_state.get("key_to_x")
        target_columns = request.target_columns
        if isinstance(target_columns, str):
            target_columns = [target_columns]
        combined_df = request.full_df.copy()
        self.column_name_to_keys = {}
        for column_name in target_columns:
            # An empty cell has no key (combine_keys_callable is not applied to it)
            combine = self.combine_keys_callable or (lambda dictionary: dictionary)
            combined_df[f"__{column_name}_combined"] = combined_df[column_name].apply(
                lambda cell, combine=combine: {} if is_missing(cell) else combine(cell))
            self.column_name_to_keys[column_name] = set()
            for key_set in combined_df[f"__{column_name}_combined"].apply(
                    lambda d: tuple(d.keys())).unique():
                for k in key_set:
                    self.column_name_to_keys[column_name].add(k)
            if self.key_order is None:
                self.column_name_to_keys[column_name] = sorted(self.column_name_to_keys[column_name])
            else:
                found = self.column_name_to_keys[column_name]
                ordered = [k for k in self.key_order if k in found]
                self.column_name_to_keys[column_name] = ordered + self.key_order_rest(found, ordered)
        return combined_df

    @staticmethod
    def key_order_rest(found: set, ordered: list) -> list:
        """The keys found that are not in the given order, sorted."""
        return sorted(found.difference(ordered))

    def _finish_request(self, request: PlotRequest) -> None:
        # pylint: disable=attribute-defined-outside-init
        self.key_to_x = None

    def key_positions(self, column_name: str, keys: Iterable) -> list:
        """The x values where the given keys of the column are plotted (see key_to_x and x_by_key_value)."""
        if self.key_to_x:
            return [self.key_to_x[k] for k in keys]
        all_keys = self.column_name_to_keys[column_name]
        if self.x_by_key_value and not any(isinstance(k, str) for k in all_keys):
            return list(keys)
        position = {k: i for i, k in enumerate(all_keys)}
        return [position[k] for k in keys]

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        # pylint: disable=too-many-arguments
        # Keys that are not numbers make a discrete x axis
        column_kwargs.setdefault("x_discrete", any(
            isinstance(k, (bool, np.bool_)) or not isinstance(k, numbers.Number)
            for k in self.column_name_to_keys[column_selection]))
        # Update common rendering kwargs
        column_kwargs = super().update_render_kwargs_one_case(
            column_selection=column_selection, reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df, output_plot_dir=output_plot_dir,
            group_by=group_by, column_to_properties=column_to_properties,
            show_global=show_global, show_count=show_count,
            **column_kwargs)

        # Update global x and y labels
        column_name = column_selection
        column_properties = column_to_properties[column_name]

        if "global_x_label" not in column_kwargs:
            column_kwargs["global_x_label"] = f"{column_properties.label}"
        if "global_y_label" not in column_kwargs:
            column_kwargs["global_y_label"] = ""

        # Adjust a common scale for all subplots
        if self.common_group_scale and (
                "y_min" not in column_kwargs and "y_max" not in column_kwargs):
            self.adjust_common_row_axes(column_kwargs=column_kwargs,
                                        column_selection=column_selection,
                                        render_mode=render_mode,
                                        summary_df=summary_df)

        # Set the x ticks and labels: the first, middle and last keys, where they are plotted (with x_by_key_value,
        # the axis is a numeric one and matplotlib chooses the ticks)
        keys = self.column_name_to_keys[column_name]
        numeric_axis = self.x_by_key_value and not self.key_to_x and not any(isinstance(k, str) for k in keys)
        if not numeric_axis:
            tick_keys = [keys[0], keys[len(keys) // 2], keys[-1]]
            if self.key_order is not None and len(keys) <= 20:
                tick_keys = list(keys)
                column_kwargs.setdefault("x_min", -0.5)
                column_kwargs.setdefault("x_max", len(keys) - 0.5)
            if self.key_to_x:
                tick_keys = [k for k in tick_keys if k in self.key_to_x]
            if "x_tick_list" not in column_kwargs:
                column_kwargs["x_tick_list"] = self.key_positions(column_name, tick_keys)
                column_kwargs.setdefault("x_tick_label_list", [
                    f"{k:g}" if isinstance(k, float) else str(k) for k in tick_keys])
            else:
                column_kwargs.setdefault("x_tick_label_list", [str(x) for x in column_kwargs["x_tick_list"]])

        return column_kwargs

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> DictNumericSummary:
        # pylint: disable=too-many-arguments
        return _new_summary(DictNumericSummary, self, full_df, target_columns, reference_group, group_by,
                            include_all_group)


class DictNumericSummary(AnalyzerSummary):
    """Summary table for the DictNumericAnalyzer.
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None,
                 include_all_group: bool | None) -> None:
        # pylint: disable=too-many-arguments
        AnalyzerSummary.__init__(
            self=self, analyzer=analyzer, full_df=full_df,
            target_columns=target_columns, reference_group=reference_group,
            group_by=group_by, include_all_group=include_all_group)

        for column_name in target_columns:
            # The original dicts are combined based on the analyzer's
            # combine_keys_callable
            try:
                if not self.analyzer.column_to_properties[
                    column_name].has_dict_values:
                    raise ValueError(
                        f"Attempting to use {self.__class__.__name__} on "
                        f"column {repr(column_name)}, which is does not have "
                        f"has_dict_values=True in its column properties.")
            except KeyError:
                pass

        self.add_group_description_columns()
        self.move_render_columns_back()

    def add_group_description_columns(self) -> None:
        """Add several columns that compute basic (scalar) numerical stats
        including min, max, avg, standard deviation and median.
        """
        for column_name in self.target_columns:
            for descriptor in ["min", "max", "avg", "std", "median"]:
                self.add_column_function(
                    self,
                    fun=functools.partial(self.set_group_description,
                                          column_selection=column_name),
                    column_properties=enb.tables.ColumnProperties(
                        name=f"{column_name}_{descriptor}",
                        label=f"{column_name}: {descriptor}",
                        has_dict_values=True))

    def set_group_description(self, *args, **kwargs):
        """Set the columns that compute basic (scalar) numerical stats
        including min, max, avg, standard deviation and median.
        """
        # pylint: disable=too-many-locals
        import scipy.stats  # pylint: disable=import-outside-toplevel
        _self, group_label, row = args
        column_name = kwargs["column_selection"]
        group_df = _self.label_to_df[group_label]
        full_series = group_df[column_name]
        finite_series = self.remove_nans(full_series)

        if len(full_series) != len(finite_series):
            if len(finite_series) > 0:
                enb.logger.warn(
                    f"{_self.__class__.__name__}: "
                    f"set_scalar_description for group {repr(group_label)}, "
                    f"column {repr(column_name)} "
                    f"is ignoring infinite values "
                    f"({100 * (1 - len(finite_series) / len(full_series)):.2f}%"
                    f" of the total).")
            else:
                enb.logger.warn(
                    f"{_self.__class__.__name__}: "
                    f"set_scalar_description for group {repr(group_label)}, "
                    f"column {repr(column_name)} "
                    f"found only infinite values. "
                    f"Several statistics will be nan for this case.")

        x_values = []
        min_values = []
        max_values = []
        avg_values = []
        std_values = []
        median_values = []
        key_values = []
        for i, k in enumerate(_self.analyzer.column_name_to_keys[column_name]):
            # pylint: disable=cell-var-from-loop
            values = group_df[f"__{column_name}_combined"].apply(
                lambda d: d[k] if k in d else None).dropna()
            # As in the statistics of the other analyzers, infinite values are left out
            values = values[~values.isin([np.inf, -np.inf])]
            if len(values) > 0:
                if _self.analyzer.key_to_x:
                    try:
                        x_values.append(_self.analyzer.key_to_x[k])
                    except KeyError:
                        enb.logger.debug(
                            f"{self.__class__.__name__}: "
                            f"Key {k} not present in "
                            f"{self.analyzer.__class__.__name__}'s key_to_x. "
                            f"Ignoring.")
                        continue
                else:
                    x_values.append(i)
                key_values.append(k)
                if values.dtype in (bool, object):  # true and false count as 1 and 0: some scipy cannot subtract them
                    values = values.astype(float)

                with warnings.catch_warnings():
                    try:
                        warnings.filterwarnings("error")
                        description = scipy.stats.describe(values)
                        min_values.append(description.minmax[0])
                        max_values.append(description.minmax[1])
                        avg_values.append(description.mean)
                        std_values.append(math.sqrt(description.variance))
                        median_values.append(values.median())
                    except (FloatingPointError, RuntimeWarning):
                        min_values.append(values.min())
                        max_values.append(values.max())
                        avg_values.append(values.mean())
                        std_values.append(
                            values.std() if len(np.unique(values)) > 1 else 0)
                        median_values.append(values.median())

        for label, data_list in (("min", min_values),
                                 ("max", max_values),
                                 ("avg", avg_values),
                                 ("std", std_values),
                                 ("median", median_values)):
            row[f"{column_name}_{label}"] = dict(zip(key_values, data_list))

    def combine_keys(self, *args, **kwargs):
        """Combine the keys of a column
        """
        _self, group_label, row = args  # pylint: disable=unused-variable
        column_name = kwargs["column_selection"]
        try:
            row[_column_name] = self.analyzer.combine_keys_callable(
                row[column_name])
        except TypeError:
            row[_column_name] = row[column_name]

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Column-setting function that computes a list of
        `enb.analysis.draw.Element elements` for this case (group, column,
        render_mode).

        See `enb.analysis.AnalyzerSummary.compute_plottable_data_one_case`
        for additional information.
        """
        _self, group_label, row = args  # pylint: disable=unused-variable
        column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        _check_render_mode(_self.analyzer, render_mode)

        # Only one mode is supported in this version of enb
        assert render_mode == "line"

        row[_column_name] = []
        if not row[f"{column_name}_avg"]:
            return

        def in_order(statistic: dict) -> list:
            """The items of a statistic by key, in the order of the keys."""
            if _self.analyzer.key_order is None:
                return sorted(statistic.items())
            keys = _self.analyzer.column_name_to_keys[column_name]
            return sorted(statistic.items(), key=lambda item: keys.index(item[0]))

        key_values, avg_values = zip(*in_order(row[f"{column_name}_avg"]))

        x_values = _self.analyzer.key_positions(column_name, key_values)

        if _self.analyzer.show_individual_samples and \
                (self.analyzer.secondary_alpha is None
                 or self.analyzer.secondary_alpha > 0):
            row[_column_name].append(draw.ScatterData(
                x_values=x_values,
                y_values=avg_values,
                alpha=self.analyzer.secondary_alpha))
        if render_mode == "line":
            row[_column_name].append(draw.LineData(
                x_values=x_values, y_values=avg_values,
                alpha=self.analyzer.main_alpha,
                line_width=_self.analyzer.main_line_width,
                marker=_self.analyzer.main_marker,
                marker_size=_self.analyzer.main_marker_size, ))
            if _self.analyzer.show_y_std:
                _, std_values = zip(*in_order(row[f"{column_name}_std"]))
                assert len(_) == len(x_values)
                row[_column_name].append(draw.ErrorLines(
                    x_values=x_values, y_values=avg_values,
                    err_neg_values=std_values, err_pos_values=std_values,
                    alpha=_self.analyzer.secondary_alpha,
                    vertical=True))
        else:
            raise ValueError(
                f"Unexpected render mode {render_mode} "
                f"for {self.__class__.__name__}")


class HistogramKeyBinner:
    """Helper class to transform numeric-to-numeric dicts into other dicts
    binning keys like an histogram.
    """

    def __init__(self, min_value: float, max_value: float, bin_count: int, normalize: bool = False) -> None:
        """
        :param min_value: minimum expected key value
        :param max_value: maximum expected key value
        :param bin_count: number of bins in the histogram
        :param normalize: if True, the relative frequencies are computed,
          instead of the absolute frequences
        """
        # pylint: disable=too-many-locals
        self.min_value = min_value
        self.max_value = max_value
        self.bin_count = bin_count
        assert self.bin_count > 0
        self.bin_width = max(1e-10, (max_value - min_value) / self.bin_count)
        self.intervals = [
            (min_value, min(min_value + self.bin_width, max_value))
            for min_value in
            np.linspace(min_value, max(min_value, max_value - self.bin_width),
                        self.bin_count, endpoint=True)]

        # Define the [a,b), ..., [y,z] binned keys (used by default for
        # plotting)
        # Two decimals, or as many more as needed so that different bins do not get the same name (their values
        # would replace each other in the dictionary)
        distinct = len(set(self.intervals))
        for decimals in range(2, 18):
            names = [",".join(f"{v:.{decimals}f}" if int(v) != v else str(v) for v in interval)
                     for interval in self.intervals]
            if len(set(names)) == distinct:
                break
        self.binned_keys = [f"[{name}" + (")" if i < len(names) - 1 else "]") for i, name in enumerate(names)]
        self.normalize = normalize

    def __call__(self, input_dict: Mapping[float, float]) -> dict[str, float]:
        """When an instance of this class is called, it takes an input
        dictionary with numeric keys and values (e.g., something like {x:f(x)
        for x in x_values}). The specified range of key values is split into
        a given number of bins (intervals), and a dictionary is returned,
        with keys being those intervals and the values being the sum of all
        elements in the input dict with keys inside that bin.
        """
        index_to_sum = [0] * len(self.binned_keys)
        total_sum = 0
        ignored_sum = 0
        for k, v in input_dict.items():
            if v is None or v != v:  # a missing value (None or NaN) is not added
                continue
            # A key that is NaN or infinite is outside the range, like the others below or above it
            bin_index = math.floor((k - self.min_value) / self.bin_width) if math.isfinite(k) else -1
            if bin_index < 0:
                ignored_sum += v
            else:
                try:
                    index_to_sum[bin_index] += v
                except IndexError:
                    if k == self.max_value:
                        index_to_sum[-1] += v
                    else:
                        ignored_sum += v
            total_sum += v

        if ignored_sum > 0 and enb.logger.level_active(enb.logger.level_debug.name):
            enb._console.log.warn(
                f"{self.__class__.__name__} is ignorning "
                f"{100 * ignored_sum / total_sum:.6f}% "
                f"of the values, which lie outside "
                f"{self.min_value, self.max_value}. "
                f"This is likely OK if you specified x_min or x_max manually.")

        output_dict = collections.OrderedDict()
        for i, k in enumerate(self.binned_keys):
            # The bins have the same name only if they are the same (min_value == max_value). Without any value,
            # the relative frequencies are 0
            output_dict[k] = output_dict.get(k, 0) + index_to_sum[i] / (
                (total_sum or 1) if self.normalize else 1)

        return output_dict

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}" \
               f"({','.join(f'{k}={v}' for k, v in self.__dict__.items())})"
