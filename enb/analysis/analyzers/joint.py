#!/usr/bin/env python3
"""Analyzer of a numeric column grouped by two others, as a table.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import functools
import os
import numpy as np
import pandas as pd
from enb.analysis.analyzers.base import Analyzer, AnalyzerSummary, _analysis_csv_path, _column_label, _render_mode_str
from enb.analysis.analyzers.scalar import ScalarNumericSummary
import enb
from enb.config import options

if TYPE_CHECKING:
    from enb.analysis.analyzers.base import _ColumnToProperties, _Columns, _GroupBy
    from typing import Any
    from collections.abc import Collection, Iterable, Mapping, Sequence
    from enb.analysis.analyzers.base import PlotRequest


@enb.config.aini.managed_attributes
class ScalarNumericJointAnalyzer(Analyzer):
    """Analyze scalar numeric data, providing joint (simultaneous)
    grouping by two categories. This is useful to produce tables
    of averages, e.g., for each corpus/task combination.

    With `weight_by=<column>` (and optionally `weight_mode`, see :mod:`enb.analysis.analyzers._weights`), the rows of
    each cell, and of each "All" row, column and cell, are split by the value of that column and every part weighs the
    same in the average and the standard deviation of that cell. The median is NaN and the cells also have the number
    of parts in the statistic `groups`. A reference group takes the same weighted average.
    """
    _ini_section = "enb.analysis.ScalarNumericJointAnalyzer"
    valid_render_modes = {"table"}
    _supports_facets = False
    _supports_splits = False
    _supports_weights = True
    selected_render_modes = set(valid_render_modes)
    # Show the global "All" row
    show_global_row = False
    # Show the global "All" column
    show_global_column = False
    # Show the reference group when one is selected?
    show_reference_group = False
    # Optionally highlight the best results in each row. Must be one of "low", "high" or None
    highlight_best_column = None
    # Optionally highlight the best results in each column. Must be one of "low", "high" or None
    highlight_best_row = None
    # Number format used for displaying cell data. Note that latex_decimal_count is not used in this class
    number_format = "{:.3f}"
    # Alignment ("left", "center", "right") of the data cells
    cell_alignment = "center"
    # Alignment ("left", "center", "right") of the column headers
    col_header_alignment = "center"
    # Alignment ("left", "center", "right") of the row headers
    row_header_alignment = "left"
    # Table width
    fig_width = None
    # Table height
    fig_height = None
    # "edges" parameter passed to plt.table
    # (substring of 'BRTL' or {'open', 'closed', 'horizontal', 'vertical'})
    edges = "closed"

    def plan(self, full_df: pd.DataFrame, target_columns: _Columns | None = None,
             selected_render_modes: str | Collection[str] | None = None, output_plot_dir: str | None = None,
             group_by: _GroupBy | None = None, reference_group: str | tuple | None = None,
             column_to_properties: _ColumnToProperties | None = None, show_global_row: bool | None = None,
             show_global_column: bool | None = None, show_count: bool | None = None,
             x_header_list: Sequence | None = None, y_header_list: Sequence | None = None,
             highlight_best_column: str | None = None, highlight_best_row: str | None = None,
             **render_kwargs) -> PlotRequest:
        """Wrapper for enb.analysis.Analyzer.plan (get_df accepts the same parameters), adding support for the
        x_header_list and y_header_list parameters to control the row and column order.

        :param x_header_list: non-empty list of strings corresponding to the x categories (column headers).
          All strings in this list must exist as a category. However, not all categories need to
          be present in this list. If None, all headers are used in alphabetical order.
          Note that this applies to all elements of target_columns - please
          invoke this function multiple times if different headers (or ordering) are needed for
          different elements in target_columns.
        :param y_header_list: non-empty list of strings corresponding to the y categories (row headers).
          All strings in this list must exist as a category. However, not all categories need to
          be present in this list. If None, all headers are used in alphabetical order.
          Note that this applies to all elements of target_columns - please
          invoke this function multiple times if different headers (or ordering) are needed for
          different elements in target_columns.
        :param highlight_best_column: Optionally highlight the best results in each row.
          Must be one of "low", "high" or None.
        :param highlight_best_row:  Optionally highlight the best results in each column.
          Must be one of "low", "high" or None
        :param show_global_row: if True, or if None and self.show_global is True, an extra row is
          added to the analysis, corresponding to not splitting the data into the y categories
          (i.e., considering the average for all possible y categories). Note that if y_header_list is selected,
          averages are considered only for those categories.
        :param show_global_column: like show_global_row, but adds a new column corresponding to not splitting
          into x categories. Note that if x_header_list is selected, averages are considered only for those categories.
        """
        show_global_row = self.show_global_row if show_global_row is None else show_global_row
        show_global_column = self.show_global_column if show_global_column is None \
            else show_global_column
        highlight_best_column = self.highlight_best_column if highlight_best_column is None \
            else highlight_best_column
        highlight_best_row = self.highlight_best_row if highlight_best_row is None \
            else highlight_best_row
        if highlight_best_column is not None and str(highlight_best_column).lower() not in (
                "low", "high"):
            raise ValueError(
                f"Invalid {highlight_best_column=}. Must be one of {('low', 'high', None)}")
        if highlight_best_row is not None and str(highlight_best_row).lower() not in (
                "low", "high"):
            raise ValueError(
                f"Invalid {highlight_best_row=}. Must be one of {('low', 'high', None)}")

        if "show_global" in render_kwargs:
            enb.logger.warn(f"Warning: `show_global` is ignored in {self.__class__.__name__}; "
                            f"use `show_global_row` and/or `show_global_column` instead.")

        render_kwargs = dict(render_kwargs)
        render_kwargs["x_header_list"] = x_header_list
        render_kwargs["y_header_list"] = y_header_list
        render_kwargs["highlight_best_column"] = highlight_best_column
        render_kwargs["highlight_best_row"] = highlight_best_row
        render_kwargs["show_global_row"] = show_global_row
        render_kwargs["show_global_column"] = show_global_column
        return super().plan(full_df=full_df, target_columns=target_columns,
                            selected_render_modes=selected_render_modes,
                            output_plot_dir=output_plot_dir,
                            group_by=group_by,
                            reference_group=reference_group,
                            column_to_properties=column_to_properties,
                            show_count=show_count,
                            **render_kwargs)

    def get_df(self, full_df: pd.DataFrame, target_columns: _Columns,
               selected_render_modes: str | Collection[str] | None = None, output_plot_dir: str | None = None,
               group_by: _GroupBy | None = None, reference_group: str | tuple | None = None,
               column_to_properties: _ColumnToProperties | None = None, show_global_row: bool | None = None,
               show_global_column: bool | None = None, show_count: bool | None = None,
               x_header_list: Sequence | None = None, y_header_list: Sequence | None = None,
               highlight_best_column: str | None = None, highlight_best_row: str | None = None,
               **render_kwargs) -> pd.DataFrame:
        """Analyze and render a table (:meth:`plan` followed by the rendering of that single request; the
        parameters are those of :meth:`plan`).

        :return: a |DataFrame| instance with analysis results
        """
        # pylint: disable=too-many-arguments,arguments-differ
        return self._render_now(self.plan(
            full_df=full_df, target_columns=target_columns, selected_render_modes=selected_render_modes,
            output_plot_dir=output_plot_dir, group_by=group_by, reference_group=reference_group,
            column_to_properties=column_to_properties,
            show_global_row=show_global_row, show_global_column=show_global_column, show_count=show_count,
            x_header_list=x_header_list, y_header_list=y_header_list,
            highlight_best_column=highlight_best_column, highlight_best_row=highlight_best_row,
            **render_kwargs))

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        # Update common rendering kwargs
        column_kwargs = super().update_render_kwargs_one_case(
            column_selection=column_selection, reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df, output_plot_dir=output_plot_dir,
            group_by=group_by, column_to_properties=column_to_properties,
            show_global=None, show_count=show_count,
            **column_kwargs)

        if "global_x_label" not in column_kwargs:
            column_kwargs["global_x_label"] = None
        if "global_y_label" not in column_kwargs:
            column_kwargs["global_y_label"] = None

        for size in ("fig_width", "fig_height"):
            if column_kwargs.get(size) is None:
                column_kwargs[size] = getattr(self, size)

        for group_name, pds in column_kwargs["pds_by_group_name"].items():
            table = [pd for pd in pds if isinstance(pd, enb.analysis.draw.TableData)]
            assert len(table) == 1
            table = table[0]

        if not table.cell_text:
            raise ValueError(f"{type(self).__name__}: there is no category to tabulate for {column_selection} "
                             f"(are there rows?).")

        if column_kwargs["fig_height"] is None:
            column_kwargs["fig_height"] = 0
            column_kwargs["fig_height"] += \
                0.3 * len(table.y_values) * len(column_kwargs["pds_by_group_name"]) \
                + 0.15 * len(column_kwargs["pds_by_group_name"])
        if column_kwargs["fig_width"] is None:
            column_kwargs["fig_width"] = 0.2 * (len(table.x_values) + 1)
            column_kwargs["fig_width"] += 0.25 * max(
                sum(len(cell) for cell in row) for row in table.cell_text)

        # These parameters should not be passed to enb.analysis.draw
        del column_kwargs["x_header_list"]
        del column_kwargs["y_header_list"]
        del column_kwargs["highlight_best_row"]
        del column_kwargs["highlight_best_column"]
        del column_kwargs["show_global_column"]
        del column_kwargs["show_global_row"]

        return column_kwargs

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> ScalarNumericJointSummary:

        return ScalarNumericJointSummary(analyzer=self, full_df=full_df,
                                         target_columns=target_columns,
                                         reference_group=reference_group,
                                         group_by=group_by,
                                         show_global_row=render_kwargs["show_global_row"],
                                         show_global_column=render_kwargs["show_global_column"],
                                         x_header_list=render_kwargs["x_header_list"],
                                         y_header_list=render_kwargs["y_header_list"],
                                         highlight_best_row=render_kwargs["highlight_best_row"],
                                         highlight_best_column=render_kwargs[
                                             "highlight_best_column"])

    def save_analysis_tables(self, group_by: _GroupBy | None, reference_group: str | tuple | None,
                             selected_render_modes: str | Collection[str] | None, summary_df: pd.DataFrame,
                             summary_table: AnalyzerSummary, target_columns: _Columns,
                             column_to_properties: _ColumnToProperties | None, **render_kwargs) -> None:
        """
        Store the joint analysis results in CSV and latex formats.

        If enb.config.options.analysis_dir is None or empty, no analysis is
        performed.
        """
        # pylint: disable=too-many-arguments
        if options.analysis_dir:
            # Generate the base output path
            analysis_output_path = _analysis_csv_path(
                self, target_columns, group_by, reference_group, _render_mode_str(selected_render_modes))
            enb.logger.debug(
                f"Saving analysis results to {analysis_output_path}")
            os.makedirs(os.path.dirname(analysis_output_path), exist_ok=True)

            assert set(selected_render_modes) == {"table"}, \
                f"Only the table render mode is currently supported by {self.__class__.__name__}"

            # Generate CSV tables
            with open(analysis_output_path, "w", encoding="utf-8") as csv_file:
                for x_column, y_column, data_column in target_columns:

                    x_column_name = _column_label(column_to_properties, x_column, str, KeyError)
                    y_column_name = _column_label(column_to_properties, y_column, str, KeyError)
                    data_column_name = _column_label(column_to_properties, data_column, str, KeyError)

                    csv_file.write(
                        f"\n\n# Column selection: "
                        f"{repr(x_column_name)} {repr(y_column_name)} {repr(data_column_name)}\n")

                    for stat in ["avg", "count", "min", "max", "std", "median"]:
                        csv_file.write(f"\n## Statistic: {stat}\n")

                        for _, group_df in summary_df.iterrows():
                            summary_dict = group_df[f"{x_column}_{y_column}_{data_column}_{stat}"]

                            group_label = repr(str(group_df["group_label"]))
                            csv_file.write(f"### Group: {group_label}\n")

                            x_categories, y_categories = self.get_filtered_x_y_categories(
                                x_categories=summary_table.category_to_values[x_column],
                                y_categories=summary_table.category_to_values[y_column],
                                reference_group=summary_table.reference_group)

                            if summary_table.show_global_row and len(y_categories) > 1:
                                y_categories.append(None)
                            if summary_table.show_global_column and len(x_categories) > 1:
                                x_categories.append(None)

                            csv_file.write("," + ",".join(
                                self.global_group_name if x is None else str(x) for x in x_categories) + "\n")
                            number_format = self.number_format if stat != "count" else "{:d}"
                            for y_category in y_categories:
                                csv_file.write(self.global_group_name if y_category is None else str(y_category))
                                for x_category in x_categories:
                                    try:
                                        csv_file.write("," + number_format.format(
                                            summary_dict[(x_category, y_category)]))
                                    except KeyError:
                                        csv_file.write(",")
                                csv_file.write("\n")
                            if summary_table.include_all_group and len(y_categories) > 1:
                                csv_file.write(self.global_group_name)
                                for x_category in x_categories:
                                    try:
                                        csv_file.write("," + number_format.format(
                                            summary_dict[(x_category, None)]))
                                    except KeyError:
                                        csv_file.write(",")
                                csv_file.write("\n")

            # Generate latex tables
            with (open(analysis_output_path[:-4] + ".tex", "w", encoding="utf-8") as latex_file):
                for x_column, y_column, data_column in target_columns:
                    x_column_name = _column_label(column_to_properties, x_column, str, KeyError)
                    y_column_name = _column_label(column_to_properties, y_column, str, KeyError)

                    column_header_count = len(summary_table.category_to_values[x_column])
                    if summary_table.show_global_column and len(x_categories) > 1:
                        column_header_count += 1
                    longest_row_header = max(
                        len(str(y)) for y in summary_table.category_to_values[y_column])
                    if summary_table.include_all_group and len(
                            summary_table.category_to_values[y_column]) > 1:
                        longest_row_header = max(len(self.global_group_name), longest_row_header)
                    longest_row_header += len(r"\textbf{}")

                    latex_file.write(f"\n\n% Column selection: "
                                     f"{repr(x_column_name)} {repr(y_column_name)} {repr(data_column)}\n")
                    for stat in ["avg", "count", "min", "max", "std", "median"]:
                        latex_file.write(f"\n% Statistic: {enb._misc.escape_latex(stat)}\n")
                        latex_file.write(
                            r"\begin{tabular}{l" + "c" * column_header_count + r"}" + "\n")
                        latex_file.write(r"\toprule" + "\n")

                        for _, group_df in summary_df.iterrows():
                            x_categories, y_categories = self.get_filtered_x_y_categories(
                                x_categories=summary_table.category_to_values[x_column],
                                y_categories=summary_table.category_to_values[y_column],
                                reference_group=summary_table.reference_group)

                            summary_dict = group_df[f"{x_column}_{y_column}_{data_column}_{stat}"]
                            number_format = self.number_format if stat != "count" else "{:d}"
                            longest_cell_length = max(
                                max(len(number_format.format(val)) for val in
                                    summary_dict.values()) if summary_dict else 0,
                                (max(len(str(x)) for x in x_categories)) if x_categories else 0) + len(r"\textbf{}")
                            row_header_format = f"{{:{longest_row_header}s}}"
                            cell_format = f"{{:{longest_cell_length}s}}"

                            # Write group separator if there is more than one group
                            if len(summary_df) > 1:
                                group_label = str(group_df["group_label"])
                                latex_file.write("\\midrule\n")
                                latex_file.write(f"\\multicolumn{{{column_header_count + 1}}}{{c}}"
                                                 f"{{{enb._misc.escape_latex(group_label)}}} \\\\\n")
                                latex_file.write("\\midrule\n")

                            if summary_table.show_global_row and len(y_categories) > 1:
                                y_categories.append(None)
                            if summary_table.show_global_column and len(x_categories) > 1:
                                x_categories.append(None)

                            # Write the (sub) table headers
                            latex_file.write(
                                " " * longest_row_header + " & "
                                + " & ".join(cell_format.format(
                                    r"\textbf{" + (self.global_group_name if x is None else str(x)) + r"}")
                                             for x in x_categories)
                                + " \\\\\n")
                            latex_file.write("\\midrule\n")

                            # Write data rows (the "All" one, None, is written below, after a rule)
                            for y_category in (c for c in y_categories if c is not None):
                                latex_file.write(row_header_format.format(
                                    f"\\textbf{{{enb._misc.escape_latex(str(y_category))}}}"))
                                for x_category in x_categories:
                                    highlight = self.should_highlight_cell(
                                        summary_dict=summary_dict, summary_table=summary_table,
                                        x_categories=x_categories, x_category=x_category,
                                        y_categories=y_categories, y_category=y_category)
                                    try:
                                        latex_file.write(
                                            " & " + cell_format.format(
                                                ("\\textbf{" if highlight else "")
                                                + number_format.format(
                                                    summary_dict[(x_category, y_category)])
                                                + ("}" if highlight else "")))
                                    except KeyError:
                                        latex_file.write(" & " + " " * longest_cell_length)
                                latex_file.write(" \\\\\n")
                            if summary_table.show_global_row and len(y_categories) > 1:
                                latex_file.write("\\midrule\n")
                                latex_file.write(row_header_format.format(
                                    f"\\textbf{{{self.global_group_name}}}"))
                                for x_category in x_categories:
                                    highlight = self.should_highlight_cell(
                                        summary_dict=summary_dict, summary_table=summary_table,
                                        x_categories=x_categories, x_category=x_category,
                                        y_categories=y_categories, y_category=None)
                                    try:
                                        latex_file.write(
                                            " & " + cell_format.format(
                                                ("\\textbf{" if highlight else "")
                                                + number_format.format(
                                                    summary_dict[(x_category, None)])
                                                + ("}" if highlight else "")))
                                    except KeyError:
                                        latex_file.write(" & " + " " * longest_cell_length)
                                latex_file.write(" \\\\\n")
                            latex_file.write(r"\bottomrule" + "\n")
                            latex_file.write(r"\end{tabular}" + "\n")

    def should_highlight_cell(self, summary_dict: Mapping, summary_table: ScalarNumericJointSummary,
                              x_categories: Sequence, x_category: object, y_categories: Sequence,
                              y_category: object) -> bool:
        highlight = False
        if (x_category, y_category) not in summary_dict:
            return False  # an empty cell (no data for that combination) is never highlighted

        if summary_table.highlight_best_row:
            if summary_table.highlight_best_row.lower() == "low":
                best_value = min(summary_dict[(x_category, y)]
                                 for y in y_categories
                                 if (x_category, y) in summary_dict)
            else:
                assert summary_table.highlight_best_row.lower() == "high"
                best_value = max(summary_dict[(x_category, y)]
                                 for y in y_categories
                                 if (x_category, y) in summary_dict)
            highlight = highlight or summary_dict[(x_category, y_category)] == best_value
        if summary_table.highlight_best_column:
            if summary_table.highlight_best_column.lower() == "low":
                best_value = min(summary_dict[(x, y_category)]
                                 for x in x_categories
                                 if (x, y_category) in summary_dict)
            else:
                assert summary_table.highlight_best_column.lower() == "high"
                best_value = max(summary_dict[(x, y_category)]
                                 for x in x_categories
                                 if (x, y_category) in summary_dict)
            highlight = highlight or summary_dict[(x_category, y_category)] == best_value

        return highlight

    def get_filtered_x_y_categories(self, x_categories: Iterable, y_categories: Iterable,
                                    reference_group: str | tuple | None) -> tuple[list, list]:
        """Take the list of x and y category values and filter out the reference group if show_reference_group
        is False.
        """
        if reference_group is not None and not self.show_reference_group:
            if reference_group in x_categories and reference_group in y_categories:
                enb.logger.warn(f"Reference group {reference_group} is present "
                                f"both in the row and the column headers. "
                                f"It will only be considered as a reference column and not "
                                f"as a reference row.")
            if reference_group in x_categories:
                x_categories = [c for c in x_categories if c != reference_group]
            elif reference_group in y_categories:
                y_categories = [c for c in y_categories if c != reference_group]
            else:
                enb.logger.warn(f"Warning: trying to remove {reference_group=} from "
                                f"{x_categories=} and {y_categories=}, but it was not found in "
                                f"either")

        return list(x_categories), list(y_categories)


class ScalarNumericJointSummary(ScalarNumericSummary):
    """Summary tables for the ScalarNumericJoinAnalyzer class.
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None, show_global_row: bool | None,
                 show_global_column: bool | None, x_header_list: Sequence | None, y_header_list: Sequence | None,
                 highlight_best_row: str | None, highlight_best_column: str | None) -> None:
        """
        Identical to :meth:`enb.analysis.ScalarNumericSummary.__init__`, but calculates
        the scalar numeric description for each x-category/y-category combination (instead of for all samples,
        like ScalarNumericSummary does).
        It also allows defining the column and row order with x_header_list, y_header_list.

        The following parameters differ from :meth:`enb.analysis.ScalarNumericSummary.__init__`:

        :param reference_group: if not None, it must be either an x-category value (column header)
          or a y-category value (row header). If present, the data columns are subtracted the averages
          of the entries of the selected category so that that column (if an x-category value is selected)
          or that row (if a y-category value is selected) is all zeros, and all other entries are relative
          to the selected category.
        :param x_header_list: non-empty list of strings corresponding to the x categories (column headers).
          All strings in this list must exist as a category. However, not all categories need to
          be present in this list. If None, all headers are used in alphabetical order.
        :param y_header_list: non-empty list of strings corresponding to the y categories (row headers).
          All strings in this list must exist as a category. However, not all categories need to
          be present in this list. If None, all headers are used in alphabetical order.
        :param highlight_best_row: if not None, it must be "low" or "hight", which determines how the best
          element in each column is selected, and highlighted.
        :param highlight_best_column: if not None, it must be "low" or "hight", which determines how the best
          element in each row is selected, and highlighted.
        :param show_global_row: if True, an "All" row is added with the average of all rows (assuming at least
          two rows are present)
        :param show_global_column: if True, an "All" row is added with the average of all columns (assuming at least
          two columns are present)
        """
        AnalyzerSummary.__init__(
            self=self,
            analyzer=analyzer, full_df=full_df, target_columns=target_columns,
            reference_group=reference_group, group_by=group_by,
            include_all_group=None)
        # The categories are compared as text
        if self.reference_group is not None:
            self.reference_group = str(self.reference_group)
        self.show_global_row = show_global_row
        self.show_global_column = show_global_column
        self.highlight_best_row = highlight_best_row
        self.highlight_best_column = highlight_best_column
        self.x_header_list = [str(x) for x in x_header_list] if x_header_list else x_header_list
        self.y_header_list = [str(y) for y in y_header_list] if y_header_list else y_header_list

        self.category_to_values = {}
        for x_column, y_column, data_column in target_columns:
            # Store the list of unique categories (unique values in the x and y columns)
            self.category_to_values[x_column] = sorted(
                (str(o) for o in self.reference_df[x_column].unique()),
                key=lambda o: str.casefold(str(o))) \
                if x_column not in self.category_to_values else self.category_to_values[x_column]
            self.category_to_values[y_column] = sorted(
                (str(o) for o in self.reference_df[y_column].unique()),
                key=lambda o: str.casefold(str(o))) \
                if y_column not in self.category_to_values else self.category_to_values[y_column]

            # Categories can be sorted y lists are manually passed to this analyzer's get_df method
            for header_list, column_name, label in (
                    (x_header_list, x_column, "x"), (y_header_list, y_column, "y")):
                if header_list is not None:
                    if not header_list:
                        raise ValueError(
                            f"Invalid empty {label}_header_list for {self.__class__.__name__}. "
                            f"It must contain at least one element.")
                    for header in header_list:
                        if header not in self.category_to_values[column_name]:
                            raise ValueError(
                                f"Invalid element {repr(header)} in {label}_header_list={header_list} "
                                f"for {self.__class__.__name__}. "
                                f"In this call, it must contain one or more of "
                                f"{self.category_to_values[column_name]}.")
                    self.category_to_values[column_name] = list(header_list)

            # Add the column functions for computing scalar numeric statistics for each (x,y,data) combination
            self.add_joint_scalar_description_columns(
                x_column=x_column, y_column=y_column, data_column=data_column)

        # Plot data elements are computed after all other columns so that they can use the results
        self.move_render_columns_back()

    def add_joint_scalar_description_columns(self, x_column: str, y_column: str, data_column: str) -> None:
        """Add column_functions to this summary table that generate the scalar data
        description of data_column grouped by (x_column, y_column).
        """
        descriptors = ["min", "max", "avg", "std", "median", "count"]
        if self.analyzer._weights is not None:
            descriptors.append("groups")
        for descriptor in descriptors:
            self.add_column_function(
                self,
                fun=functools.partial(self.set_joint_scalar_description,
                                      x_column=x_column, y_column=y_column,
                                      data_column=data_column),
                column_properties=enb.tables.ColumnProperties(
                    name=f"{x_column}_{y_column}_{data_column}_{descriptor}",
                    label=f"{data_column} by {x_column} and {y_column}: {descriptor}",
                    has_dict_values=True))

    def set_joint_scalar_description(self, *args, **kwargs):
        """Set the joint scalar description of a row's column.
        For each descriptor (e.g., min or std), a dictionary is stored indexed by
        the group's (x_column,y_column) categories.
        """
        _self, group_label, row = args
        x_column, y_column, data_column = (
            kwargs[c] for c in ("x_column", "y_column", "data_column"))

        row[f"{x_column}_{y_column}_{data_column}_min"] = dict()
        row[f"{x_column}_{y_column}_{data_column}_max"] = dict()
        row[f"{x_column}_{y_column}_{data_column}_avg"] = dict()
        row[f"{x_column}_{y_column}_{data_column}_std"] = dict()
        row[f"{x_column}_{y_column}_{data_column}_median"] = dict()
        row[f"{x_column}_{y_column}_{data_column}_count"] = dict()
        weights = _self.analyzer._weights
        if weights is not None:
            row[f"{x_column}_{y_column}_{data_column}_groups"] = dict()

        def stats_of(cell_df: pd.DataFrame) -> dict:
            return _self.numeric_series_to_stat_dict(
                cell_df[data_column], weight_keys=None if weights is None else cell_df[weights.column])

        full_df = _self.label_to_df[group_label]
        full_df = full_df[full_df[data_column].notna()
                          & ~full_df[data_column].isin([np.inf, -np.inf])].copy()

        # The categories as text, as in category_to_values (rows without a category are in no cell)
        for column in {x_column, y_column}:
            codes, categories = pd.factorize(full_df[column])
            names = np.array([str(category) for category in categories] + [None], dtype=object)
            full_df[column] = pd.Series(names[codes], index=full_df.index, dtype=object)

        # If a reference group is defined, subtract its average
        if _self.reference_group is not None:
            # The differences of integers are not integers
            if pd.api.types.is_integer_dtype(full_df[data_column]):
                full_df[data_column] = full_df[data_column].astype(float)
            if _self.reference_group in self.category_to_values[x_column]:
                for y_category in self.category_to_values[y_column]:
                    reference_average = _self.pool_mean(full_df[
                        (full_df[y_column] == y_category)
                        & (full_df[x_column] == _self.reference_group)], data_column)
                    full_df.loc[full_df[y_column] == y_category, data_column] -= reference_average
            elif _self.reference_group in self.category_to_values[y_column]:
                for x_category in self.category_to_values[x_column]:
                    reference_average = _self.pool_mean(full_df[
                        (full_df[x_column] == x_category)
                        & (full_df[y_column] == _self.reference_group)], data_column)
                    full_df.loc[full_df[x_column] == x_category, data_column] -= reference_average
            # Without a value of the reference there is no difference: those cells are empty, not 0
            full_df = full_df[full_df[data_column].notna()]

        # Add the (x,y) cell values
        for (x_category, y_category), split_df in full_df.groupby([x_column, y_column]):
            if _self.x_header_list and str(x_category) not in _self.x_header_list:
                continue
            if _self.y_header_list and str(y_category) not in _self.y_header_list:
                continue
            for stat, value in stats_of(split_df).items():
                row[f"{x_column}_{y_column}_{data_column}_{stat}"][
                    (str(x_category), str(y_category))] = value

        # Add the "All" row
        if _self.show_global_row:
            # If a list of y categories is specified, only those are used for the global row "All"
            if _self.y_header_list:
                global_df = full_df[full_df[y_column].apply(str).isin(_self.y_header_list)]
            else:
                global_df = full_df

            for x_category, split_df in global_df.groupby(x_column):
                for stat, value in stats_of(split_df).items():
                    row[f"{x_column}_{y_column}_{data_column}_{stat}"][
                        (str(x_category), None)] = value

        # Add the "All" column
        if _self.show_global_column:
            # If a list of x categories is specified, only those are used for the global column "All"
            if _self.x_header_list:
                global_df = full_df[full_df[x_column].apply(str).isin(_self.x_header_list)]
            else:
                global_df = full_df

            for y_category, split_df in global_df.groupby(y_column):
                for stat, value in stats_of(split_df).items():
                    row[f"{x_column}_{y_column}_{data_column}_{stat}"][(None, y_category)] = value

        # Add the "All"x"All" cell
        if _self.show_global_row and _self.show_global_column:
            global_df = full_df
            if _self.x_header_list:
                global_df = global_df[global_df[x_column].isin(_self.x_header_list)]
            if _self.y_header_list:
                global_df = global_df[global_df[y_column].isin(_self.y_header_list)]
            if len(global_df):  # without values this cell is empty, like any other, not 0
                for stat, value in stats_of(global_df).items():
                    row[f"{x_column}_{y_column}_{data_column}_{stat}"][(None, None)] = value

    def compute_plottable_data_one_case(self, *args, **kwargs):
        _self, group_label, row = args  # pylint: disable=unused-variable
        x_column, y_column, data_column = kwargs["column_selection"]

        assert kwargs["render_mode"] == "table", (f"Only the 'table' render mode is currently "
                                                  f"supported by {_self.analyzer.__class__.__name__}")

        x_categories, y_categories = _self.analyzer.get_filtered_x_y_categories(
            _self.category_to_values[x_column],
            _self.category_to_values[y_column],
            _self.reference_group)

        avg_dict = row[f"{x_column}_{y_column}_{data_column}_avg"]
        cell_text = [[_self.analyzer.number_format.format(avg_dict[(x_category, y_category)])
                      if (str(x_category), str(y_category)) in avg_dict else ""
                      for x_category in x_categories]
                     for y_category in y_categories]

        if _self.show_global_row and len(y_categories) > 1:
            # show_global option
            y_categories.append(_self.analyzer.global_group_name)
            cell_text.append([_self.analyzer.number_format.format(avg_dict[(x_category, None)])
                              if (x_category, None) in avg_dict else ""  # no data in that column at all
                              for x_category in x_categories])

        if _self.show_global_column and len(x_categories) > 1:
            x_categories.append(_self.analyzer.global_group_name)
            if _self.show_global_row and len(y_categories) > 1:
                y_cat_iterable = y_categories[:-1] + [None]
            else:
                y_cat_iterable = y_categories
            cell_text = [row + [_self.analyzer.number_format.format(avg_dict[(None, y_category)])
                                if (None, y_category) in avg_dict else ""]  # no data in that row at all
                         for row, y_category in zip(cell_text, y_cat_iterable)]

        return [enb.analysis.draw.TableData(x_values=x_categories, y_values=y_categories,
                                   cell_text=cell_text, x_label=x_column, y_label=y_column,
                                   cell_alignment=_self.analyzer.cell_alignment,
                                   col_header_aligment=_self.analyzer.col_header_alignment,
                                   row_header_alignment=_self.analyzer.row_header_alignment,
                                   edges=_self.analyzer.edges,
                                   highlight_best_row=_self.highlight_best_row,
                                   highlight_best_column=_self.highlight_best_column)]

    def apply_reference_bias(self) -> None:
        """If applicable, group reference bias is applied when computing the joint scalar descriptions.
        """
        pass
