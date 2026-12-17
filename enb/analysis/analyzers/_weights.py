#!/usr/bin/env python3
"""Statistics in which every group of rows weighs the same: the `weight_by` and `weight_mode` options of the analyzers.

Without them, every row weighs the same in each mean, standard deviation or histogram. With `weight_by=<column>`, the
rows that are pooled in one statistic (an "All" group, a group, a cell of a table) are split by the value of that
column, and each of those parts weighs the same, however many rows it has. Example, with the parts A (the values 1, 2
and 3) and B (the value 10):

=================================  ======  ====
rows pooled                        mean    std
=================================  ======  ====
every row the same (default)       4.00    4.08
`weight_mode="group"`              6.00    4.95
`weight_mode="group_means"`        6.00    5.66
=================================  ======  ====

The mean is the mean of the means of the parts in both modes. They differ in the spread: "group" is the spread of the
rows, each with the weight of its part (see :func:`weighted_stats`), and "group_means" that of the means of the
parts. If the pooled rows are of a single part, or all the parts have as many rows, the mean and the standard
deviation of "group" are those of the default.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pandas as pd

#: How the groups of rows weigh in a statistic: the default, with every row the same, and the two ways of giving every
#: group the same weight
WEIGHT_MODES = ("rows", "group", "group_means")


@dataclasses.dataclass(frozen=True)
class WeightSpec:
    """What is given to `weight_by` and `weight_mode`. Use :func:`parse_weighting` to build one."""
    #: Name of the column whose values define the parts that weigh the same
    column: str
    #: "group" or "group_means"
    mode: str = "group"

    @property
    def key(self) -> tuple[str, str]:
        """What identifies this weighting among those of the other requests (for the cache of statistics)."""
        return self.column, self.mode


def parse_weighting(weight_by: object, weight_mode: object = None) -> WeightSpec | None:
    """The :class:`WeightSpec` of the options `weight_by` and `weight_mode`, or None if every row weighs the same (no
    `weight_by`, or `weight_mode="rows"`). Raise a ValueError for a mode that does not exist, or for a mode with no
    column."""
    if weight_mode is not None and weight_mode not in WEIGHT_MODES:
        raise ValueError(f"weight_mode={weight_mode!r} is not one of {', '.join(map(repr, WEIGHT_MODES))}.")
    if weight_by is None:
        if weight_mode not in (None, "rows"):
            raise ValueError(f"weight_mode={weight_mode!r} needs weight_by, the column that defines the groups that "
                             f"weigh the same.")
        return None
    if not isinstance(weight_by, str):
        raise ValueError(f"weight_by must be the name of a column, not {weight_by!r}.")
    if weight_mode == "rows":
        return None
    return WeightSpec(weight_by, weight_mode or "group")


def check_keys(keys: pd.Series, column: str) -> None:
    """Raise a ValueError naming the rows that have no value in the `weight_by` column."""
    missing = keys.isna()
    if missing.any():
        rows = list(keys.index[missing])
        shown = ", ".join(repr(row) for row in rows[:5]) + (f" and {len(rows) - 5} more" if len(rows) > 5 else "")
        raise ValueError(f"weight_by={column!r}: {len(rows)} rows have no value in that column, so they belong to no "
                         f"group (rows: {shown}).")


def part_codes(keys: object) -> tuple[np.ndarray, int]:
    """(the number of the part of each row, number of parts) for the values of the `weight_by` column."""
    codes, uniques = pd.factorize(pd.Series(keys), sort=False)
    return codes, len(uniques)


def row_weights(keys: object) -> np.ndarray:
    """The weight of each row, adding up to 1: every part (the rows that have the same key) weighs the same, shared
    among its rows. All the rows of the same part weigh the same."""
    codes, count = part_codes(keys)
    if not len(codes):
        return np.zeros(0)
    sizes = np.bincount(codes, minlength=count)
    return 1.0 / (count * sizes[codes])


def weighted_stats(values: object, keys: object, mode: str = "group") -> dict[str, float]:
    """The mean ("avg") and standard deviation ("std") of `values`, with every part (the rows with the same key)
    weighing the same, and the number of parts ("groups"). `values` must be finite and not empty.

    - "group": the mean is that of the means of the parts, and the standard deviation that of the rows with the weights
      w (adding up to 1) of :func:`row_weights`, corrected for them: ``sum(w (x - mean)^2) / (1 - sum(w^2))``, the unbiased
      variance for reliability weights. With equal weights it is the usual one, with ``n - 1`` in the denominator.
    - "group_means": the standard deviation of the means of the parts (with ``n - 1``); 0 if there is a single part.
    """
    values = np.asarray(values, dtype=float)
    codes, count = part_codes(keys)
    sizes = np.bincount(codes, minlength=count)
    means = np.bincount(codes, weights=values, minlength=count) / sizes
    mean = float(means.mean())
    if mode == "group_means":
        std = float(np.std(means, ddof=1)) if count > 1 else 0.0
    elif mode == "group":
        weights = row_weights(keys)
        spare = 1.0 - float(np.sum(weights ** 2))
        std = float(np.sqrt(max(0.0, np.sum(weights * (values - mean) ** 2) / spare))) if spare > 1e-12 else 0.0
    else:
        raise ValueError(f"weight_mode={mode!r} is not one of {', '.join(map(repr, WEIGHT_MODES[1:]))}.")
    return dict(avg=mean, std=std, groups=count)
