#!/usr/bin/env python3
"""LaTeX tables of results: :func:`write_latex_table`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import dataclasses
import os
import typing
import numpy as np
import pandas as pd
from enb.tables import clean_column_name
import enb

if TYPE_CHECKING:
    from typing import Any
    from collections.abc import Callable, Iterable, Mapping


LATEX_TABLE_STATISTICS = ("mean", "median", "min", "max", "sum", "std", "range")


@dataclasses.dataclass
class LatexColumn:
    """One column of :func:`write_latex_table`. The same target column may appear in several table columns, each
    with its own statistic (e.g., one for its minimum and another for its maximum).

    :param column: name of the column of the dataframe to summarize over each group.
    :param statistic: one of :data:`LATEX_TABLE_STATISTICS`; "range" shows "min--max" in one cell
      (just the value if both are equal).
    :param format: how each value is shown: a format spec such as ".1f" or "d"; "sci" for scientific notation
      with one mantissa decimal, as $1.2\\times10^{5}$ ("sci:3" for 3 decimals); or a callable value -> str.
    :param header: column header (plain text, escaped for you). If None, the label of the column in
      `column_to_properties` is used when available, else the cleaned column name.
    """
    column: str
    statistic: str = "mean"
    format: typing.Any = ".1f"
    header: typing.Optional[str] = None


def _latex_value(value, fmt: str | Callable[[Any], object]) -> str:
    if callable(fmt):
        return str(fmt(value))
    scientific = fmt == "sci" or str(fmt).startswith("sci:")
    if scientific or str(fmt).endswith("d"):
        # Missing and infinite values have no exponent nor integer: written as the other formats write them
        if value is pd.NA:
            return str(value)
        if isinstance(value, (float, np.floating)) and not np.isfinite(value):
            return str(float(value))  # "nan", "inf" or "-inf"
    if scientific:
        decimals = int(fmt[4:]) if ":" in fmt else 1
        mantissa, exponent = f"{float(value):.{decimals}e}".split("e")
        return f"${mantissa}\\times10^{{{int(exponent)}}}$"
    if str(fmt).endswith("d"):
        value = int(round(float(value)))
    return format(value, fmt)


def write_latex_table(full_df: pd.DataFrame, group_by: str, columns: Iterable[LatexColumn | tuple],
                      output_path: str, column_to_properties: Mapping[str, enb.tables.ColumnProperties] | None = None,
                      group_name_order: Iterable | None = None, group_header: str | None = None) -> str:
    """Write a standalone booktabs `tabular` (no float, no caption: wrap it and \\input it from your document)
    with one row per group of `full_df[group_by]` and one table column per element of `columns`.

    :param full_df: dataframe with the data, one row per sample (e.g., per file).
    :param group_by: name of the column that defines the rows (e.g., "dataset").
    :param columns: list of :class:`LatexColumn` (or `(column, statistic, format)` tuples). Table columns are shown
      in this order, right-aligned except "range" ones, which are centered.
    :param output_path: path of the .tex file to write; its folder is created if needed.
    :param column_to_properties: optional dict column name -> ColumnProperties, to use their labels as headers.
    :param group_name_order: optional list of group names defining the row order; groups not listed
      are omitted. By default, groups are sorted alphabetically ignoring case.
    :param group_header: header of the first column (default: label of `group_by`, or its cleaned name).
    :return: `output_path`
    """
    columns = [c if isinstance(c, LatexColumn) else LatexColumn(*c) for c in columns]
    for col in columns:
        if col.statistic not in LATEX_TABLE_STATISTICS:
            raise ValueError(f"Unknown statistic {col.statistic!r}: use one of {LATEX_TABLE_STATISTICS}.")
    column_to_properties = column_to_properties or {}

    def label_of(name: str) -> str:
        try:
            return column_to_properties[name].label
        except (KeyError, AttributeError):
            return clean_column_name(name)

    groups = dict(list(full_df.groupby(group_by, sort=False)))
    names = list(group_name_order) if group_name_order is not None \
        else sorted(groups, key=lambda n: str(n).lower())
    names = [n for n in names if n in groups]

    def cell(group: pd.DataFrame, col: LatexColumn) -> str:
        # Infinite values give infinite or nan statistics (e.g. the deviation), not an error
        with np.errstate(invalid="ignore"):
            return statistic_text(group, col)

    def statistic_text(group: pd.DataFrame, col: LatexColumn) -> str:
        data = group[col.column]
        if col.statistic == "range":
            low, high = _latex_value(data.min(), col.format), _latex_value(data.max(), col.format)
            return low if low == high else f"{low}--{high}"
        return _latex_value(getattr(data, col.statistic)(), col.format)

    header = [group_header if group_header is not None else label_of(group_by)]
    header += [col.header if col.header is not None else label_of(col.column) for col in columns]
    lines = [r"\begin{tabular}{l" + "".join("c" if c.statistic == "range" else "r" for c in columns) + "}",
             r"\toprule",
             " & ".join(f"\\textbf{{{enb._misc.escape_latex(str(h))}}}" for h in header) + r" \\",
             r"\midrule"]
    for name in names:
        lines.append(" & ".join([enb._misc.escape_latex(str(name))] + [cell(groups[name], c) for c in columns])
                     + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return output_path
