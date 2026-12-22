#!/usr/bin/env python3
"""Parquet-based persistence store of :class:`enb.tables.Table` instances.

The persistence of a table is a folder that contains immutable *block files* (Apache Parquet, zstd) and a small
*manifest* (`_manifest.json`) that lists the live block files. Rows are stored in the order in which they were added,
in blocks of at most `block_rows` rows (2**15 by default) and of about `MAX_BLOCK_BYTES` bytes, so that files stay
small enough to be synced by e.g. Dropbox. Neighbouring blocks that are small enough to be one are joined.

Principles:

- Block files are never modified in place. A block that changes (most often the last one, when rows are appended)
  is written under a new unique file name, and then the manifest is replaced atomically (`os.replace`). Only after that
  the superseded files are deleted. A process that is killed at any point leaves either the old or the new state
  visible, never a mixture, and the unreferenced files it may leave behind are removed by the next writer.
- The schema (column order and the *kind* of each column) is stored in the manifest. A change of schema (a column
  is added or removed, or a column needs a wider kind, e.g., an integer column that gains empty cells or floats)
  rewrites all the blocks once, under the new schema, with the same atomic manifest swap.
- Keys (the values of the key column, unique strings) are unique by construction. Reads first look up the keys of
  the requested rows (the key column of all blocks is read once and kept in memory while the manifest does not change)
  and then read only the blocks that contain those rows.
- Only one process may write to a store at a time (the main enb process). It holds a lock file with its pid and
  hostname. A second *live* writer on the same host gets a :class:`StoreLockedError`; locks of dead processes are ignored.
  Readers do not need the lock.

Column kinds, and the pandas dtype of the columns read from the store (the same ones that `pandas.read_csv` infers
when reading the whole table of a CSV file):

=========  ================  =========================================================
kind       Arrow type        pandas dtype
=========  ================  =========================================================
int64      int64             int64 (float64 if some cell is empty)
float64    float64           float64
null       float64           float64 (all cells empty)
bool       bool              bool (object, with NaN for the empty cells, if any)
string     string            object (NaN for the empty cells)
binary     binary            object (NaN for the empty cells)
=========  ================  =========================================================

Columns declared with `nan_is_valid` (see :class:`enb.tables.ColumnProperties`) keep a NaN float as a stored value
(an Arrow NaN), different from an empty cell (an Arrow null, i.e., a value that is still to be computed). When such
a column is read, it is returned with object dtype: None for the empty cells and NaN for the stored NaN values.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

from typing import TYPE_CHECKING
import atexit
import bisect
import collections
# pyarrow imports this when it first converts from pandas. In Python 3.10 it cannot be imported once the script has ended,
# which is when the tables of a script without get_df() are computed and stored
import concurrent.futures.thread  # noqa: F401  # pylint: disable=unused-import
import json
import os
import shutil
import signal
import socket
import sys
import time
import uuid
from enb import _platform

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
    from types import FrameType
    from typing import Any, NoReturn

FORMAT_VERSION = 1
MANIFEST_NAME = "_manifest.json"
LOCK_NAME = "_writer.lock"
#: Default maximum number of rows of a block
DEFAULT_BLOCK_ROWS = 2 ** 15
#: A written block larger than this is split (unless it holds one row), and neighbouring smaller ones are joined
MAX_BLOCK_BYTES = 4 * 1024 ** 2
#: Decoded blocks kept in memory (the most recently used ones), so that consecutive chunks that read the same stored block
#: do not decode it again
BLOCK_CACHE_BYTES = 192 * 1024 ** 2
#: A file that the manifest does not list is deleted only after being this long in the folder: in a synced folder it can
#: be a block that another computer wrote and whose manifest has not arrived yet.
LEFTOVER_AGE_SECONDS = 7 * 24 * 3600
#: Compression of the block files
COMPRESSION = "zstd"
COMPRESSION_LEVEL = 3
#: If True, every block file and manifest is fsynced before it is made visible: durable also against power loss
#: after each checkpoint, but each fsync costs ~20 ms (3 per checkpoint). If False (default), checkpoints are
#: atomic and safe against a killed process (the data are in the OS cache before the manifest is replaced), and
#: durability against power loss is forced by `ParquetStore.sync()` (called when a `get_df` call ends).
FSYNC = False

KIND_NULL = "null"
KIND_INT = "int64"
KIND_FLOAT = "float64"
KIND_BOOL = "bool"
KIND_STRING = "string"
KIND_BINARY = "binary"

_ARROW_TYPES = {KIND_NULL: pa.float64(), KIND_INT: pa.int64(), KIND_FLOAT: pa.float64(), KIND_BOOL: pa.bool_(),
                KIND_STRING: pa.string(), KIND_BINARY: pa.binary()}


class StoreLockedError(RuntimeError):
    """Another live process is writing to the same store."""


class StoreCorruptedError(RuntimeError):
    """The store cannot be read (e.g., a block listed in the manifest is missing)."""


def _log_warning(msg: str) -> None:
    try:
        import enb  # pylint: disable=import-outside-toplevel
        enb.logger.warn(msg)
    except Exception:  # pylint: disable=broad-except
        print(msg)


# ---------------------------------------------------------------------------------------------------------------------
# Kinds and conversions
# ---------------------------------------------------------------------------------------------------------------------

def join_kinds(kind_a: str, kind_b: str) -> str:
    """Return the kind that can hold the values of both kinds."""
    if kind_a == kind_b:
        return kind_a
    if kind_a == KIND_NULL:
        return kind_b
    if kind_b == KIND_NULL:
        return kind_a
    if {kind_a, kind_b} == {KIND_INT, KIND_FLOAT}:
        return KIND_FLOAT
    return KIND_STRING


def pandas_dtype_name(kind: str, null_count: int) -> str:
    """Name of the pandas dtype of a column of the given kind that has null_count empty cells."""
    if kind == KIND_INT:
        return "int64" if null_count == 0 else "float64"
    if kind in (KIND_FLOAT, KIND_NULL):
        return "float64"
    if kind == KIND_BOOL:
        return "bool" if null_count == 0 else "object"
    return "object"


def _is_null_value(value: object) -> bool:
    return value is None or value is pd.NA or (isinstance(value, float) and value != value)


def _stringify(series: pd.Series) -> pa.Array:
    return pa.array([None if _is_null_value(v) else (v if isinstance(v, str) else str(v)) for v in series.tolist()],
                    type=pa.string())


def _nan_valid_float_array(series: pd.Series) -> pa.Array | None:
    """For a column whose NaN values are valid: return the Arrow float64 array of the series (None -> null,
    NaN -> NaN), or None if the values are not all None or real numbers (then the regular conversion applies)."""
    values = series.tolist()
    result = []
    has_nan = False
    for value in values:
        if value is None or value is pd.NA or value is pd.NaT:
            result.append(None)
        elif isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)):
            return None
        else:
            value = float(value)
            has_nan = has_nan or value != value
            result.append(value)
    if not has_nan:
        return None
    return pa.array(result, type=pa.float64(), from_pandas=False)


def _nan_valid_csv_text(series: pd.Series) -> pd.Series:
    """Text of the cells of a column whose NaN values are valid: empty for None, `nan` for NaN."""
    return series.map(lambda v: np.nan if v is None or v is pd.NA else repr(float(v)))


def _identity(value):
    return value


def _nan_valid_text_to_arrow(series: pd.Series, column: str) -> pa.Array:
    """Float64 array from the text of the cells of a column whose NaN values are valid
    (empty text: empty cell, `nan`: NaN)."""
    values = []
    for text in series.tolist():
        if text is None or text.strip() == "":
            values.append(None)
        else:
            try:
                values.append(float(text))
            except ValueError as ex:
                raise ValueError(f"Column {column!r} is declared with nan_is_valid, but its CSV cell {text[:80]!r} "
                                 f"is not a number") from ex
    return pa.array(values, type=pa.float64(), from_pandas=False)


def series_to_arrow(series: pd.Series, forced_kind: str | None = None, nan_valid: bool = False) -> tuple[str, pa.Array]:
    """Convert a pandas Series into an Arrow array.

    :param forced_kind: if not None, the kind of the column (only KIND_BINARY is meaningful: the
      values are bytes or empty cells).
    :param nan_valid: if True, the NaN values of a numeric column are stored as NaN (a valid value), while
      None (or pandas NA) are the empty cells. Otherwise, NaN is an empty cell.
    :return: (kind, arrow_array). The null count of the array is the number of empty cells.
    """
    # pylint: disable=too-many-return-statements,too-many-branches
    length = len(series)
    if forced_kind == KIND_BINARY:
        return KIND_BINARY, pa.array([None if _is_null_value(v) else v for v in series.tolist()], type=pa.binary())
    dtype = series.dtype
    if nan_valid and (dtype == object or (isinstance(dtype, np.dtype) and dtype.kind == "f")):
        array = _nan_valid_float_array(series)
        if array is not None:
            return KIND_FLOAT, array
    if dtype == np.bool_:
        return KIND_BOOL, pa.array(series.to_numpy(), type=pa.bool_())
    if isinstance(dtype, np.dtype) and dtype.kind in "iu":
        try:
            return KIND_INT, pa.array(series.to_numpy().astype(np.int64, casting="same_kind"), type=pa.int64())
        except (TypeError, OverflowError):
            return KIND_FLOAT, pa.array(series.to_numpy().astype(np.float64), type=pa.float64())
    if isinstance(dtype, np.dtype) and dtype.kind == "f":
        values = series.to_numpy()
        if dtype.itemsize != 8:
            # As the text of the number would be written, so that 0.1f is the float64 0.1, not 0.10000000149
            values = series.astype(str).astype(np.float64).to_numpy()
        array = pa.array(values, type=pa.float64(), from_pandas=True)
        return (KIND_NULL if array.null_count == length else KIND_FLOAT), array
    if not (isinstance(dtype, np.dtype) and dtype.kind == "O"):
        series = series.astype(object)
        series = series.where(series.notna(), None)
    # Empty strings are empty cells, as in a CSV file (and they are computed again when needed)
    empty = series == ""
    if empty.any():
        series = series.mask(empty, None)
    inferred = pd.api.types.infer_dtype(series, skipna=True)
    values = series.to_numpy()
    try:
        if inferred == "empty":
            return KIND_NULL, pa.nulls(length, pa.float64())
        if inferred == "integer":
            return KIND_INT, pa.array(values, type=pa.int64(), from_pandas=True)
        if inferred in ("floating", "mixed-integer-float"):
            return KIND_FLOAT, pa.array(values, type=pa.float64(), from_pandas=True)
        if inferred == "boolean":
            return KIND_BOOL, pa.array(values, type=pa.bool_(), from_pandas=True)
        if inferred == "string":
            return KIND_STRING, pa.array(values, type=pa.string(), from_pandas=True)
        if inferred == "bytes":
            return KIND_BINARY, pa.array([None if _is_null_value(v) else v for v in values.tolist()],
                                         type=pa.binary())
    except (pa.ArrowInvalid, pa.ArrowTypeError, OverflowError):
        pass
    # Anything else is stored as the text of its values, as a CSV file would hold it
    return KIND_STRING, _stringify(series)


def cast_array(array: pa.Array | pa.ChunkedArray, from_kind: str, to_kind: str) -> pa.Array:
    """Cast a (chunked) Arrow array of the given stored kind to another kind, as needed by a schema change.
    Values that cannot be converted become empty."""
    if isinstance(array, pa.ChunkedArray):
        array = array.combine_chunks() if array.num_chunks != 1 else array.chunk(0)
    target_type = _ARROW_TYPES[to_kind]
    if from_kind == to_kind:
        return array
    if from_kind == KIND_NULL or to_kind == KIND_BINARY or from_kind == KIND_BINARY:
        return pa.nulls(len(array), target_type)
    if to_kind == KIND_STRING:
        if from_kind == KIND_BOOL:
            return pc.if_else(array, pa.scalar("True"), pa.scalar("False"))
        if from_kind == KIND_FLOAT:
            return pa.array([None if v is None else repr(v) for v in array.to_pylist()], type=pa.string())
        return pc.cast(array, pa.string())
    return pc.cast(array, target_type)


def with_large_types(table: pa.Table) -> pa.Table:
    """Return the table with its string and binary columns as large_string and large_binary (64-bit offsets).
    Taking rows from a table with several chunks joins the chunks, and with the 32-bit offsets of string and binary
    that fails ("offset overflow while concatenating arrays") as soon as a column holds more than 2 GiB of data."""
    large = {pa.string(): pa.large_string(), pa.binary(): pa.large_binary()}
    schema = pa.schema([field.with_type(large.get(field.type, field.type)) for field in table.schema])
    return table if schema.equals(table.schema) else table.cast(schema)


def arrow_to_frame(table: pa.Table, key_column: str, kinds: Mapping[str, str], nulls: Mapping[str, int],
                   nan_columns: Collection[str] | None = None) -> pd.DataFrame:
    """Convert an Arrow table of stored blocks into a DataFrame indexed by the key column, with the
    pandas dtypes that the CSV-based persistence produced (see the module documentation).

    :param kinds: dict column -> stored kind of the whole store.
    :param nulls: dict column -> number of empty cells in the whole store.
    :param nan_columns: columns whose NaN values are valid: they are returned with object dtype, with None for
      the empty cells and NaN for the stored NaN values.
    """
    frame = table.to_pandas()
    for column in table.column_names:
        if column == key_column:
            continue
        kind = kinds[column]
        series = frame[column]
        if kind == KIND_INT:
            if nulls.get(column, 0) > 0 and series.dtype != np.float64:
                frame[column] = series.astype(np.float64)
        elif kind == KIND_BOOL:
            if nulls.get(column, 0) > 0:
                if series.dtype != object:
                    series = series.astype(object)
                frame[column] = series.where(series.notna(), np.nan)
        elif kind == KIND_NULL:
            if series.dtype != np.float64:
                frame[column] = series.astype(np.float64)
        elif kind in (KIND_STRING, KIND_BINARY):
            if series.isna().any():
                frame[column] = series.where(series.notna(), np.nan)
    for column in (nan_columns or ()):
        if column in table.column_names and kinds.get(column) in (KIND_INT, KIND_FLOAT, KIND_NULL):
            empty = pc.is_null(table[column]).to_numpy(zero_copy_only=False)
            values = frame[column].astype(np.float64).astype(object)
            values[empty] = None
            frame[column] = values
    frame.set_index(key_column, drop=True, inplace=True)
    return frame


# ---------------------------------------------------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------------------------------------------------


_open_stores = {}


def get_store(folder: str, key_column: str, block_rows: int | None = None) -> ParquetStore:
    """Return the (per process) ParquetStore instance of a folder."""
    real_path = os.path.realpath(os.path.abspath(folder))
    store = _open_stores.get(real_path)
    if store is None or store.key_column != key_column:
        store = ParquetStore(folder=real_path, key_column=key_column, block_rows=block_rows)
        _open_stores[real_path] = store
    if block_rows is not None:
        store.block_rows = int(block_rows)
    return store


def _binary_to_csv_text(series: pd.Series) -> pd.Series:
    """Text of the cells of a binary (dict/list/object) column in a CSV file: the repr of the stored value."""
    from enb.tables import _encoding  # pylint: disable=import-outside-toplevel
    return series.map(lambda b: np.nan if _is_null_value(b) else repr(_encoding.safe_loads(b)))


def bytes_to_csv_text(series: pd.Series) -> pd.Series:
    """Text of the cells of a column of plain bytes in a CSV file: the Python literal of the bytes, e.g. b'\\x01\\x01'."""
    return series.map(lambda b: np.nan if _is_null_value(b) else repr(bytes(b)))


def get_open_store(folder: str) -> ParquetStore | None:
    """Return the (per process) ParquetStore instance of a folder if it was opened, or None."""
    return _open_stores.get(os.path.realpath(os.path.abspath(folder)))


def forget_store(folder: str) -> None:
    """Drop the cached store instance of a folder (e.g., after deleting it)."""
    _open_stores.pop(os.path.realpath(os.path.abspath(folder)), None)


#: The stores that hold their writer lock. One exit hook (registered here, i.e., before the hooks of the rest of enb and
#: of the script, so that it runs after them) releases the locks of all of them: a store that takes its lock while
#: the process ends, e.g. when enb.Analysis computes its table at exit, would otherwise leave the lock file behind.
_stores_holding_lock = set()


def _release_all_writers() -> None:
    for store in list(_stores_holding_lock):
        store.release_writer()


atexit.register(_release_all_writers)


class ParquetStore:
    """A folder with Parquet block files and a manifest. See the module documentation."""

    def __init__(self, folder: str, key_column: str, block_rows: int | None = None) -> None:
        self.folder = os.path.abspath(folder)
        self.key_column = key_column
        #: Maximum rows of new blocks (the manifest may lower it for wide rows)
        self.block_rows = int(block_rows) if block_rows is not None else DEFAULT_BLOCK_ROWS
        self._manifest = None
        self._manifest_sig = None
        self._pos = None
        self._starts = None
        self._block_cache = collections.OrderedDict()   # file name -> Arrow table with all the columns
        self._lock_held = False
        #: files written (block files, the manifest) that were not fsynced yet
        self._unsynced = set()
        #: Test hook: a callable invoked with the name of the commit stage ("blocks_written", "manifest_swapped")
        self.fault_hook = None

    def __reduce__(self) -> tuple[type[ParquetStore], tuple[str, str, int]]:
        # Never carry (potentially huge) in-memory state to other processes
        return ParquetStore, (self.folder, self.key_column, self.block_rows)

    # -- manifest -------------------------------------------------------------------------------------------------

    @property
    def manifest_path(self) -> str:
        return os.path.join(self.folder, MANIFEST_NAME)

    def _refresh(self) -> dict[str, Any] | None:
        """Load the manifest if it changed on disk. Return it, or None if the store does not exist."""
        try:
            stat = os.stat(self.manifest_path)
        except OSError:
            self._manifest = self._manifest_sig = self._pos = self._starts = None
            self._block_cache.clear()
            return None
        sig = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        if sig != self._manifest_sig or self._manifest is None:
            for attempt in range(5):
                try:
                    with open(self.manifest_path, "r", encoding="utf-8") as manifest_file:
                        manifest = json.load(manifest_file)
                    break
                except (OSError, ValueError):
                    if attempt == 4:
                        raise
                    time.sleep(0.05)
            self._manifest, self._manifest_sig = manifest, sig
            self._pos = self._starts = None
            self._block_cache.clear()
        return self._manifest

    def exists(self) -> bool:
        """True if the store has been created (it may hold no rows)."""
        return self._refresh() is not None

    @property
    def version(self) -> int | None:
        manifest = self._refresh()
        return manifest["version"] if manifest else None

    @property
    def columns(self) -> list[str]:
        """Stored columns, without the key column, in table order."""
        manifest = self._refresh()
        return list(manifest["columns"]) if manifest else []

    @property
    def kinds(self) -> dict[str, str]:
        manifest = self._refresh()
        return dict(manifest["kinds"]) if manifest else {}

    @property
    def fingerprints(self) -> dict[str, str]:
        """Dict column -> fingerprint of the code that computed it (see :mod:`enb.tables._fingerprints`): only the
        columns computed by a version of enb that records them (stores of earlier versions have none)."""
        manifest = self._refresh()
        return dict(manifest.get("fingerprints") or {}) if manifest else {}

    @property
    def value_types(self) -> dict[str, str]:
        """Dict column -> name of the type of its values (see :mod:`enb.tables._column_types`): what a column stored as
        text holds. Stores of earlier versions have none."""
        manifest = self._refresh()
        return dict(manifest.get("value_types") or {}) if manifest else {}

    @property
    def nulls(self) -> dict[str, int]:
        manifest = self._refresh()
        return dict(manifest["nulls"]) if manifest else {}

    @property
    def row_count(self) -> int:
        manifest = self._refresh()
        return sum(b["rows"] for b in manifest["blocks"]) if manifest else 0

    @property
    def blocks(self) -> list[dict[str, Any]]:
        manifest = self._refresh()
        return [dict(b) for b in manifest["blocks"]] if manifest else []

    @property
    def csv_export_version(self) -> int | None:
        manifest = self._refresh()
        return manifest.get("csv_export_version") if manifest else None

    def block_path(self, entry: Mapping[str, Any]) -> str:
        return os.path.join(self.folder, entry["file"])

    # -- lock -------------------------------------------------------------------------------------------------------

    @property
    def lock_path(self) -> str:
        return os.path.join(self.folder, LOCK_NAME)

    def acquire_writer(self) -> None:
        """Become the (only) writer of the store: create the lock file and remove the leftovers of crashed
        writers. Raise StoreLockedError if another live process holds the lock."""
        if self._lock_held and self._lock_is_mine():
            return
        os.makedirs(self.folder, exist_ok=True)
        info = json.dumps(dict(pid=os.getpid(), hostname=socket.gethostname(), time=time.time()))
        for _ in range(5):
            try:
                file_descriptor = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                holder = self._read_lock()
                if holder is not None and holder.get("hostname") == socket.gethostname():
                    pid = holder.get("pid")
                    if pid != os.getpid() and isinstance(pid, int) and _platform.pid_alive(pid):
                        raise StoreLockedError(
                            f"Another process (pid {pid} on {holder.get('hostname')}) is writing to "
                            f"the persistence {self.folder!r}. Only one writer process per table is supported. "
                            f"If that process is not running, delete {self.lock_path!r}.")
                elif holder is not None:
                    _log_warning(f"The lock file {self.lock_path!r} was written on another host "
                                 f"({holder.get('hostname')!r}): ignoring it.")
                try:
                    os.remove(self.lock_path)
                except OSError:
                    pass
                continue
            with os.fdopen(file_descriptor, "w", encoding="utf-8") as lock_file:
                lock_file.write(info)
            self._lock_held = True
            _stores_holding_lock.add(self)
            self._remove_leftovers()
            return
        raise StoreLockedError(f"Could not take the lock {self.lock_path!r}")

    def _read_lock(self) -> dict[str, Any] | None:
        try:
            with open(self.lock_path, "r", encoding="utf-8") as lock_file:
                return json.load(lock_file)
        except (OSError, ValueError):
            return None

    def _lock_is_mine(self) -> bool:
        holder = self._read_lock()
        return holder is not None and holder.get("pid") == os.getpid() \
            and holder.get("hostname") == socket.gethostname()

    def release_writer(self) -> None:
        """Remove the lock file if this process holds it."""
        _stores_holding_lock.discard(self)
        if self._lock_held:
            self._lock_held = False
            if self._lock_is_mine():
                try:
                    os.remove(self.lock_path)
                except OSError:
                    pass

    def _remove_leftovers(self) -> None:
        """Delete old temporary and unreferenced files (only the writer, i.e., when nothing else writes here).
        Recent ones are kept (LEFTOVER_AGE_SECONDS); they are never read."""
        manifest = self._refresh()
        live = {b["file"] for b in manifest["blocks"]} if manifest else set()
        try:
            names = os.listdir(self.folder)
        except OSError:
            return
        for name in names:
            if name in live or name in (MANIFEST_NAME, LOCK_NAME):
                continue
            if name.startswith("block_") or name.endswith(".tmp"):
                path = os.path.join(self.folder, name)
                try:
                    status = os.stat(path)
                    # ctime tells when the file appeared here, also if a sync tool kept an older mtime
                    if time.time() - max(status.st_mtime, status.st_ctime) >= LEFTOVER_AGE_SECONDS:
                        os.remove(path)
                except OSError:
                    pass

    # -- reading ----------------------------------------------------------------------------------------------------

    def _fault(self, stage: str) -> None:
        if self.fault_hook is not None:
            self.fault_hook(stage)

    def _cache_block(self, name: str, table: pa.Table) -> None:
        """Keep a decoded block (with all the columns) in the LRU cache."""
        self._block_cache[name] = table
        self._block_cache.move_to_end(name)
        total = sum(t.nbytes for t in self._block_cache.values())
        while len(self._block_cache) > 1 and total > BLOCK_CACHE_BYTES:
            _, evicted = self._block_cache.popitem(last=False)
            total -= evicted.nbytes

    def _read_block_table(self, entry: Mapping[str, Any], columns: Iterable[str] | None = None,
                          only_columns: bool = False) -> pa.Table:
        """Arrow table of a block (with the key column) with the requested columns. The whole block is read and cached,
        unless `only_columns` is True: then only the requested columns are read from disk, and nothing is cached."""
        table = self._block_cache.get(entry["file"])
        if table is None:
            only_columns = only_columns and columns is not None
            try:
                table = pq.read_table(self.block_path(entry),
                                      columns=[self.key_column] + list(columns) if only_columns else None)
            except FileNotFoundError as ex:
                # The writer may have replaced the manifest after we read it
                self._manifest_sig = None
                manifest = self._refresh()
                if manifest is not None and any(b["file"] == entry["file"] for b in manifest["blocks"]):
                    raise StoreCorruptedError(f"Missing block {self.block_path(entry)!r}") from ex
                raise
            if not only_columns:
                self._cache_block(entry["file"], table)
        else:
            self._block_cache.move_to_end(entry["file"])
        return table if columns is None else table.select([self.key_column] + list(columns))

    def _ensure_index(self) -> None:
        """Build the key -> row position map and the block start positions."""
        manifest = self._refresh()
        if manifest is None:
            return
        if self._pos is not None:
            return
        pos = {}
        starts = []
        total = 0
        for entry in manifest["blocks"]:
            starts.append(total)
            keys = pq.read_table(self.block_path(entry), columns=[self.key_column])[self.key_column].to_pylist()
            pos.update(zip(keys, range(total, total + len(keys))))
            total += len(keys)
        if len(pos) != total:
            # Duplicated keys (not produced by this module): the last row of each key wins
            _log_warning(f"Duplicated keys found in {self.folder!r}: the last rows are used")
        self._pos, self._starts = pos, starts

    def key_positions(self) -> Mapping[str, int]:
        """The stored keys, as a mapping from key to row position (to look up many keys at once). Do not modify it."""
        self._ensure_index()
        return self._pos or {}

    def keys(self) -> list[str]:
        """All the keys, in table order."""
        self._ensure_index()
        return list(self._pos) if self._pos else []

    def contains_all(self, keys: Collection[str]) -> bool:
        """True if every key is stored."""
        self._ensure_index()
        if self._pos is None:
            return not keys
        pos = self._pos
        return all(key in pos for key in keys)

    def contains(self, key: str) -> bool:
        self._ensure_index()
        return self._pos is not None and key in self._pos

    def read_rows(self, keys: Collection[str], columns: Iterable[str] | None = None,
                  nan_columns: Collection[str] | None = None, as_python: bool = False,
                  only_columns: bool = False) -> pd.DataFrame | None:
        """Return a DataFrame with the stored rows whose key is in `keys`, in the order of `keys`
        (keys that are not stored are skipped), indexed by key. Only the blocks that contain
        those rows are read.

        :param columns: stored columns to return (the ones that are not stored are skipped), or None for all.
        :param nan_columns: see :func:`arrow_to_frame`.
        :param as_python: if True, the values are returned exactly as stored (Python objects, None for the empty
          cells) in columns of object dtype, instead of with the dtypes of the CSV-based persistence (where, e.g.,
          integers with empty cells are floats).
        :param only_columns: if True, only the requested columns are read from disk (and the blocks are not cached).
        """
        manifest = self._refresh()
        if manifest is None:
            return None
        columns = self._select_columns(columns)
        self._ensure_index()
        pos = self._pos
        positions = np.fromiter((pos.get(k, -1) for k in keys), dtype=np.int64, count=len(keys))
        order = np.nonzero(positions >= 0)[0]
        positions = positions[order]
        if len(order) == 0:
            return self._empty_frame(columns).astype(object) if as_python else self._empty_frame(columns)
        block_ids = np.searchsorted(np.asarray(self._starts), positions, side="right") - 1
        pieces = []
        piece_order = []
        for block_id in np.unique(block_ids):
            selected = np.nonzero(block_ids == block_id)[0]
            entry = manifest["blocks"][block_id]
            table = self._read_block_table(entry, columns, only_columns=only_columns)
            local = positions[selected] - self._starts[block_id]
            pieces.append(with_large_types(table).take(pa.array(local)))
            piece_order.append(selected)
        table = pa.concat_tables(pieces) if len(pieces) > 1 else pieces[0]
        # Restore the order of the requested keys
        inverse = np.argsort(np.concatenate(piece_order), kind="stable")
        table = table.take(pa.array(inverse))
        if as_python:
            index = pd.Index(table[self.key_column].to_pylist(), dtype=object, name=self.key_column)
            return pd.DataFrame({c: pd.Series(table[c].to_pylist(), index=index, dtype=object)
                                 for c in table.column_names if c != self.key_column}, index=index)
        return arrow_to_frame(table, self.key_column, manifest["kinds"], manifest["nulls"], nan_columns)

    def read_all(self, columns: Iterable[str] | None = None, nan_columns: Collection[str] | None = None,
                 only_columns: bool = False) -> pd.DataFrame | None:
        """Return a DataFrame with all the stored rows, in table order, or None if the store does not exist."""
        manifest = self._refresh()
        if manifest is None:
            return None
        columns = self._select_columns(columns)
        if not manifest["blocks"]:
            return self._empty_frame(columns)
        tables = [self._read_block_table(entry, columns, only_columns=only_columns) for entry in manifest["blocks"]]
        table = pa.concat_tables(tables) if len(tables) > 1 else tables[0]
        return arrow_to_frame(table, self.key_column, manifest["kinds"], manifest["nulls"], nan_columns)

    def iter_frames(self, columns: Iterable[str] | None = None,
                    nan_columns: Collection[str] | None = None) -> Iterator[pd.DataFrame]:
        """Yield one DataFrame per block (see read_all)."""
        manifest = self._refresh()
        if manifest is None:
            return
        columns = self._select_columns(columns)
        for entry in list(manifest["blocks"]):
            yield arrow_to_frame(self._read_block_table(entry, columns), self.key_column,
                                 manifest["kinds"], manifest["nulls"], nan_columns)

    def _select_columns(self, columns: Iterable[str] | None) -> list[str]:
        stored = self._manifest["columns"]
        if columns is None:
            return list(stored)
        stored_set = set(stored)
        return [c for c in columns if c in stored_set]

    def _empty_frame(self, columns: list[str]) -> pd.DataFrame:
        frame = pd.DataFrame({c: pd.Series([], dtype=pandas_dtype_name(
            self._manifest["kinds"][c], self._manifest["nulls"].get(c, 0))) for c in columns})
        frame.index = pd.Index([], name=self.key_column, dtype=object)
        return frame

    # -- writing ----------------------------------------------------------------------------------------------------

    def _write_file(self, table: pa.Table) -> dict[str, Any]:
        """Write a Parquet file with a new unique name. Return its manifest entry."""
        name = f"block_{uuid.uuid4().hex}.parquet"
        path = os.path.join(self.folder, name)
        pq.write_table(table, path, compression=COMPRESSION, compression_level=COMPRESSION_LEVEL,
                       write_statistics=False, use_dictionary=False)
        if FSYNC:
            self._fsync_path(path)
        else:
            self._unsynced.add(name)
        return dict(file=name, rows=table.num_rows, bytes=os.path.getsize(path))

    @staticmethod
    def _fsync_path(path: str) -> None:
        try:
            file_descriptor = os.open(path, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(file_descriptor)
        except OSError:
            pass
        finally:
            os.close(file_descriptor)

    def _write_blocks(self, table: pa.Table, new_files: list[str]) -> list[tuple[dict[str, Any], pa.Table]]:
        """Write the rows of table as blocks of at most `block_rows` rows and MAX_BLOCK_BYTES bytes (a row that is larger
        on its own makes a block). The number of rows per block follows the size of the rows, up and down: a large row
        does not make the blocks that come after it smaller. Return the pairs (new entry, table)."""
        entries = []   # (entry, table)
        cap = self.block_rows
        start = 0
        while start < table.num_rows:
            piece = table.slice(start, cap)
            while True:
                entry = self._write_file(piece)
                new_files.append(entry["file"])
                fitting_rows = max(1, int(piece.num_rows * MAX_BLOCK_BYTES / entry["bytes"] * 0.9))
                if entry["bytes"] <= MAX_BLOCK_BYTES or piece.num_rows <= 1:
                    break
                os.remove(os.path.join(self.folder, entry["file"]))
                new_files.remove(entry["file"])
                piece = table.slice(start, min(fitting_rows, piece.num_rows - 1))
            entries.append((entry, piece))
            start += piece.num_rows
            cap = min(self.block_rows, fitting_rows)
        return entries

    def _join_small_blocks(self, entries: list[dict[str, Any]], new_files: list[str],
                           obsolete: list[str]) -> tuple[list[dict[str, Any]], list[tuple[dict[str, Any], pa.Table]]]:
        """Rewrite each run of neighbouring blocks that fit in one as one block (the order of the rows does not change).

        Return the entries of the table and the pairs (new entry, table) that were written; the files that are not used
        any more are added to `obsolete`.
        """
        target = 0.9 * MAX_BLOCK_BYTES
        # The size of a very small file is mostly its own description: what such files take once joined is measured
        # on the ones already joined
        small, ratio = MAX_BLOCK_BYTES // 8, 1.0
        joined, written = [], []
        start = 0
        while start < len(entries):
            end, rows, size = start, 0, 0.0
            while end < len(entries):
                entry = entries[end]
                estimate = entry["bytes"] * (ratio if entry["bytes"] < small else 1.0)
                if end > start and (size + estimate > target or rows + entry["rows"] > self.block_rows):
                    break
                end, rows, size = end + 1, rows + entry["rows"], size + estimate
            group = entries[start:end]
            start = end
            if len(group) == 1:
                joined.extend(group)
                continue
            # Read without filling the cache: there can be very many of them
            tables = [self._block_cache[entry["file"]] if entry["file"] in self._block_cache
                      else pq.read_table(self.block_path(entry)) for entry in group]
            table = pa.concat_tables(tables).combine_chunks()
            pieces = self._write_blocks(table, new_files)
            joined.extend(entry for entry, _ in pieces)
            written.extend(pieces)
            obsolete.extend(entry["file"] for entry in group)
            if all(entry["bytes"] < small for entry in group):
                ratio = min(1.0, sum(entry["bytes"] for entry, _ in pieces) / sum(entry["bytes"] for entry in group))
        return joined, written

    def compact(self) -> None:
        """Join the neighbouring small block files of the table. Every :meth:`commit` does it too."""
        if self.exists():
            self.commit(self.columns)

    def _publish(self, manifest: dict[str, Any]) -> None:
        """Atomically make `manifest` the live manifest."""
        manifest["format"] = FORMAT_VERSION
        tmp_path = os.path.join(self.folder, f"{MANIFEST_NAME}.{uuid.uuid4().hex}.tmp")
        with open(tmp_path, "w", encoding="utf-8") as tmp_file:
            json.dump(manifest, tmp_file)
            tmp_file.flush()
            if FSYNC:
                os.fsync(tmp_file.fileno())
        os.replace(tmp_path, self.manifest_path)
        if FSYNC:
            self._fsync_path(self.folder)
        else:
            self._unsynced.add(MANIFEST_NAME)
        stat = os.stat(self.manifest_path)
        self._manifest = manifest
        self._manifest_sig = (stat.st_ino, stat.st_mtime_ns, stat.st_size)

    def sync(self) -> None:
        """Make everything written so far durable (fsync of the files written since the last call, the manifest
        and the folder). It is cheap when nothing was written."""
        pending, self._unsynced = self._unsynced, set()
        if not pending:
            return
        for name in pending:
            self._fsync_path(os.path.join(self.folder, name))
        self._fsync_path(self.folder)

    def _delete_files(self, names: Iterable[str]) -> None:
        for name in names:
            self._unsynced.discard(name)
            try:
                os.remove(os.path.join(self.folder, name))
            except OSError:
                pass

    def commit(self, columns: Iterable[str], updates: pd.DataFrame | None = None, appends: pd.DataFrame | None = None,
               forced_kinds: Mapping[str, str] | None = None, nan_columns: Iterable[str] | None = None,
               fingerprints: Mapping[str, str] | None = None,
               value_types: Mapping[str, str] | None = None) -> None:
        """Atomically apply a checkpoint: replace the values of stored rows, append new rows and set the schema.

        :param columns: the columns (without the key column) of the table after this call, in order.
          Stored columns that are not listed are removed, and new ones are added (empty for the rows that
          are not updated).
        :param updates: DataFrame indexed by key with the new values of rows that are stored (all of `columns`).
        :param appends: DataFrame indexed by key with new rows (all of `columns`).
        :param forced_kinds: dict column -> kind for columns whose kind is not inferred from the values
          (KIND_BINARY).
        :param nan_columns: columns whose NaN values are valid (see :func:`series_to_arrow`).
        :param fingerprints: dict column -> fingerprint of the code that computed the column, recorded in the
          manifest. The recorded fingerprints of the other columns that stay are kept.
        :param value_types: dict column -> name of the type of its values, recorded in the same way.
        """
        # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        columns = list(columns)
        nan_columns = set(nan_columns or ())
        forced_kinds = dict(forced_kinds or {})
        key_column = self.key_column
        self.acquire_writer()
        old = self._refresh()
        updates = updates if updates is not None else pd.DataFrame(index=pd.Index([], dtype=object))
        appends = appends if appends is not None else pd.DataFrame(index=pd.Index([], dtype=object))
        if old is not None:
            self._ensure_index()
            old_columns, old_kinds, old_nulls = old["columns"], old["kinds"], old["nulls"]
            old_blocks = old["blocks"]
        else:
            old_columns, old_kinds, old_nulls, old_blocks = [], {}, {}, []
        total_rows = sum(b["rows"] for b in old_blocks)

        def to_table(frame: pd.DataFrame) -> tuple[pa.Table, dict[str, str]]:
            arrays, kinds = {}, {}
            for column in columns:
                if len(frame) == 0:
                    kind, array = KIND_NULL, pa.nulls(0, pa.float64())
                else:
                    kind, array = series_to_arrow(frame[column], forced_kinds.get(column), column in nan_columns)
                arrays[column], kinds[column] = array, kind
            key_array = pa.array(frame.index.tolist(), type=pa.string())
            return pa.table([key_array] + [arrays[c] for c in columns], names=[key_column] + columns), kinds

        update_table, update_kinds = to_table(updates)
        append_table, append_kinds = to_table(appends)

        # New schema
        new_kinds = {}
        for column in columns:
            kind = join_kinds(update_kinds[column], append_kinds[column])
            stored = old_kinds.get(column)
            if column in forced_kinds and stored is not None and stored != KIND_NULL and stored != forced_kinds[column]:
                stored = None   # redefined column: the stored values cannot be used
            new_kinds[column] = join_kinds(stored, kind) if stored is not None else kind
        schema_changed = columns != list(old_columns) \
            or any(new_kinds[c] != old_kinds.get(c) for c in columns)

        # Where the updated rows are: block -> [(row inside the block, row of the updates table)]
        update_blocks = {}
        if len(updates) > 0:
            for source_row, key in enumerate(updates.index.tolist()):
                position = self._pos[key]
                block_id = bisect.bisect_right(self._starts, position) - 1
                update_blocks.setdefault(block_id, []).append((position - self._starts[block_id], source_row))

        def aligned(table: pa.Table, table_kinds: dict[str, str]) -> pa.Table:
            """The rows of a table of incoming data, with the kinds of the new schema."""
            arrays = [table[key_column].combine_chunks()]
            arrays.extend(cast_array(table[c], table_kinds[c], new_kinds[c]) for c in columns)
            return pa.table(arrays, names=[key_column] + columns)

        last_id = len(old_blocks) - 1
        new_files, new_entries, obsolete = [], [], []
        written = []   # (entry, table) of the blocks written, in order
        null_delta = {c: 0 for c in columns}

        def write(table: pa.Table) -> None:
            table = table.combine_chunks()
            for entry, piece in self._write_blocks(table, new_files):
                new_entries.append(entry)
                written.append((entry, piece))

        try:
            for block_id, entry in enumerate(old_blocks):
                add_rows = block_id == last_id and len(appends) > 0
                if not (schema_changed or block_id in update_blocks or add_rows):
                    new_entries.append(entry)
                    continue
                table = self._read_block_table(entry)
                if schema_changed:
                    arrays = [table[key_column].combine_chunks()]
                    for column in columns:
                        redefined = column in forced_kinds and old_kinds.get(column) not in (None, KIND_NULL,
                                                                                            forced_kinds[column])
                        if column in table.column_names and not redefined:
                            arrays.append(cast_array(table[column], old_kinds[column], new_kinds[column]))
                        else:
                            arrays.append(pa.nulls(table.num_rows, _ARROW_TYPES[new_kinds[column]]))
                    table = pa.table(arrays, names=[key_column] + columns)
                if block_id in update_blocks:
                    local, source = (np.array(v) for v in zip(*update_blocks[block_id]))
                    replaced = table.take(pa.array(local))
                    index = np.arange(table.num_rows)
                    index[local] = table.num_rows + np.arange(len(local))
                    index = pa.array(index)
                    arrays = [table[key_column].combine_chunks()]
                    for column in columns:
                        new_values = cast_array(update_table[column], update_kinds[column], new_kinds[column])
                        new_values = new_values.take(pa.array(source))
                        merged = pa.concat_arrays([table[column].combine_chunks(), new_values])
                        arrays.append(merged.take(index))
                        null_delta[column] += new_values.null_count - replaced[column].null_count
                    table = pa.table(arrays, names=[key_column] + columns)
                if add_rows:
                    table = pa.concat_tables([table, aligned(append_table, append_kinds)])
                write(table)
                obsolete.append(entry["file"])
            if len(appends) > 0 and not old_blocks:
                write(aligned(append_table, append_kinds))
            new_entries, joined = self._join_small_blocks(new_entries, new_files, obsolete)
            self._fault("blocks_written")
        except BaseException:
            self._delete_files(new_files)
            raise

        # Empty cells of the whole table
        if schema_changed:
            # All the rows were rewritten: count them again
            nulls = {c: sum(piece[c].null_count for _, piece in written) for c in columns}
        else:
            nulls = {c: old_nulls.get(c, 0) + null_delta[c] + append_table[c].null_count for c in columns}

        manifest = dict(version=(old["version"] + 1) if old else 1,
                        key_column=key_column, columns=columns,
                        kinds={c: new_kinds[c] for c in columns},
                        nulls=nulls,
                        blocks=new_entries,
                        csv_export_version=old.get("csv_export_version") if old else None)
        for name, given in (("fingerprints", fingerprints), ("value_types", value_types)):
            recorded = {**((old or {}).get(name) or {}), **(given or {})}
            recorded = {c: recorded[c] for c in columns if c in recorded}
            if recorded:
                manifest[name] = recorded
        try:
            self._publish(manifest)
        except BaseException:
            if not self._manifest_is(manifest):
                self._delete_files(new_files)
            raise
        self._fault("manifest_swapped")
        self._delete_files(obsolete)

        # In-memory state: row positions never change, so the key map stays valid
        if self._pos is None:
            self._pos = {}
        if len(appends) > 0:
            self._pos.update(zip(appends.index.tolist(), range(total_rows, total_rows + len(appends))))
        self._starts = list(np.concatenate([[0], np.cumsum([e["rows"] for e in new_entries])[:-1]]).astype(int)) \
            if new_entries else []
        for name in obsolete:
            self._block_cache.pop(name, None)
        for entry, table in written + joined:
            if entry is new_entries[-1]:
                self._cache_block(entry["file"], table)

    def _manifest_is(self, manifest: Mapping[str, Any]) -> bool:
        """True if the manifest on disk is the given one (a swap that raised after os.replace)."""
        try:
            with open(self.manifest_path, "r", encoding="utf-8") as manifest_file:
                return json.load(manifest_file).get("version") == manifest["version"]
        except (OSError, ValueError):
            return False

    # -- CSV import -------------------------------------------------------------------------------------------------

    def import_csv(self, csv_path: str, binary_converters: Mapping[str, Callable[[pd.Series], pd.Series]] | None = None,
                   key_normalizer: Callable[[pd.Index], pd.Index] | None = None, chunk_rows: int | None = None,
                   nan_columns: Iterable[str] | None = None) -> None:
        """Create the store from a CSV file written by previous enb versions, reading it in chunks (bounded memory).
        The CSV file is not modified. The kinds of the columns are those that `pandas.read_csv` infers
        for the whole file (chunks can infer different dtypes, so the file is read twice: first to determine the
        kind of each column, then to convert it).

        :param binary_converters: dict column -> function(Series of CSV text) -> Series of bytes, for the columns
          that are stored as binary (see :mod:`enb.tables._encoding`).
        :param key_normalizer: function(pandas Index of keys) -> Index, applied to the keys.
        :param nan_columns: columns whose NaN values are valid: in the CSV file, `nan` is a stored NaN value
          and an empty cell is an empty cell.
        """
        self.acquire_writer()
        if self.exists():
            raise FileExistsError(f"The store {self.folder!r} already exists")
        try:
            self._import_csv(csv_path, binary_converters, key_normalizer, chunk_rows, nan_columns)
        except BaseException:
            # A failed import leaves nothing behind
            self.release_writer()
            try:
                os.rmdir(self.folder)
            except OSError:
                pass
            raise

    def _import_csv(self, csv_path: str, binary_converters: Mapping[str, Callable[[pd.Series], pd.Series]] | None,
                    key_normalizer: Callable[[pd.Index], pd.Index] | None, chunk_rows: int | None,
                    nan_columns: Iterable[str] | None = None) -> None:
        # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        binary_converters = dict(binary_converters or {})
        key_column = self.key_column
        chunk_rows = int(chunk_rows or self.block_rows)
        text_dtypes = {key_column: str, **{c: str for c in binary_converters}}
        # The text of the cells of these columns is read as it is (pandas would turn "nan" into an empty cell)
        nan_columns = set(nan_columns or ()) - set(binary_converters)
        raw_text = {c: _identity for c in nan_columns}

        def read_chunks(**kwargs) -> Iterable[pd.DataFrame]:
            if not raw_text:
                return pd.read_csv(csv_path, chunksize=chunk_rows, low_memory=False, **kwargs)
            # The nan_is_valid columns are read apart, as text without any NA detection (recent pandas versions
            # turn "" and "nan" into missing values even when a converter returns them as text), and joined
            # to the rest of the columns chunk by chunk
            header = list(pd.read_csv(csv_path, nrows=0).columns)
            used = kwargs.get("usecols")
            wanted = [c for c in header if used is None or c in used]
            raw_columns = [c for c in wanted if c in raw_text]
            other_columns = [c for c in wanted if c not in raw_text]
            if not raw_columns:
                return pd.read_csv(csv_path, chunksize=chunk_rows, low_memory=False, **kwargs)
            raw_reader = pd.read_csv(csv_path, chunksize=chunk_rows, low_memory=False, usecols=raw_columns,
                                     dtype=str, keep_default_na=False, na_filter=False)
            if not other_columns:
                return raw_reader
            other_kwargs = dict(kwargs, usecols=other_columns)
            dtype = kwargs.get("dtype")
            if isinstance(dtype, dict):
                other_kwargs["dtype"] = {c: t for c, t in dtype.items() if c not in raw_text}
            elif dtype is not None:
                other_kwargs["dtype"] = {c: dtype for c in other_columns}
            other_reader = pd.read_csv(csv_path, chunksize=chunk_rows, low_memory=False, **other_kwargs)
            return (pd.concat([other_chunk, raw_chunk], axis=1)[wanted]
                    for other_chunk, raw_chunk in zip(other_reader, raw_reader))

        # Pass 1: the kind of each column, and the last row of each key
        columns, kinds, candidates = None, {}, set()
        last_row, row_number = {}, 0
        for chunk in read_chunks(dtype=text_dtypes):
            if columns is None:
                columns = [c for c in chunk.columns if c != key_column]
            keys = pd.Index(chunk[key_column])
            if key_normalizer is not None and len(keys) > 0:
                keys = key_normalizer(keys)
            last_row.update(zip(keys.tolist(), range(row_number, row_number + len(chunk))))
            row_number += len(chunk)
            for column in columns:
                if column in binary_converters:
                    kinds[column] = KIND_BINARY
                    continue
                if column in nan_columns:
                    kinds[column] = KIND_FLOAT
                    continue
                series = chunk[column]
                kind = None
                if series.dtype == np.bool_:
                    kind = KIND_BOOL
                elif series.dtype.kind in "iu":
                    kind = KIND_INT
                elif series.dtype.kind == "f":
                    missing = int(series.isna().sum())
                    if missing == len(series):
                        kind = KIND_NULL
                    else:
                        values = series.to_numpy()
                        values = values[~np.isnan(values)]
                        if missing > 0 and np.all(np.isfinite(values)) and np.all(values == np.floor(values)):
                            # Integers with empty cells, or floats written as "3.0"?
                            kind = KIND_INT
                            candidates.add(column)
                        else:
                            kind = KIND_FLOAT
                else:
                    inferred = pd.api.types.infer_dtype(series, skipna=True)
                    kind = {"empty": KIND_NULL, "boolean": KIND_BOOL}.get(inferred, KIND_STRING)
                kinds[column] = join_kinds(kinds.get(column, KIND_NULL), kind)
        if columns is None:
            # No rows: read the header only
            columns = [c for c in pd.read_csv(csv_path, nrows=0).columns if c != key_column]
            kinds = {c: KIND_BINARY if c in binary_converters else KIND_NULL for c in columns}
        candidates = {c for c in candidates if kinds[c] == KIND_INT}
        if candidates:
            for chunk in read_chunks(usecols=sorted(candidates), dtype=str):
                for column in list(candidates):
                    text = chunk[column].dropna()
                    if text.str.contains(r"[.eEnN]", regex=True).any():
                        kinds[column] = KIND_FLOAT
                        candidates.discard(column)
                if not candidates:
                    break
        kept = set(last_row.values())
        has_duplicates = len(kept) != row_number
        del last_row

        # Pass 2: write the blocks
        text_dtypes = {key_column: str, **{c: str for c, k in kinds.items() if k in (KIND_STRING, KIND_BINARY)}}
        new_files, entries = [], []
        nulls = {c: 0 for c in columns}
        row_number = 0
        try:
            for chunk in read_chunks(dtype=text_dtypes):
                chunk_start = row_number
                row_number += len(chunk)
                keys = pd.Index(chunk[key_column])
                if key_normalizer is not None and len(keys) > 0:
                    keys = key_normalizer(keys)
                if has_duplicates:
                    mask = np.fromiter((chunk_start + i in kept for i in range(len(chunk))), dtype=bool,
                                       count=len(chunk))
                    chunk = chunk[mask]
                    keys = keys[mask]
                arrays = [pa.array(keys.tolist(), type=pa.string())]
                for column in columns:
                    if column in binary_converters:
                        _, array = series_to_arrow(binary_converters[column](chunk[column]), KIND_BINARY)
                    elif column in nan_columns:
                        array = _nan_valid_text_to_arrow(chunk[column], column)
                    else:
                        chunk_kind, array = series_to_arrow(chunk[column])
                        array = cast_array(array, chunk_kind, kinds[column])
                    nulls[column] += array.null_count
                    arrays.append(array)
                table = pa.table(arrays, names=[key_column] + columns)
                for entry, _ in self._write_blocks(table, new_files):
                    entries.append(entry)
            self._fault("blocks_written")
        except BaseException:
            self._delete_files(new_files)
            raise
        manifest = dict(version=1, key_column=key_column, columns=columns, kinds=kinds, nulls=nulls,
                        blocks=entries, csv_export_version=1)
        self._publish(manifest)
        self._pos = self._starts = None
        self._block_cache.clear()

    def remove(self) -> None:
        """Delete the whole store."""
        self.release_writer()
        shutil.rmtree(self.folder, ignore_errors=True)
        self._manifest = self._manifest_sig = self._pos = self._starts = None
        self._block_cache.clear()
        forget_store(self.folder)

    # -- CSV export -------------------------------------------------------------------------------------------------

    def export_csv(self, csv_path: str, text_encoders: Mapping[str, Callable[[pd.Series], pd.Series]] | None = None,
                   nan_columns: Collection[str] | None = None) -> None:
        """Write the table as a CSV file in the format that the previous enb versions used
        (`DataFrame.to_csv(index=True)` of the table), and remember that this version of the store was exported.

        :param text_encoders: dict column -> function(Series) -> Series with the text (as the CSV file holds it)
          of the cells of columns whose stored values are not the CSV text (e.g., binary columns).
        :param nan_columns: columns whose NaN values are valid. Their NaN values are written as `nan`
          and their empty cells as empty text. If None (e.g., `enb csv`, which does not know the table's
          column properties), they are the columns that store a NaN value: no other column does.
        """
        manifest = self._refresh()
        if manifest is None:
            return
        if nan_columns is None:
            nan_columns = self._columns_with_stored_nan()
        self.acquire_writer()
        os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
        tmp_path = f"{csv_path}.{uuid.uuid4().hex}.tmp"
        text_encoders = dict(text_encoders or {})
        for column, kind in manifest["kinds"].items():
            if kind == KIND_BINARY and column not in text_encoders:
                text_encoders[column] = _binary_to_csv_text
        for column in (nan_columns or ()):
            text_encoders.setdefault(column, _nan_valid_csv_text)
        try:
            first = True
            for frame in self.iter_frames(nan_columns=nan_columns):
                for column, encoder in text_encoders.items():
                    if column in frame.columns:
                        frame[column] = encoder(frame[column])
                frame.to_csv(tmp_path, index=True, header=first, mode="w" if first else "a")
                first = False
            if first:
                pd.DataFrame(columns=manifest["columns"], index=pd.Index([], name=self.key_column)).to_csv(
                    tmp_path, index=True)
            os.replace(tmp_path, csv_path)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        manifest = dict(self._refresh())
        manifest["csv_export_version"] = manifest["version"]
        self._publish(manifest)

    def _columns_with_stored_nan(self) -> list[str]:
        """Return the sorted list of the float columns that hold a (non-empty) NaN value in some block.
        Only the columns whose NaN values are valid store NaN: elsewhere NaN is an empty cell."""
        manifest = self._refresh()
        if manifest is None:
            return []
        pending = sorted(c for c, k in manifest["kinds"].items() if k == KIND_FLOAT)
        found = []
        for entry in manifest["blocks"]:
            if not pending:
                break
            table = self._read_block_table(entry, pending)
            for column in list(pending):
                if pc.any(pc.fill_null(pc.is_nan(table[column]), False)).as_py():
                    found.append(column)
                    pending.remove(column)
        return sorted(found)


# ---------------------------------------------------------------------------------------------------------------------
# SIGTERM ends the process normally
# ---------------------------------------------------------------------------------------------------------------------

def _sigterm_to_exit(signum: int, frame: FrameType | None) -> NoReturn:  # pylint: disable=unused-argument
    """SIGTERM handler: restore the default action and exit normally, so that the exit hooks run."""
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    sys.exit(128 + signum)


def install_sigterm_exit() -> None:
    """Make SIGTERM end the process normally (exit hooks run) unless a handler is already set. Only possible
    from the main thread."""
    try:
        if signal.getsignal(signal.SIGTERM) is signal.SIG_DFL:
            signal.signal(signal.SIGTERM, _sigterm_to_exit)
    except (ValueError, OSError, AttributeError):   # not the main thread, or no SIGTERM on this platform
        pass
