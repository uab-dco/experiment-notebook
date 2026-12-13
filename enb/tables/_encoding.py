"""Encoding of the cells of Table columns that hold non-scalar values (dicts, lists, tuples...) or objects,
in the persistence store (:mod:`enb.tables._storage`) and in the CSV files.

Column types
------------

- Dict/list/tuple columns (``has_dict_values``, ``has_iterable_values``): the values are restricted to Python
  literals (dict, list, tuple, set, frozenset, str, bytes, int, float, bool, None and complex, nested).
- Object columns, declared with ``enb.tables.ColumnProperties(name, object_class=MyClass)``: the cells hold instances
  of MyClass, which is either a dataclass (its fields are stored, shallow: ``{f.name: getattr(obj, f.name)}``)
  or a class with an instance method ``to_dict(self) -> dict`` and a classmethod ``from_dict(cls, d) -> MyClass``.
  The dict must only contain the literals above (nested objects are the business of the class: its
  `to_dict` must return plain data). Arbitrary pickled objects are NOT supported.

Safety model
------------

The cells are stored as `pickle.dumps(value_or_dict, protocol=4)` in a binary column. Stored data are NEVER
loaded with `pickle.loads` or a plain `pickle.Unpickler`: a pickle can run arbitrary code when loaded, and persistence
files can come from anywhere (a shared folder, a dataset, a sync service). All the decoding goes through
:class:`SafeUnpickler`, which refuses every *global* (class or function lookup) except `builtins.complex`
(protocol 4 needs no other global for literal values). The class used to rebuild the objects of an object column
comes only from the column declaration in the code, never from the stored data, so stored data can never name
a class to import or call. Values that cannot be stored this way fail at write time with a
:class:`ColumnEncodingError` that names the column and the offending value: the encoded bytes are checked with the safe
loader before they are stored, so a table never holds a cell that it cannot read back. The first object of each
encoded batch is also rebuilt with `from_dict` as a sanity check (all of them if `VERIFY_ALL_OBJECTS` is True).

numpy scalars in dict/list/tuple columns are stored as Python scalars. numpy arrays are refused (in any column)
when the rows are stored, with an error that says to return `array.tolist()`.

CSV files: the export of the persistence store writes `repr(value)` for dict/list/tuple columns (as previous enb
versions did) and `repr(dict)` of the dict form of the objects of object columns, and the import reads them with
``ast.literal_eval``. Old CSV files whose object cells are the `repr` of pickled bytes are never unpickled: those cells
are treated as empty (the rows are recomputed when needed).
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

from typing import TYPE_CHECKING
import ast
import dataclasses
import io
import pickle
import re

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import IO, Any
    from enb.tables.columns import ColumnProperties

#: Pickle protocol of the stored cells
PROTOCOL = 4

#: Globals that the pickles of literal values (protocol 4) may reference
LITERAL_ALLOWED_GLOBALS = frozenset({"builtins.complex"})

#: If True, every object of an object column is rebuilt with from_dict when it is stored (slower)
VERIFY_ALL_OBJECTS = False

_LITERAL_LEAVES = (int, float, str, bytes, bool, type(None), complex)
_LITERAL_CONTAINERS = (dict, list, tuple, set, frozenset)


class ColumnEncodingError(ValueError):
    """A cell value cannot be stored (or loaded) safely."""


class SafeUnpickler(pickle.Unpickler):
    """Unpickler that refuses to load any global that is not in its allow-list (a set of "module.qualname" strings)."""

    def __init__(self, file: IO[bytes], allowed_globals: Iterable[str] = ()) -> None:
        super().__init__(file)
        self.allowed_globals = frozenset(allowed_globals)

    def find_class(self, module: str, name: str) -> Any:
        if f"{module}.{name}" in self.allowed_globals:
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"global {module}.{name} is forbidden")


def safe_loads(data: bytes, allowed_globals: Iterable[str] = LITERAL_ALLOWED_GLOBALS) -> Any:
    """Like `pickle.loads`, but only the given globals ("module.qualname" strings) can be loaded."""
    return SafeUnpickler(io.BytesIO(data), allowed_globals=allowed_globals).load()


def special_kind(properties: ColumnProperties) -> str | None:
    """Return "ast" for columns with dict/iterable values, "object" for columns with an `object_class`,
    or None for the other columns."""
    if properties.has_ast_values:
        return "ast"
    if getattr(properties, "object_class", None) is not None:
        return "object"
    return None


def _is_null(value: object) -> bool:
    return value is None or value is pd.NA or (isinstance(value, float) and value != value)


def find_non_literal(value: object, path: str = "value") -> tuple[str, object] | None:
    """Return (path, offending value) of the first part of value that is not a plain literal, or None."""
    if isinstance(value, _LITERAL_LEAVES):
        return None
    if isinstance(value, dict):
        for key, item in value.items():
            found = find_non_literal(key, f"{path} key {key!r}") or find_non_literal(item, f"{path}[{key!r}]")
            if found:
                return found
        return None
    if isinstance(value, _LITERAL_CONTAINERS):
        for position, item in enumerate(value):
            found = find_non_literal(item, f"{path}[{position}]")
            if found:
                return found
        return None
    return path, value


def _error(column: str, properties: ColumnProperties, ex: Exception | str, value: object = None) -> ColumnEncodingError:
    offending = find_non_literal(value) if value is not None else None
    detail = f" Offending part: {offending[0]} = {offending[1]!r} (type {type(offending[1]).__name__})." \
        if offending else ""
    if offending and isinstance(offending[1], np.ndarray):
        detail += " numpy arrays are not stored: return array.tolist() instead."
    if special_kind(properties) == "object":
        cls = properties.object_class
        return ColumnEncodingError(
            f"Column {column!r} (object_class={cls.__name__}): cannot store the object safely ({ex}).{detail} "
            f"The dict form of the objects (the fields of a dataclass, or what to_dict returns) may only contain "
            f"dict, list, tuple, set, frozenset, str, bytes, int, float, bool, None and complex, nested.")
    return ColumnEncodingError(
        f"Column {column!r} holds a value that is not a plain Python literal (dict, list, tuple, set, str, bytes, "
        f"int, float, bool, None, complex), so it cannot be stored or loaded safely ({ex}).{detail}")


def object_to_dict(value: object, column: str, properties: ColumnProperties) -> dict:
    """Dict form of an object of an object column."""
    cls = properties.object_class
    if not isinstance(value, cls):
        raise _error(column, properties, f"the cell holds a {type(value).__name__}, not a {cls.__name__}")
    if dataclasses.is_dataclass(cls):
        # Shallow, on purpose: dataclasses.asdict deep-copies the values and is slow
        return {field.name: getattr(value, field.name) for field in dataclasses.fields(value)}
    return value.to_dict()


def dict_to_object(data: object, column: str, properties: ColumnProperties):
    """Rebuild an object of an object column from its dict form, with the declared class."""
    cls = properties.object_class
    if not isinstance(data, dict):
        raise _error(column, properties, f"expected a dict, found {type(data).__name__}")
    if dataclasses.is_dataclass(cls):
        return cls(**data)
    return cls.from_dict(data)


def _numpy_scalars_to_python(value):
    """Replace numpy scalars (e.g., the np.uint16 keys of enb.datasets.images.ImageDistributionTable's sample_distribution) by the
    equal Python scalars, inside dict, list, tuple, set and frozenset values. Anything else is returned as is."""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {_numpy_scalars_to_python(k): _numpy_scalars_to_python(v) for k, v in value.items()}
    if isinstance(value, tuple):  # also tuple subclasses (e.g., enb.tables.Sample) are stored as tuples
        return tuple(_numpy_scalars_to_python(v) for v in value)
    if isinstance(value, (list, set, frozenset)):
        return type(value)(_numpy_scalars_to_python(v) for v in value)
    return value


def encode_cell(value: object, column: str, properties: ColumnProperties) -> bytes:
    """Return the bytes stored for a (non-empty) cell value. Fail closed if the bytes could not be loaded back."""
    plain = object_to_dict(value, column, properties) if special_kind(properties) == "object" else value
    plain = _numpy_scalars_to_python(plain)
    try:
        data = pickle.dumps(plain, protocol=PROTOCOL)
        safe_loads(data)
    except Exception as ex:  # pylint: disable=broad-except
        raise _error(column, properties, ex, value=plain) from ex
    return data


def decode_cell(data: bytes, column: str, properties: ColumnProperties) -> Any:
    """Return the value stored in a (non-empty) cell, loaded with the restricted loader."""
    try:
        plain = safe_loads(data)
        if special_kind(properties) == "object":
            return dict_to_object(plain, column, properties)
        return plain
    except ColumnEncodingError:
        raise
    except Exception as ex:  # pylint: disable=broad-except
        raise _error(column, properties, ex) from ex


def encode_special_column(series: pd.Series, column: str, properties: ColumnProperties) -> pd.Series:
    """Series of values of a dict/list/object column -> Series of bytes (empty cells stay empty)."""
    result = series.map(lambda v: v if _is_null(v) else encode_cell(v, column, properties))
    if special_kind(properties) == "object":
        for value in series:
            if _is_null(value):
                continue
            plain = object_to_dict(value, column, properties)
            try:
                dict_to_object(plain, column, properties)
            except ColumnEncodingError:
                raise
            except Exception as ex:  # pylint: disable=broad-except
                raise _error(column, properties, f"from_dict(to_dict(obj)) failed: {ex!r}", value=plain) from ex
            if not VERIFY_ALL_OBJECTS:
                break
    return result


def decode_special_column(series: pd.Series, column: str, properties: ColumnProperties) -> pd.Series:
    """Series of bytes (as stored) -> Series of values (empty cells stay NaN)."""
    return series.map(lambda b: np.nan if _is_null(b) else decode_cell(b, column, properties))


# Text of the cells in CSV files

def stored_to_csv_text(series: pd.Series, column: str, properties: ColumnProperties) -> pd.Series:
    """Series of stored bytes -> Series of the text of the CSV file: the repr of the value (dict/list columns) or of
    the dict form of the objects (object columns)."""
    return series.map(lambda b: np.nan if _is_null(b) else repr(safe_loads(b)))


class _PlainScalars(ast.NodeTransformer):
    """Replace the repr of numpy scalars, as numpy>=2 writes them (np.uint16(2), np.float64(nan), np.True_),
    by the plain Python values. Nothing is evaluated: any other call is left for literal_eval to reject."""
    numbers = re.compile(r"(u?int(8|16|32|64)|float(16|32|64)|str_|bool_)\Z")

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        function = node.func
        if isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name) \
                and function.value.id == "np" and self.numbers.match(function.attr) \
                and len(node.args) == 1 and not node.keywords:
            return node.args[0]
        return node

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        if isinstance(node.value, ast.Name) and node.value.id == "np" and node.attr in ("True_", "False_"):
            return ast.copy_location(ast.Constant(node.attr == "True_"), node)
        return node

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if node.id in ("nan", "inf"):
            return ast.copy_location(ast.Constant(float(node.id)), node)
        return node


def _csv_literal(text: str) -> object:
    """ast.literal_eval, which also accepts the numpy scalars that previous enb versions wrote with numpy>=2."""
    try:
        return ast.literal_eval(text)
    except ValueError:
        if "np." not in text and "nan" not in text and "inf" not in text:
            raise
        return ast.literal_eval(_PlainScalars().visit(ast.parse(text, mode="eval")))


def csv_text_to_stored(series: pd.Series, column: str, properties: ColumnProperties,
                       stats: dict[str, int] | None = None) -> pd.Series:
    """Series of the text of the cells of a CSV file -> Series of the bytes to be stored (NaN for empty cells).

    :param stats: if not None, a dict where the number of cells ignored because they are in the legacy
      format of pickled objects (the repr of bytes) is added, indexed by column.
    """
    kind = special_kind(properties)

    def convert(text) -> bytes | float:
        if _is_null(text):
            return np.nan
        try:
            value = _csv_literal(text)
        except (ValueError, SyntaxError, MemoryError, RecursionError) as ex:
            raise _error(column, properties, f"the CSV cell {text[:80]!r} is not a Python literal ({ex})") from ex
        if kind == "object":
            if isinstance(value, bytes):
                # Old format (repr of a pickle): never unpickled, the cell is considered missing
                if stats is not None:
                    stats[column] = stats.get(column, 0) + 1
                return np.nan
            if not isinstance(value, dict):
                raise _error(column, properties, f"the CSV cell {text[:80]!r} is not the text of a dict")
            data = pickle.dumps(value, protocol=PROTOCOL)
            try:
                safe_loads(data)
            except Exception as ex:  # pylint: disable=broad-except
                raise _error(column, properties, ex, value=value) from ex
            return data
        return encode_cell(value, column, properties)

    return series.map(convert)


# Check of the cells of the columns that are not stored encoded

_NUMBER_KINDS = {"int", "float"}


def _cell_kind(python_type: type) -> str:
    """Name of the kind of cell of the values of a python type: bool, int, float, str, bytes, ndarray or the type name."""
    if issubclass(python_type, (bool, np.bool_)):
        return "bool"
    if issubclass(python_type, (int, np.integer)):
        return "int"
    if issubclass(python_type, (float, np.floating)):
        return "float"
    if issubclass(python_type, str):
        return "str"
    if issubclass(python_type, bytes):
        return "bytes"
    if issubclass(python_type, np.ndarray):
        return "ndarray"
    return python_type.__name__


def check_plain_column(series: pd.Series, table: str, column: str) -> None:
    """Fail with a ColumnEncodingError naming the table, the column and the types, if the cells of a column that is
    not stored encoded are numpy arrays, or have different types (int and float together are fine) so that
    they would not be the same after being stored and loaded."""
    if series.dtype != object:
        return
    kinds = {_cell_kind(t) for t in set(map(type, series[series.notna()]))}
    if "ndarray" in kinds:
        raise ColumnEncodingError(
            f"Table {table}, column {column!r}: the column function returned a numpy array, which cannot be stored "
            f"in a column of numbers or text. Return a scalar, or a list (tolist()) and declare the column with "
            f"enb.tables.ColumnProperties({column!r}, has_iterable_values=True).")
    if len(kinds) > 1 and kinds != _NUMBER_KINDS:
        raise ColumnEncodingError(
            f"Table {table}, column {column!r}: the column function returned values of different types "
            f"({', '.join(sorted(kinds))}), which would change type after being stored. All the rows of a column "
            f"must return the same type (int and float together are fine): convert the values to one type.")
