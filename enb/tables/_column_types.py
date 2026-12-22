#!/usr/bin/env python3
"""Private: the type of the values of each column of a table. A row with a value of another type is a failed row.

The expected type of a column does not depend on which row is computed first. It is, in this order:

1. What the column properties declare (`object_class`, `has_dict_values`, `has_iterable_values`, `nan_is_valid`).
2. The type of the values that are stored already (with `overwrite`, if the call does not compute all the stored rows).
3. The most common type among the rows that are computed; in a tie, that of the first of those rows. It is decided by
   the first chunk of the call that has values for the column, and holds for the rest of the call.

int and float are one type: number.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/14"

from typing import TYPE_CHECKING
import collections
import collections.abc
import datetime

import numpy as np
import pandas as pd

import enb
from enb.config import options

if TYPE_CHECKING:
    from collections.abc import Sequence
    from enb.tables import Table

NUMBER = "number"
NDARRAY = "ndarray"
#: Types that are not stored as text: a column stored as text does not accept them
_NOT_TEXT = frozenset((NUMBER, "bool", "bytes", NDARRAY))
_DESCRIPTIONS = {NUMBER: "a number (int or float)", "bool": "a bool", "str": "text (str)", "bytes": "bytes",
                 "datetime": "a date and time", "timedelta": "a time difference"}
MAX_SHOWN_VALUE = 80
_MOST_COMMON = "the most common among the computed rows"
#: Finished rows with a value in a column that are enough to decide its type while the computation goes on
DECIDE_AFTER_ROWS = 8


def value_type(value: object) -> str:
    """Name of the type of a value: number, bool, str, bytes, ndarray, datetime, timedelta or that of its class."""
    if isinstance(value, (bool, np.bool_)):
        return "bool"
    if isinstance(value, np.timedelta64) or isinstance(value, datetime.timedelta):
        return "timedelta"
    if isinstance(value, (int, float, np.integer, np.floating)):
        return NUMBER
    if isinstance(value, str):
        return "str"
    if isinstance(value, bytes):
        return "bytes"
    if isinstance(value, np.ndarray):
        return NDARRAY
    if isinstance(value, (datetime.datetime, np.datetime64)):
        return "datetime"
    return type(value).__name__


def _shown(value: object) -> str:
    text = " ".join(repr(value).split())
    return text if len(text) <= MAX_SHOWN_VALUE else text[:MAX_SHOWN_VALUE - 3] + "..."


def _is_missing(value: object) -> bool:
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    return isinstance(value, (float, np.floating)) and value != value


class ColumnTypes:
    """The types of the columns of a table during one get_df call (all of its chunks)."""

    def __init__(self, table: Table, target_indices: Sequence, overwrite: bool | int | None) -> None:
        """
        :param target_indices: all the indices of the get_df call.
        :param overwrite: True if the call computes the stored values again.
        """
        self.persisted = table.persistence_folder is not None
        columns = table._persistent_columns()  # pylint: disable=protected-access
        #: The columns whose values are checked
        self.columns = [c for c in columns if c in table.column_to_properties and c not in table.indices
                        and c not in ("row_created", "row_updated")]
        #: column -> ColumnProperties
        self.properties = {c: table.column_to_properties[c] for c in self.columns}
        #: column -> (type, why), for the columns whose type is known and not declared
        self.decided = {}
        #: Columns stored as text whose type was not recorded: any type that is stored as text may be theirs
        self.text_columns = set()
        #: Declared columns that are known to hold values that fit: stored before the call, or computed by it
        self.fitting = set()
        if self.persisted:
            self._read_stored(table, target_indices, overwrite)

    def _read_stored(self, table: Table, target_indices: Sequence, overwrite: bool | int | None) -> None:
        # pylint: disable=protected-access
        store = table._get_store()
        if store is None or not store.exists() or not store.row_count:
            return
        if overwrite:
            locs = set(table._stored_locs(target_indices, store))
            if sum(1 for loc in locs if store.contains(loc)) == store.row_count:
                return  # every stored value is computed again
        storage = enb.tables._storage
        kinds, nulls, recorded, row_count = store.kinds, store.nulls, store.value_types, store.row_count
        names = {storage.KIND_INT: NUMBER, storage.KIND_FLOAT: NUMBER, storage.KIND_BOOL: "bool"}
        for column in self.columns:
            kind = kinds.get(column)
            if kind is None or kind == storage.KIND_NULL or nulls.get(column, 0) >= row_count:
                continue
            if self.declared(column) is not None:
                self.fitting.add(column)
                continue
            name = names.get(kind, recorded.get(column))
            if kind == storage.KIND_BINARY and name != "bytes":
                continue  # not recorded: it may be a column that was declared as a list or an object before
            if name is None:
                self.text_columns.add(column)
            else:
                self.decided[column] = (name, "that of the values already stored")

    def declared(self, column: str) -> tuple[str, str] | None:
        """(type, why) if the properties of the column declare it."""
        properties = self.properties[column]
        if getattr(properties, "object_class", None) is not None:
            return "object", f"declared with object_class={properties.object_class.__name__}"
        if properties.has_dict_values:
            return "dictionary", "declared with has_dict_values=True"
        if properties.has_iterable_values:
            return "iterable", "declared with has_iterable_values=True"
        if getattr(properties, "nan_is_valid", False):
            return NUMBER, "declared with nan_is_valid=True"
        return None

    def expected(self, column: str) -> tuple[str, str] | None:
        """(type, why) of a column, or None if it is not known yet."""
        return self.declared(column) or self.decided.get(column)

    def unstorable(self, column: str, value: object) -> str | None:
        """Why the value cannot be stored in the column, or None if it can (or nothing is stored)."""
        if not self.persisted:
            return None
        properties = self.properties[column]
        if enb.tables._encoding.special_kind(properties) is None:
            return "numpy arrays are not stored" if isinstance(value, np.ndarray) else None
        try:
            enb.tables._encoding.encode_cell(value, column, properties)
        except enb.tables._encoding.ColumnEncodingError as ex:
            return str(ex)
        return None

    def mismatch(self, column: str, value: object) -> str | None:
        """None if the value fits the type of the column, else what is wrong with it. The type must be known, unless
        the column is stored as text of a type that was not recorded."""
        declared = self.declared(column)
        expected = declared or self.decided.get(column)
        name, why = expected or ("text", "that of the values already stored")
        if name == "object":
            fits = isinstance(value, self.properties[column].object_class)
        elif name == "dictionary":
            fits = isinstance(value, collections.abc.Mapping)
        elif name == "iterable":
            fits = isinstance(value, collections.abc.Iterable) \
                and not isinstance(value, (str, bytes, collections.abc.Mapping))
        elif expected is None:
            fits = value_type(value) not in _NOT_TEXT
        else:
            fits = value_type(value) == name
        if fits:
            reason = self.unstorable(column, value) if declared else None
            return f"column {column!r}: the {type(value).__name__} cannot be stored: {reason}" if reason else None
        return (f"column {column!r}: found {type(value).__name__} {_shown(value)}, "
                f"expected {self._describe(column, name)} ({why})")

    def _describe(self, column: str, name: str) -> str:
        if name == "object":
            return f"a {self.properties[column].object_class.__name__}"
        descriptions = {"dictionary": "a dictionary", "iterable": "a list or tuple", **_DESCRIPTIONS}
        return descriptions.get(name, f"a {name}")


class RowTypes:
    """Checks the types of the rows of one computation (a chunk of a get_df call)."""

    def __init__(self, types: ColumnTypes, total: int, loaded_df: pd.DataFrame, overwrite: bool | int | None,
                 private_index_column: str) -> None:
        """
        :param total: the number of rows of the computation.
        :param loaded_df: the stored rows that are being computed, indexed by loc: the values that they already had
          are not computed, so they are not checked.
        """
        self.types = types
        self.total = total
        self.loaded_df = loaded_df
        self.overwrite = overwrite
        self.private_index_column = private_index_column
        #: column -> how many of the finished rows have each type (of the columns of unknown type)
        self.counts = collections.defaultdict(collections.Counter)
        #: Finished rows that cannot be stored until the types of their columns are known
        self.held = []
        #: (loc, column) -> result of ColumnTypes.mismatch, which can be costly
        self.verdicts = {}

    def _mismatch(self, row: pd.Series, column: str, value: object) -> str | None:
        key = row[self.private_index_column], column
        if key not in self.verdicts:
            self.verdicts[key] = self.types.mismatch(column, value)
        return self.verdicts[key]

    def computed_values(self, row: pd.Series) -> dict:
        """column -> value of the cells of the row that were just computed and are not empty."""
        loc = row[self.private_index_column]
        stored = loc in self.loaded_df.index
        values = {}
        for column in self.types.columns:
            if column not in row or _is_missing(row[column]):
                continue
            value = row[column]
            if stored and not (self.overwrite and (not options.selected_columns
                                                   or column in options.selected_columns)):
                loaded = self.loaded_df.at[loc, column]
                if not _is_missing(loaded) and value_type(loaded) == value_type(value):
                    continue
            values[column] = value
        return values

    def _countable(self, column: str, value: object) -> bool:
        return column not in self.types.text_columns or value_type(value) not in _NOT_TEXT

    def savable(self, rows: list) -> list:
        """Of these finished rows and those held before, the ones that can be stored already: their values fit the
        types of their columns. A type that is not known yet is decided here when most of the finished rows with a value
        in the column have it, once there are DECIDE_AFTER_ROWS of them (or they are more than half of the rows of the
        computation). Until then those rows are held: they are few, so that rows are saved while the others run."""
        waiting = []
        for row in rows:
            values = self.computed_values(row)
            waiting.append((row, values))
            for column, value in values.items():
                if self.types.expected(column) is None and self._countable(column, value):
                    self.counts[column][value_type(value)] += 1
        for column, counts in self.counts.items():
            if self.types.expected(column) is not None:
                continue
            name, count = counts.most_common(1)[0]
            finished = sum(counts.values())
            if name != NDARRAY and 2 * count > finished \
                    and (finished >= DECIDE_AFTER_ROWS or 2 * count > self.total):
                self.types.decided[column] = (name, _MOST_COMMON)
        result, held = [], []
        for row, values in self.held + waiting:
            if any(self.types.expected(column) is None for column in values):
                held.append((row, values))
            elif not any(self._mismatch(row, column, value) for column, value in values.items()):
                result.append(row)
        self.held = held
        return result

    def check(self, results: list) -> list:
        """Decide the types that are not known yet, from all the rows of the computation (`results`, in the order of
        the target indices, with an exception for those that failed). Return the results with a
        :class:`enb.tables._failures.MistypedRow` in the place of the rows with values that do not fit."""
        rows = [(position, self.computed_values(result)) for position, result in enumerate(results)
                if not isinstance(result, Exception)]
        by_column = collections.defaultdict(list)
        for _, values in rows:
            for column, value in values.items():
                by_column[column].append(value)

        skipped = set()  # columns whose problem is not one row's: the error of storing them tells it
        for column, values in by_column.items():
            if self.types.expected(column) is None:
                countable = [value for value in values if self._countable(column, value)]
                if not countable:
                    continue
                names = [value_type(value) for value in countable]
                counts = collections.Counter(names)
                # The most common; in a tie, one that can be stored, then that of the first row
                name = min(counts, key=lambda n: (-counts[n], n == NDARRAY, names.index(n)))
                if name == NDARRAY and self.types.persisted:
                    skipped.add(column)
                    continue
                self.types.decided[column] = (name, _MOST_COMMON)
            elif self.types.declared(column) is not None and column not in self.types.fitting:
                if all(self.types.mismatch(column, v) and self.types.unstorable(column, v) for v in values):
                    skipped.add(column)
                else:
                    self.types.fitting.add(column)

        results = list(results)
        for position, values in rows:
            problems = [problem for column, value in values.items() if column not in skipped
                        for problem in [self._mismatch(results[position], column, value)] if problem]
            if problems:
                results[position] = enb.tables._failures.MistypedRow("; ".join(problems))
        return results
