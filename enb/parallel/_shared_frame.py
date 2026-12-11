#!/usr/bin/env python3
"""Share a DataFrame with the workers of a parallel computation without sending it with every task.

A :class:`SharedFrame` is created in the head process from a DataFrame. Its :meth:`SharedFrame.handle` is a small
picklable :class:`SharedHandle` that is passed to the tasks (it travels through the pool pipes or ray task
arguments, a few hundred bytes); a task calls :meth:`SharedHandle.read` with the columns it needs and gets
a DataFrame with only those columns.

- With the local pool, the data are written once to an Arrow IPC file in the system temp dir (unique name, owned
  by us, deleted when the SharedFrame is closed, at interpreter exit, and when a later SharedFrame finds it
  orphaned by a dead process). Workers memory-map it and read only the buffers of the columns they ask for.
- With ray, the Arrow bytes are put once in the object store (`ray.put`) and the handle carries the object reference,
  so remote nodes receive them once.
- Columns Arrow cannot store (arbitrary python objects) travel pickled in the handle (and are sent with it).

Types are preserved (dtypes, index, column labels), with one normalization: a column of python lists of numbers is
stored as Arrow lists and read back as lists of python numbers (numpy scalars inside become python numbers).
The bytes read back are only ever those written by this object: the file is checked for owner, size and a random
token before it is opened, and pickled data never come from a file.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/21"

from typing import TYPE_CHECKING
import atexit
import dataclasses
import glob
import os
import pickle
import tempfile
import uuid
from typing import Any, Optional

import numpy as np
import pandas as pd
import pyarrow as pa

if TYPE_CHECKING:
    from collections.abc import Hashable, Iterable
    from typing import Literal

_TOKEN_KEY = b"enb_share_token"
_FILE_PREFIX = "enb_share_"


def _is_list_of_numbers_column(series: pd.Series) -> bool:
    """True if all cells of an object column are python lists/tuples of python/numpy numbers (and at least one is not empty)."""
    if series.dtype != object or len(series) == 0:
        return False
    any_value = False
    for cell in series:
        if not isinstance(cell, list):
            return False
        for value in cell:
            if isinstance(value, (bool, np.bool_, int, float, np.integer, np.floating)):
                any_value = True
            else:
                return False
    return any_value


def _arrow_column(series: pd.Series) -> tuple[pa.Array | pa.ChunkedArray, bool]:
    """Return (pyarrow array, is_list_of_numbers), or raise if Arrow cannot hold the column."""
    if _is_list_of_numbers_column(series):
        return pa.array([np.asarray(cell) for cell in series]), True
    return pa.Array.from_pandas(series), False


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def remove_orphaned_files(tmp_dir: str | None = None) -> None:
    """Delete shared files left by processes that no longer exist (killed without cleanup).
    Only files of this user whose name has the pattern of a SharedFrame file are considered."""
    for path in glob.glob(os.path.join(tmp_dir or tempfile.gettempdir(), f"{_FILE_PREFIX}*.arrow")):
        try:
            pid = int(os.path.basename(path)[len(_FILE_PREFIX):].split("_")[0])
            if not _pid_alive(pid) and os.stat(path).st_uid == os.getuid():
                os.remove(path)
        except (ValueError, OSError):
            continue


@dataclasses.dataclass
class SharedHandle:
    """Picklable reference to the data of a :class:`SharedFrame`. Use :meth:`read` in the worker."""
    kind: str  # "file", "ray" or "bytes"
    labels: list  # original column labels, in order
    internal_names: list  # names of the Arrow columns, aligned with labels (None for pickled columns)
    list_columns: list  # labels stored as lists of numbers
    pickled: Optional[bytes]  # pickled DataFrame with the columns Arrow cannot store (same index)
    index_names: list
    dtypes: list  # original dtype of each label
    index_columns: list  # names of the Arrow columns that hold the index
    path: Optional[str] = None
    size: Optional[int] = None
    token: Optional[str] = None
    ref: Any = None  # ray.ObjectRef of the Arrow bytes
    data: Optional[bytes] = None  # the Arrow bytes themselves (kind "bytes")
    columns_dtype: Any = None  # dtype of the original column index (pandas >= 3 infers str for string labels)
    pickled_index: Optional[bytes] = None  # the pickled index, if Arrow cannot hold its values

    def _open_table(self) -> pa.Table:
        if self.kind == "file":
            stat = os.stat(self.path)
            if stat.st_uid != os.getuid() or stat.st_size != self.size:
                raise RuntimeError(f"The shared file {self.path} is not the one that was written for this handle")
            table = pa.ipc.open_file(pa.memory_map(self.path, "r")).read_all()
        else:
            if self.kind == "ray":
                import ray  # pylint: disable=import-outside-toplevel
                data = ray.get(self.ref)
            else:
                data = self.data
            table = pa.ipc.open_stream(pa.py_buffer(data)).read_all()
        if (table.schema.metadata or {}).get(_TOKEN_KEY) != self.token.encode():
            raise RuntimeError("The shared data do not carry the token of this handle")
        return table

    def read(self, columns: Iterable[Hashable] | None = None) -> pd.DataFrame:
        """Return a DataFrame with the given columns (all by default, in the original order), the original
        index and dtypes. Only the buffers of those columns are read from the Arrow data."""
        columns = list(self.labels) if columns is None else list(columns)
        position = {label: i for i, label in enumerate(self.labels)}
        unknown = [c for c in columns if c not in position]
        if unknown:
            raise KeyError(f"Columns not in the shared frame: {unknown}")
        arrow_wanted = [c for c in columns if self.internal_names[position[c]] is not None]
        table = self._open_table()
        selected = table.select([self.internal_names[position[c]] for c in arrow_wanted] + list(self.index_columns))
        frame = selected.to_pandas()
        if self.pickled_index is None:
            frame.index.names = self.index_names
        else:
            frame.index = pickle.loads(self.pickled_index)
        frame = frame.rename(columns={self.internal_names[position[c]]: c for c in arrow_wanted})
        for label in arrow_wanted:
            original = self.dtypes[position[label]]
            if label not in self.list_columns and frame[label].dtype != original:
                frame[label] = frame[label].astype(original)
            if label in self.list_columns:
                frame[label] = [cell.tolist() for cell in frame[label]]
        pickled_wanted = [c for c in columns if self.internal_names[position[c]] is None]
        if pickled_wanted:
            extra = pickle.loads(self.pickled)[pickled_wanted]
            extra.index = frame.index
            frame = pd.concat([frame, extra], axis=1)
        frame = frame[columns]
        frame.columns = pd.Index(columns, dtype=self.columns_dtype, tupleize_cols=False)
        return frame


class SharedFrame:
    """A DataFrame made available to workers. Use as a context manager (or call :meth:`close`):

    >>> with SharedFrame(df) as shared:
    ...     handle = shared.handle()   # pass it to the tasks; in a task: handle.read(["a", "b"])

    :param df: the DataFrame to share (it is not modified)
    :param use_ray: if True, the Arrow bytes are put in the ray object store (ray must be initialized);
      if False, they are written to a temp file. If None (default), `enb.parallel._ray.is_ray_enabled()` decides.
    :param tmp_dir: directory of the temp file (default: the system temp dir, outside the project)
    """

    def __init__(self, df: pd.DataFrame, use_ray: bool | None = None, tmp_dir: str | None = None) -> None:
        if use_ray is None:
            import enb.parallel._ray  # pylint: disable=import-outside-toplevel
            use_ray = enb.parallel._ray.is_ray_enabled()
        self._path = None
        self._closed = False
        labels = list(df.columns)
        internal, list_columns, arrays, pickled_labels = [], [], [], []
        for i, label in enumerate(labels):
            try:
                array, is_list = _arrow_column(df.iloc[:, i])
            except (pa.ArrowException, TypeError, ValueError, OverflowError):
                internal.append(None)
                pickled_labels.append(i)
                continue
            internal.append(f"c{i}")
            arrays.append((f"c{i}", array))
            if is_list:
                list_columns.append(label)
        index_names = list(df.index.names)
        token = uuid.uuid4().hex
        # Indexes of tables with tuple or mixed-type keys cannot be stored in Arrow columns: they are pickled
        levels = df.index.levels if isinstance(df.index, pd.MultiIndex) else [df.index]
        pickled_index = pickle.dumps(df.index) if any(
            level.dtype == object and pd.api.types.infer_dtype(level, skipna=True) not in ("string", "empty")
            for level in levels) else None
        empty = df.iloc[:, :0] if pickled_index is None else df.iloc[:, :0].reset_index(drop=True)
        table = pa.Table.from_pandas(empty, preserve_index=True)
        index_columns = list(table.column_names)
        for name, array in arrays:
            table = table.append_column(name, array)
        table = table.replace_schema_metadata({**(table.schema.metadata or {}), _TOKEN_KEY: token.encode()})
        pickled = pickle.dumps(df.iloc[:, pickled_labels]) if pickled_labels else None
        self._handle = SharedHandle(
            kind="ray" if use_ray else "file", labels=labels, internal_names=internal, list_columns=list_columns,
            pickled=pickled, dtypes=list(df.dtypes), index_names=index_names, index_columns=index_columns, token=token,
            columns_dtype=df.columns.dtype, pickled_index=pickled_index)
        if use_ray:
            import ray  # pylint: disable=import-outside-toplevel
            sink = pa.BufferOutputStream()
            with pa.ipc.new_stream(sink, table.schema) as writer:
                writer.write_table(table)
            self._handle.ref = ray.put(sink.getvalue().to_pybytes())
        else:
            remove_orphaned_files(tmp_dir)
            descriptor, path = tempfile.mkstemp(prefix=f"{_FILE_PREFIX}{os.getpid()}_", suffix=".arrow",
                                                dir=tmp_dir or tempfile.gettempdir())
            self._path = path
            atexit.register(self.close)
            with os.fdopen(descriptor, "wb") as shared_file:
                with pa.ipc.new_file(shared_file, table.schema) as writer:
                    writer.write_table(table)
            self._handle.path = path
            self._handle.size = os.path.getsize(path)

    def handle(self) -> SharedHandle:
        """Return the picklable :class:`SharedHandle` for the workers."""
        if self._closed:
            raise ValueError("The shared frame was closed")
        return self._handle

    def read(self, columns: Iterable[Hashable] | None = None) -> pd.DataFrame:
        """Read columns in this process (same as `handle().read`)."""
        return self.handle().read(columns)

    def close(self) -> None:
        """Delete the temp file (if any). Safe to call several times."""
        self._closed = True
        path, self._path = self._path, None
        if path is not None:
            try:
                os.remove(path)
            except OSError:
                pass
            atexit.unregister(self.close)
        self._handle.ref = None

    def __enter__(self) -> SharedFrame:
        return self

    def __exit__(self, *exc_info: object) -> Literal[False]:
        self.close()
        return False

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # pylint: disable=broad-except
            pass
