"""The basic types of the cells that the plots of :mod:`enb.analysis` accept, and how each column is classified."""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

from typing import TYPE_CHECKING
import collections.abc
import datetime
import numbers

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Any

NUMBER = "number"
BOOL = "true/false"
TEXT = "text"
LIST = "list"
DICT = "dictionary"
PICTURE = "picture"

#: How each type is named in the messages
_PLURALS = {NUMBER: "numbers", BOOL: "true/false values", TEXT: "text", LIST: "lists", DICT: "dictionaries",
            PICTURE: "pictures"}


class InputTypeError(ValueError):
    """A plot was given a column whose type of values it does not accept."""


def describe_types(kinds: Iterable[str]) -> str:
    """The types as a phrase, e.g., "numbers, true/false values and lists"."""
    names = [_PLURALS[kind] for kind in kinds]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def refuse(plot_name: str, column: str, kind: str, accepted: Iterable[str], detail: str = "") -> InputTypeError:
    """The error of a column whose type is not accepted by a plot."""
    return InputTypeError(f"{plot_name}: the column {column!r} holds {_PLURALS[kind]}, which {plot_name} does not "
                          f"accept{detail}. It accepts {describe_types(accepted)}.")


def is_missing(value: object) -> bool:
    """True for the values of empty cells."""
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    return isinstance(value, (float, np.floating)) and bool(np.isnan(value))


def value_kind(value: object) -> str:
    """The type of the value of one cell (that must not be missing)."""
    if isinstance(value, (bool, np.bool_)):
        return BOOL
    if isinstance(value, (numbers.Number, datetime.date, datetime.timedelta, np.datetime64)):
        return NUMBER
    if isinstance(value, str):
        return TEXT
    if isinstance(value, collections.abc.Mapping):
        return DICT
    if isinstance(value, np.ndarray):
        return LIST if value.ndim <= 1 else PICTURE
    if isinstance(value, (list, tuple, pd.Series, set)):
        # A rectangle of numbers is a picture, anything else is a list
        if len(value) and all(isinstance(row, (list, tuple, np.ndarray)) for row in value):
            try:
                if np.asarray(value).ndim >= 2 and np.asarray(value).dtype.kind in "biuf":
                    return PICTURE
            except ValueError:
                pass
        return LIST
    # Objects of other types are left to the plots of numbers, as always
    return NUMBER


def column_kind(series: pd.Series, column: str, plot_name: str) -> str:
    """The type of the values of a column (NUMBER if it has none). A column that mixes types is an error (numbers
    and true/false are taken as numbers)."""
    if pd.api.types.is_bool_dtype(series.dtype):
        return BOOL
    if pd.api.types.is_numeric_dtype(series.dtype) or pd.api.types.is_datetime64_any_dtype(series.dtype):
        return NUMBER
    found: dict[str, Any] = {}
    for value in series:
        if not is_missing(value):
            found.setdefault(value_kind(value), value)
    if not found:
        return NUMBER
    if set(found) == {NUMBER, BOOL}:
        return NUMBER
    if set(found) == {LIST, PICTURE}:
        return PICTURE
    if len(found) > 1:
        examples = ", ".join(f"{_PLURALS[kind]} (e.g. {value!r:.40})" for kind, value in found.items())
        raise InputTypeError(f"{plot_name}: the column {column!r} mixes types: {examples}. All the cells of a column "
                             f"must be of one type.")
    return next(iter(found))
