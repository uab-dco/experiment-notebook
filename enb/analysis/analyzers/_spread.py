#!/usr/bin/env python3
"""Spread bars (`x_spread=`, `y_spread=`, `center=`, `spread_clip=`) and the glyph of each group (`draw_as=`) of the
plots of two numeric columns: checking of what the user gives, and the statistics of the bars.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/14"

from typing import TYPE_CHECKING
import difflib
import math
import numbers
import numpy as np

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from typing import Any

#: What `draw_as` can say about a group
DRAW_MODES = ("markers", "line", "both")
#: Statistic that marks the center of a group or point
CENTERS = ("mean", "median")


def _suggest(name: object, candidates: Iterable[object]) -> str:
    close = difflib.get_close_matches(str(name), [str(c) for c in candidates], n=1, cutoff=0.6)
    return f" Did you mean {close[0]!r}?" if close else ""


def _is_number(value: object) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, (bool, np.bool_))


def parse_spread(value: object, option: str) -> tuple | None:
    """Check an `x_spread` or `y_spread` value and return it normalized: None, ("minmax",) or
    ("quantiles", low, high). Raise a ValueError if it is not valid."""
    if value is None:
        return None
    valid = "use 'minmax', 'iqr' or a pair of quantiles such as (0.05, 0.95)"
    if isinstance(value, str):
        if value == "minmax":
            return ("minmax",)
        if value == "iqr":
            return ("quantiles", 0.25, 0.75)
        if value == "std":
            raise ValueError(f"{option}='std' is not needed: the bars of one standard deviation are drawn with "
                             f"show_{option[0]}_std=True. For other bars, {valid}.")
        raise ValueError(f"{option}={value!r} is not valid: {valid}.{_suggest(value, ('minmax', 'iqr'))}")
    if isinstance(value, (tuple, list)) and len(value) == 2 and all(_is_number(q) for q in value):
        low, high = float(value[0]), float(value[1])
        if not 0 <= low < high <= 1:
            raise ValueError(f"{option}={value!r}: the quantiles must satisfy 0 <= low < high <= 1.")
        return ("quantiles", low, high)
    raise ValueError(f"{option}={value!r} is not valid: {valid}.")


def parse_center(value: object) -> str:
    """Check `center` and return it."""
    if value not in CENTERS:
        raise ValueError(f"center={value!r} is not valid: use {' or '.join(map(repr, CENTERS))}."
                         f"{_suggest(value, CENTERS)}")
    return value


def parse_spread_clip(value: object) -> tuple[float | None, float | None]:
    """Check `spread_clip` (None, a number for the upper end, or a pair (low, high) with a number or None each) and
    return the pair (clip_low, clip_high)."""
    if value is None:
        return None, None
    if _is_number(value) and math.isfinite(value):
        return None, float(value)
    if isinstance(value, (tuple, list)) and len(value) == 2 \
            and all(v is None or (_is_number(v) and math.isfinite(v)) for v in value):
        return tuple(None if v is None else float(v) for v in value)
    raise ValueError(f"spread_clip={value!r} is not valid: use a finite number (where the bars that go to infinity "
                     f"end) or a pair (low, high), e.g. (None, 70).")


def parse_draw_as(value: object) -> dict:
    """Check `draw_as` (None, or a dict group name -> "markers", "line" or "both"; the name "*" is every other
    group) and return it as a dict (empty if None)."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"draw_as must be a dict that maps group names (or '*', the rest) to 'markers', 'line' or "
                         f"'both', not {value!r}.")
    for name, mode in value.items():
        if mode not in DRAW_MODES:
            raise ValueError(f"draw_as[{name!r}] = {mode!r} is not valid: it must be one of "
                             f"{', '.join(map(repr, DRAW_MODES))}.{_suggest(mode, DRAW_MODES)}")
    return dict(value)


def check_group_names(draw_as: Mapping, group_names: Iterable[object]) -> None:
    """Raise a ValueError if draw_as names a group that does not exist (a typo would otherwise be ignored)."""
    names = [str(name) for name in group_names]
    for name in draw_as:
        if name != "*" and str(name) not in names:
            raise ValueError(f"draw_as names the group {name!r}, which does not exist. The groups are: "
                             f"{', '.join(map(repr, names))}.{_suggest(name, names)}")


def option_errors(options: Mapping[str, Any]) -> list[str]:
    """What is wrong with the values of the spread, center and draw_as options, as a list of messages."""
    errors = []
    for name, check in (("x_spread", lambda v: parse_spread(v, "x_spread")),
                        ("y_spread", lambda v: parse_spread(v, "y_spread")),
                        ("center", parse_center), ("spread_clip", parse_spread_clip), ("draw_as", parse_draw_as)):
        if name in options:
            try:
                check(options[name])
            except ValueError as error:
                errors.append(str(error))
    for axis in "xy":
        if options.get(f"{axis}_spread") is not None and options.get(f"show_{axis}_std"):
            errors.append(f"show_{axis}_std and {axis}_spread both choose the bar of {axis}: remove one of them.")
    return errors


def reaches_infinity(spread: tuple | None) -> bool:
    """True if the bars of this (parsed) spread take the infinite samples into account."""
    return spread is not None and spread[0] != "std"


def _quantile(ordered: np.ndarray, q: float) -> float:
    """The q-quantile (linear interpolation, as numpy) of the sorted values, which may include infinities: a quantile
    between an infinite value and a finite one is infinite (numpy gives nan for inf - inf)."""
    position = q * (len(ordered) - 1)
    below, above = int(math.floor(position)), int(math.ceil(position))
    weight = position - below
    low, high = float(ordered[below]), float(ordered[above])
    if weight == 0 or low == high:
        return low
    if math.isinf(low):
        return low
    if math.isinf(high):
        return high
    return low + (high - low) * weight


def center_and_ends(values: Iterable[float], spread: tuple | None, center: str) -> tuple:
    """(center, low, high) of the samples. The center is the mean or median of the finite ones; NaN samples are
    ignored. The ends of the bar are those of the (parsed) spread, or of one sample standard deviation around the
    center for ("std",); infinite samples count for "minmax" and the quantiles, whose ends can be infinite. Without
    finite samples the center is nan; with `spread` None, the ends are None."""
    values = np.asarray(values, dtype=float)
    values = values[~np.isnan(values)]
    finite = values[np.isfinite(values)]
    constant = len(finite) > 0 and finite.min() == finite.max()
    if len(finite) == 0:
        middle = math.nan
    elif constant:
        middle = float(finite[0])  # exact, so that there is no bar
    else:
        middle = float(np.mean(finite) if center == "mean" else np.median(finite))
    if spread is None:
        return middle, None, None
    if len(values) == 0:
        return middle, math.nan, math.nan
    if spread[0] == "std":
        std = float(np.std(finite, ddof=1)) if len(finite) > 1 and not constant else 0.0
        return middle, middle - std, middle + std
    ordered = np.sort(values)
    if spread[0] == "minmax":
        return middle, float(ordered[0]), float(ordered[-1])
    return middle, _quantile(ordered, spread[1]), _quantile(ordered, spread[2])
