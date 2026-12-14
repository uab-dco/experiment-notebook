#!/usr/bin/env python3
"""The points of the line plots that stand for several rows, each with the mean and the standard deviation of its rows:
the rows whose x is near a target value (`targets=` and `tolerance=`), the rows of the tasks with the same value of a
parameter (`target_param=`) or, in plain lines, the rows with the same x.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

from typing import TYPE_CHECKING
import math
import numbers
import natsort
import numpy as np
import pandas as pd
from enb.analysis import draw

from enb.analysis.analyzers import _spread

if TYPE_CHECKING:
    from collections.abc import Hashable, Iterable, Mapping, Sequence
    from typing import Any

#: Column added to the analyzed dataframe with the value of `target_param` of each row
KEY_COLUMN = "__enb_target__"


def _is_number(value: object) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, (bool, np.bool_))


def target_list(targets: object) -> list:
    """The `targets` option as a list (a single value is accepted too)."""
    if isinstance(targets, str) or _is_number(targets):
        targets = [targets]
    return [value.item() if isinstance(value, np.generic) else value for value in targets]


def half_width(tolerance: float | str, target: float) -> float:
    """Largest distance to `target` of the x of the rows that are gathered for it: `tolerance` is a number, in the units
    of x, or a percentage of the target such as "10%". Raise a ValueError if it is neither."""
    try:
        if isinstance(tolerance, str):
            text = tolerance.strip()
            if not text.endswith("%"):
                raise ValueError
            value = float(text[:-1]) / 100 * abs(target)
            valid = math.isfinite(value) and float(text[:-1]) >= 0
        else:
            valid = _is_number(tolerance) and math.isfinite(tolerance) and tolerance >= 0
            value = float(tolerance) if valid else 0.0
    except ValueError:
        valid, value = False, 0.0
    if not valid:
        raise ValueError(f"tolerance={tolerance!r} is not valid: give a number that is not negative, in the units of x "
                         f"(e.g. tolerance=0.1), or a percentage of each target (e.g. tolerance=\"10%\").")
    return value


def option_errors(targets: object, tolerance: object, target_param: object) -> list[str]:
    """What is wrong with the values of `targets`, `tolerance` and `target_param` (nothing if none is given)."""
    errors = []
    if target_param is not None and not isinstance(target_param, str):
        errors.append(f"target_param={target_param!r} must be the name of a task parameter or of a column.")
    if target_param is not None and tolerance is not None:
        errors.append("tolerance has no effect with target_param, which groups the rows by the exact value of the "
                      "parameter: remove one of them.")
    if targets is None:
        if tolerance is not None and target_param is None:
            errors.append("tolerance has no effect without targets.")
        return errors
    try:
        values = target_list(targets)
    except TypeError:
        return errors + [f"targets={targets!r} must be a list of values."]
    if not values:
        errors.append("targets is empty.")
    if target_param is None:
        if not all(_is_number(v) and math.isfinite(v) for v in values):
            errors.append(f"targets={targets!r} must be finite numbers, in the units of x.")
        elif tolerance is None:
            errors.append("targets needs tolerance: a number in the units of x (e.g. tolerance=0.1) or a percentage of "
                          "each target (e.g. tolerance=\"10%\"). To group by the target of each task, without "
                          "tolerance, use target_param.")
        else:
            try:
                half_width(tolerance, 1)
            except ValueError as ex:
                errors.append(str(ex))
    return errors


def parameter_values(full_df: pd.DataFrame, name: str) -> pd.Series:
    """The value of `name` of each row: that of the column with that name, or else that of the parameter in the
    `param_dict` of its task (missing if the task does not have it). Numbers are returned as floats, anything else as
    text."""
    if name in full_df.columns:
        values = list(full_df[name])
    else:
        dicts = list(full_df["param_dict"]) if "param_dict" in full_df.columns else []
        if not any(isinstance(d, dict) and name in d for d in dicts):
            known = sorted({str(key) for d in dicts if isinstance(d, dict) for key in d})
            raise ValueError(f"target_param={name!r} is not a column of the table nor a parameter of any task"
                             + (f" (the task parameters are {', '.join(map(repr, known))})." if known else "."))
        values = [d.get(name) if isinstance(d, dict) else None for d in dicts]
    values = [None if pd.api.types.is_scalar(v) and pd.isna(v) else v for v in values]
    if all(v is None or _is_number(v) for v in values):
        return pd.Series([np.nan if v is None else float(v) for v in values], index=full_df.index, dtype=float)
    return pd.Series([None if v is None else str(v) for v in values], index=full_df.index, dtype=object)


def parameter_targets(keys: pd.Series, targets: object) -> list:
    """The values of the parameter that get a point: those in `targets`, or else all those found, sorted."""
    numeric = pd.api.types.is_float_dtype(keys)
    if targets is not None:
        values = target_list(targets)
        if numeric and not all(_is_number(v) for v in values):
            raise ValueError(f"targets={targets!r} must be numbers, as the values of target_param are.")
        return list(dict.fromkeys(float(v) if numeric else str(v) for v in values))
    found = list(pd.unique(keys.dropna()))
    return sorted(float(v) for v in found) if numeric else natsort.natsorted(found, alg=natsort.IGNORECASE)


def _point(target: Hashable | None, x_values: np.ndarray, y_values: np.ndarray, center: str = "mean",
           spreads: tuple = (None, None)) -> dict[str, Any]:
    """Mean (or median, see `center`) and sample standard deviation of the rows of a point (0 for a single row, NaN
    without rows). With a (parsed, see :mod:`enb.analysis.analyzers._spread`) spread for x or y, also the ends of its
    bar (`x_low`, `x_high`...). Infinite values are not part of the center nor of the standard deviation."""
    point = {"target": target, "rows": len(x_values)}
    for name, values, spread in zip("xy", (x_values, y_values), spreads):
        finite = values[np.isfinite(values)]
        point[f"{name}_avg"] = float(np.mean(finite)) if len(finite) else math.nan
        point[f"{name}_std"] = math.nan if not len(finite) else (
            0.0 if len(finite) == 1 or np.all(finite == finite[0]) else float(np.std(finite, ddof=1)))
        if center != "mean" or spread is not None:
            middle, low, high = _spread.center_and_ends(values, spread, center)
            point[f"{name}_avg"] = middle
            if spread is not None:
                point[f"{name}_low"], point[f"{name}_high"] = low, high
    return point


def _usable(values: np.ndarray, spread: tuple | None) -> np.ndarray:
    """The values that count: the finite ones, and the infinite ones if the bar of the axis can show them."""
    return ~np.isnan(values) if _spread.reaches_infinity(spread) else np.isfinite(values)


def gather(x_series: pd.Series, y_series: pd.Series, targets: Iterable, tolerance: float | str | None = None,
           keys: pd.Series | None = None, center: str = "mean", spreads: tuple = (None, None)) -> dict[str, Any]:
    """The point of each target: with `keys` None, from the rows whose x is within the tolerance of the target (a row
    within two windows counts in both); else from the rows whose key is the target. Rows without a finite x and y are
    never used, but for infinite values that a spread of `spreads` (x, y) can show. `center` and `spreads`: see
    :func:`_point`.

    :return: a dict with `points` (one per target, in order, also those without rows), `rows` (the x and y of the rows
      used), and the counts `total`, `not_finite` (without finite x or y), `without_value` (without key), `outside`
      (in no point) and `repeated` (in more than one point).
    """
    x_values = pd.to_numeric(x_series).to_numpy(dtype=float, na_value=np.nan)
    y_values = pd.to_numeric(y_series).to_numpy(dtype=float, na_value=np.nan)
    finite = _usable(x_values, spreads[0]) & _usable(y_values, spreads[1])
    has_key = np.ones(len(x_values), dtype=bool) if keys is None else keys.notna().to_numpy()
    used = np.zeros(len(x_values), dtype=int)
    points = []
    for target in targets:
        if keys is None:
            # The margin keeps inside the values that are at the limit but for rounding, e.g. 1.1 for 1 and 0.1
            inside = np.abs(x_values - target) <= half_width(tolerance, target) + 1e-9 * max(1.0, abs(target))
        elif pd.api.types.is_float_dtype(keys):
            inside = np.isclose(keys.to_numpy(dtype=float), target, rtol=1e-9, atol=0)
        else:
            inside = (keys == target).to_numpy(dtype=bool)
        selected = inside & finite
        used += selected
        points.append(_point(target, x_values[selected], y_values[selected], center, spreads))
    drawn = (used > 0) & np.isfinite(x_values) & np.isfinite(y_values)
    return {"points": points, "rows": (x_values[drawn], y_values[drawn]), "total": len(x_values),
            "not_finite": int((~finite).sum()), "without_value": int((finite & ~has_key).sum()),
            "outside": int((finite & has_key & (used == 0)).sum()), "repeated": int((used > 1).sum())}


def same_x(x_series: pd.Series, y_series: pd.Series, center: str = "mean",
           y_spread: tuple | None = None) -> dict[str, Any]:
    """The points of a plain line: one per distinct x, sorted by x, with the mean (or median) and standard deviation of
    the y of its rows, and the ends of the bar of `y_spread`, if given. Rows without x or without a finite y (or an
    infinite one that the spread can show) are not used. Same format as :func:`gather` (only `points` and `rows`)."""
    y_values = y_series.to_numpy(dtype=float, na_value=np.nan)
    if pd.api.types.is_numeric_dtype(x_series):
        valid = np.isfinite(x_series.to_numpy(dtype=float, na_value=np.nan))
    else:
        valid = x_series.notna().to_numpy()
    valid &= _usable(y_values, y_spread)
    frame = pd.DataFrame({"x": x_series.to_numpy()[valid], "y": y_values[valid]})
    points = []
    for x_value, group in frame.groupby("x", sort=True):
        point = _point(None, group["y"].to_numpy(), group["y"].to_numpy(), center, (None, y_spread))
        point.update(x_avg=x_value, x_std=0.0)
        points.append(point)
    drawn = frame[np.isfinite(frame["y"])]
    return {"points": points, "rows": (drawn["x"].to_numpy(), drawn["y"].to_numpy())}


def bars(analyzer: Any, x_values: Sequence, y_values: Sequence, below: Sequence, above: Sequence, vertical: bool,
         clip: tuple = (None, None)) -> draw.ErrorLines:
    """The bars of the points: `below` and `above` are the lengths of each side (negative if the bar does not reach the
    point, infinite if it goes on to infinity, and then drawn at `clip` (low, high) if given)."""
    return draw.ErrorLines(
        x_values=x_values, y_values=y_values, marker_size=0, alpha=analyzer.secondary_alpha,
        err_neg_values=below, err_pos_values=above, line_width=analyzer.secondary_line_width, vertical=vertical,
        clip_low=clip[0], clip_high=clip[1])


def sides(center: float, low: float, high: float) -> tuple[float, float]:
    """The lengths of the two sides of a bar from low to high around center (see :class:`enb.analysis.ErrorLines`)."""
    return center - low, high - center


def spread_plds(analyzer: Any, points: list[dict[str, Any]], rows: tuple, show_x_std: bool, show_y_std: bool,
                spreads: tuple = (None, None), clip: tuple = (None, None)) -> list:
    """What the lines of points draw besides the line itself: the bars of the points whose rows differ (those of the
    spread of `spreads` (x, y), or else of one standard deviation on the axes that are shown), and the rows, faintly,
    with the `show_individual_samples` option of the analyzer."""
    plds = []
    for axis, shown, spread in zip("xy", (show_x_std, show_y_std), spreads):
        if spread is not None:
            found = [p for p in points if not p[f"{axis}_low"] == p[f"{axis}_avg"] == p[f"{axis}_high"]]
            lengths = [sides(p[f"{axis}_avg"], p[f"{axis}_low"], p[f"{axis}_high"]) for p in found]
        else:
            found = [p for p in points if shown and p[f"{axis}_std"] > 0]
            lengths = [(p[f"{axis}_std"], p[f"{axis}_std"]) for p in found]
        if found:
            plds.append(bars(analyzer, [p["x_avg"] for p in found], [p["y_avg"] for p in found],
                             [below for below, _ in lengths], [above for _, above in lengths], axis == "y", clip))
    x_rows, y_rows = rows
    if analyzer.show_individual_samples and len(x_rows):
        plds.append(draw.ScatterData(x_values=x_rows, y_values=y_rows, alpha=0.5 * analyzer.secondary_alpha,
                                     marker_size=5 * analyzer.secondary_marker_size,
                                     extra_kwargs=dict(linewidths=0)))
    return plds


def report_lines(report_by_group: Mapping[str, Mapping[str, Any]], target_param: str | None) -> list[str]:
    """What the user must know about the rows and targets of a plot with targets, one sentence per line: rows that are
    not in any point, targets without rows, and groups whose points are means of different numbers of rows."""
    reports = list(report_by_group.values())
    total = sum(r["total"] for r in reports)
    lines = []
    for count, what in ((sum(r["outside"] for r in reports),
                         "outside every target window" if target_param is None else
                         f"of values of {target_param!r} that are not in targets"),
                        (sum(r["without_value"] for r in reports), f"without a value of {target_param!r}"),
                        (sum(r["not_finite"] for r in reports), "without a finite x or y")):
        if count:
            lines.append(f"{count} of {total} rows are {what} and are left out.")
    repeated = sum(r["repeated"] for r in reports)
    if repeated:
        lines.append(f"The target windows overlap: {repeated} rows count in more than one point.")
    # Group names may have commas (several group_by columns), so lists of them are separated by semicolons
    empty = [str(name) for name, r in report_by_group.items() if not any(p["rows"] for p in r["points"])]
    if empty:
        lines.append(f"Groups without any point, not shown: {'; '.join(empty)}.")
    shown = {str(name): r for name, r in report_by_group.items() if str(name) not in empty}
    if not shown:
        return lines
    label = lambda target: f"{target:g}" if _is_number(target) else str(target)
    for index, point in enumerate(next(iter(shown.values()))["points"]):
        missing = [name for name, r in shown.items() if not r["points"][index]["rows"]]
        if missing:
            lines.append(f"Target {label(point['target'])}: no rows, so no point, for {'; '.join(missing)}.")
    for name, report in shown.items():
        counts = {label(p["target"]): p["rows"] for p in report["points"] if p["rows"]}
        if len(set(counts.values())) > 1:
            lines.append(f"{name}: its points are means of different numbers of rows (target: rows, "
                         + ", ".join(f"{target}: {count}" for target, count in counts.items()) + ").")
    return lines
