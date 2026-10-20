#!/usr/bin/env python3
"""Prototype (opt-in) SQLite index of ATable persistence CSV files.

The persistence CSV files remain the reference format. The database is a cache that stores,
for each row of a CSV file, its private index value (loc) and the exact text of its CSV record.
It allows reading only the rows that a get_df() call needs, instead of parsing the whole CSV
file, and it can always be rebuilt from the CSV file (it can be deleted at any time).

DataFrames are always produced by pandas.read_csv on the stored record text, so values are parsed
exactly as when the whole CSV file is read. Because pandas infers the dtype of each column from
the whole file, the database keeps, for every column, the state that whole-file inference would
yield (see `ColumnState`), and forces the corresponding dtype when only some rows are parsed.

The CSV file is the only writer-visible state that other code relies on. The database records the
size, modification time and a fingerprint of the CSV it reflects. Whenever the CSV changes outside
this module, the database is updated: incrementally if rows were only appended, or rebuilt otherwise.

When rows are stored with write_csv=False, the database holds rows that are not in the CSV yet
("pending" rows). They are written to the CSV by the next call with write_csv=True. While rows are
pending, the database is the reference and must not be deleted.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/03/01"

import hashlib
import io
import json
import numbers
import os
import re
import sqlite3

import pandas as pd

#: Version of the database layout. Databases with another version are rebuilt.
SCHEMA_VERSION = "1"

#: Number of bytes at the beginning and end of the reflected CSV content used as fingerprint.
FINGERPRINT_BYTES = 65536


try:
    # pylint: disable=no-name-in-module
    from pandas._libs.parsers import STR_NA_VALUES as _NA_STRINGS
except ImportError:  # pragma: no cover
    _NA_STRINGS = {"", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan", "1.#IND", "1.#QNAN",
                   "<NA>", "N/A", "NA", "NULL", "NaN", "None", "n/a", "nan", "null"}


_NUMBER_TEXT = re.compile(r"[+-]?(?:(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|inf|infinity)", re.IGNORECASE)


def _parses_as_number(value):
    """True if value is a number (not NaN) or a string that pandas would read as one."""
    if isinstance(value, str):
        return _NUMBER_TEXT.fullmatch(value.strip()) is not None
    try:
        return bool(value == value) and not isinstance(value, bool) and isinstance(value, numbers.Number)
    except (TypeError, ValueError):
        return False


class PendingRowsConflictError(Exception):
    """The persistence CSV was modified outside enb while the database held rows
    not yet written to it (get_df with write_csv=False)."""


class ColumnState:
    """State of a column as pandas.read_csv(low_memory=False) would infer it for a whole file.

    The state of the whole file is the join of the states of its parts, so it can be updated
    incrementally when rows are appended.
    """
    EMPTY = "empty"  # all values missing -> float64 of NaN
    INT = "int"  # int64, no missing values
    FLOAT = "float"  # float64 (numbers, possibly with missing values)
    BOOL = "bool"  # bool, no missing values
    BOOL_NA = "bool_na"  # object column with bools and NaN
    OBJECT = "object"  # object column of raw strings and NaN
    UNSUPPORTED = "unsupported"  # anything else (e.g., uint64): subsets cannot be parsed exactly

    _numeric = {INT, FLOAT}
    _boolean = {BOOL, BOOL_NA}

    @classmethod
    def from_series(cls, series):
        """State of a column parsed by read_csv from a part of the file."""
        kind = series.dtype
        if kind == "int64":
            return cls.INT
        if kind == "float64":
            return cls.EMPTY if series.isna().all() else cls.FLOAT
        if kind == "bool":
            return cls.BOOL
        if kind == "object":
            non_null = series.dropna()
            if len(non_null) == 0:
                return cls.EMPTY
            if all(isinstance(v, bool) for v in non_null.values):
                return cls.BOOL_NA
            # Numbers that did not fit a numeric dtype (e.g., integers beyond int64 mixed with negative
            # values or missing values, which pandas then keeps as raw strings, "nan" included) may be
            # parsed as numbers when other rows are present: such columns are not supported
            # (pd.to_numeric is deliberately not used: pandas 2.3 segfaults on strings such as
            # '3e2293939291e1e1be7687...', which are common, e.g., in sha256 hex digests)
            not_numeric = [v for v in non_null.values if not _parses_as_number(v)]
            if all(isinstance(v, str) and v.strip() in _NA_STRINGS for v in not_numeric):
                return cls.UNSUPPORTED
            return cls.OBJECT
        return cls.UNSUPPORTED

    @classmethod
    def join(cls, a, b):
        """State of the concatenation of two parts with states a and b."""
        if a is None:
            return b
        if b is None:
            return a
        if a == b:
            return a
        if cls.UNSUPPORTED in (a, b):
            return cls.UNSUPPORTED
        if cls.OBJECT in (a, b):
            return cls.OBJECT
        if a == cls.EMPTY or b == cls.EMPTY:
            other = b if a == cls.EMPTY else a
            return {cls.INT: cls.FLOAT, cls.FLOAT: cls.FLOAT,
                    cls.BOOL: cls.BOOL_NA, cls.BOOL_NA: cls.BOOL_NA}[other]
        if a in cls._numeric and b in cls._numeric:
            return cls.FLOAT
        if a in cls._boolean and b in cls._boolean:
            return cls.BOOL_NA
        # numbers mixed with booleans
        return cls.OBJECT

    @classmethod
    def forced_dtype(cls, state):
        """dtype passed to read_csv when parsing a subset of rows, or None."""
        return {cls.EMPTY: "float64", cls.INT: "int64", cls.FLOAT: "float64", cls.BOOL: "bool",
                cls.OBJECT: object}.get(state)


def split_records(lines, quote='"', newline="\n"):
    """Group physical lines (str or bytes, each ending with a newline except perhaps the last one)
    into CSV records, since a quoted field may contain newlines.
    pandas writes quotes doubled inside quoted fields, so a record is complete when it contains
    an even number of quote characters. An incomplete last record is not returned."""
    pending = []
    quotes = 0
    for line in lines:
        pending.append(line)
        quotes += line.count(quote)
        if quotes % 2 == 0 and line.endswith(newline):
            yield pending[0] if len(pending) == 1 else pending[0][:0].join(pending)
            pending = []
            quotes = 0


def text_lines(text):
    """Split text into lines at "\n" only (str.splitlines also splits at other characters)."""
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def record_loc(record):
    """Return the first field (the private index value) of a CSV record."""
    if record.startswith('"'):
        i = 1
        while True:
            j = record.index('"', i)
            if j + 1 < len(record) and record[j + 1] == '"':
                i = j + 2
                continue
            return record[1:j].replace('""', '"')
    return record.split(",", 1)[0].rstrip("\r\n")


def file_stat(path):
    """(size, mtime_ns) of path, or None if it does not exist."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def file_fingerprint(path, size):
    """Hash of the first and last FINGERPRINT_BYTES of the first `size` bytes of path."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read(min(size, FINGERPRINT_BYTES)))
        if size > FINGERPRINT_BYTES:
            f.seek(max(FINGERPRINT_BYTES, size - FINGERPRINT_BYTES))
            h.update(f.read(size - max(FINGERPRINT_BYTES, size - FINGERPRINT_BYTES)))
    return h.hexdigest()


#: If not None, directory where the databases are kept (instead of the per-user cache dir).
db_dir = None


def default_db_dir():
    """Directory where the databases are kept by default (a per-user cache dir, outside the project,
    so that the databases are never synchronized or committed with the project)."""
    if db_dir is not None:
        return db_dir
    # pylint: disable=import-outside-toplevel
    import appdirs
    return os.path.join(os.path.abspath(os.path.expanduser(appdirs.user_cache_dir())),
                        "enb", "persistence_db")


def default_db_path(csv_path, db_dir=None):
    """Path of the database for a persistence CSV file."""
    csv_path = os.path.realpath(os.path.abspath(csv_path))
    digest = hashlib.sha1(csv_path.encode("utf-8")).hexdigest()[:16]
    return os.path.join(db_dir or default_db_dir(), f"{os.path.basename(csv_path)}.{digest}.sqlite")


class PersistenceDB:
    """SQLite cache of one persistence CSV file. Used only from the main process."""

    def __init__(self, csv_path, db_path=None):
        self.csv_path = os.path.abspath(csv_path)
        self.db_path = db_path or default_db_path(csv_path)
        self._con = None
        self._meta = None

    def __reduce__(self):
        # Module globals that hold databases may be serialized by value when tasks are sent to
        # parallel workers: never carry the connection (workers do not use the database).
        return PersistenceDB, (self.csv_path, self.db_path)

    # Connection and metadata
    def connect(self):
        if self._con is not None:
            return self._con
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        try:
            self._con = self._open()
        except sqlite3.DatabaseError:
            # Not a database or corrupted: it is only a cache
            self._remove_db_files()
            self._con = self._open()
        return self._con

    def _open(self):
        con = sqlite3.connect(self.db_path, timeout=60, isolation_level=None)
        # A rollback journal works on every filesystem; the database is a cache that is rebuilt
        # if it is ever lost or corrupted (unless it holds pending rows).
        con.execute("PRAGMA journal_mode=DELETE")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        version = con.execute("SELECT v FROM meta WHERE k='schema_version'").fetchone()
        if version is None or version[0] != SCHEMA_VERSION:
            con.execute("DROP TABLE IF EXISTS rows")
            con.execute("DELETE FROM meta")
            con.execute("INSERT INTO meta VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
        con.execute("CREATE TABLE IF NOT EXISTS rows ("
                    "rid INTEGER PRIMARY KEY, loc TEXT NOT NULL UNIQUE, record TEXT NOT NULL)")
        con.execute("PRAGMA quick_check(1)")
        return con

    def _remove_db_files(self):
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except OSError:
                pass

    def close(self):
        if self._con is not None:
            self._con.close()
            self._con = None
            self._meta = None

    def delete(self):
        """Remove the database files (the CSV is not modified)."""
        self.close()
        self._remove_db_files()

    def meta(self):
        if self._meta is None:
            rows = self.connect().execute("SELECT k, v FROM meta").fetchall()
            self._meta = {k: json.loads(v) if k != "schema_version" else v for k, v in rows}
        return self._meta

    def _set_meta(self, **values):
        con = self.connect()
        con.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                        [(k, json.dumps(v)) for k, v in values.items()])
        self._meta = None

    @property
    def header(self):
        """Header record of the CSV (with line terminator), or None if the table is empty."""
        return self.meta().get("header")

    @property
    def columns(self):
        return self.meta().get("columns") or []

    @property
    def states(self):
        return self.meta().get("states") or {}

    @property
    def pending_rid(self):
        """Rows with rid > pending_rid are not in the CSV yet (None: no pending rows)."""
        return self.meta().get("pending_rid")

    @property
    def rewrite_pending(self):
        """True if the CSV must be fully rewritten from the database."""
        return bool(self.meta().get("rewrite_pending"))

    @property
    def has_pending(self):
        return self.rewrite_pending or self.pending_rid is not None

    def row_count(self):
        return self.connect().execute("SELECT COUNT(*) FROM rows").fetchone()[0]

    def can_read_subsets(self):
        """True if subsets of rows can be parsed exactly as when the whole file is parsed."""
        return ColumnState.UNSUPPORTED not in self.states.values() and not self.meta().get("has_duplicates")

    # Synchronization with the CSV
    def is_in_sync(self):
        """True if the database reflects the current CSV file (plus pending rows, if any)."""
        meta = self.meta()
        return meta.get("csv_stat") is not None and tuple(meta["csv_stat"]) == file_stat(self.csv_path)

    def sync(self):
        """Make the database reflect the CSV file. Return the number of records (re)read from the CSV."""
        con = self.connect()
        con.execute("BEGIN IMMEDIATE")
        try:
            self._meta = None
            read = self._sync_locked()
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            self._meta = None
            raise
        self._meta = None
        return read

    def _sync_locked(self):
        meta = self.meta()
        stat = file_stat(self.csv_path)
        known = tuple(meta["csv_stat"]) if meta.get("csv_stat") else None
        if known is not None and known == stat:
            return 0
        if self.has_pending:
            if stat is None and known is None:
                return 0
            raise PendingRowsConflictError(
                f"{self.csv_path} was modified outside enb while {self.db_path} held rows "
                f"computed with write_csv=False that are not in the CSV. Move the CSV away and run "
                f"get_df(write_csv=True) to write them, or delete the database to discard them.")
        if stat is None or stat[0] == 0:
            self._clear()
            self._set_meta(csv_stat=list(stat) if stat else None, csv_fingerprint=None)
            return 0
        if known is not None and stat[0] > known[0] and meta.get("csv_fingerprint") \
                and file_fingerprint(self.csv_path, known[0]) == meta["csv_fingerprint"] \
                and self._ends_with_newline_at(known[0]):
            return self._ingest(offset=known[0], stat=stat)
        self._clear()
        return self._ingest(offset=0, stat=stat)

    def _ends_with_newline_at(self, size):
        with open(self.csv_path, "rb") as f:
            f.seek(size - 1)
            return f.read(1) == b"\n"

    def _clear(self):
        con = self.connect()
        con.execute("DELETE FROM rows")
        con.execute("DELETE FROM meta WHERE k != 'schema_version'")
        self._meta = None

    def _ingest(self, offset, stat, batch_size=100000):
        """Read the CSV from byte `offset` (0: whole file, including the header), streaming."""
        header = self.header if offset else None
        columns = self.columns if offset else None
        states = dict(self.states) if offset else {}
        consumed = offset
        count = 0
        batch = []
        with open(self.csv_path, "rb") as f:
            f.seek(offset)
            for record_bytes in split_records(f, quote=b'"', newline=b"\n"):
                consumed += len(record_bytes)
                record = record_bytes.decode("utf-8")
                if header is None:
                    header = record
                    columns = list(pd.read_csv(io.StringIO(header), nrows=0).columns)
                    continue
                batch.append(record)
                if len(batch) >= batch_size:
                    self._insert_records(batch, replace=False)
                    states = self._join_states(states, header, batch)
                    count += len(batch)
                    batch = []
        if batch:
            self._insert_records(batch, replace=False)
            states = self._join_states(states, header, batch)
            count += len(batch)
        if header is None:
            self._set_meta(csv_stat=list(stat), csv_fingerprint=None)
            return 0
        # An incomplete last record (interrupted write) is not stored, and the reflected
        # size excludes it, so that the database is checked again on the next sync.
        reflected_stat = [consumed, stat[1]] if consumed == stat[0] else [consumed, -1]
        self._set_meta(header=header, columns=columns, states=states, csv_stat=reflected_stat,
                       csv_fingerprint=file_fingerprint(self.csv_path, consumed))
        return count

    def _insert_records(self, records, replace):
        con = self.connect()
        sql = "INSERT OR REPLACE INTO rows (loc, record) VALUES (?, ?)" if replace \
            else "INSERT INTO rows (loc, record) VALUES (?, ?)"
        try:
            con.executemany(sql, ((record_loc(r), r) for r in records))
        except sqlite3.IntegrityError:
            # Duplicated locs in the CSV: keep the last one, as the CSV loader does.
            # The dtypes of whole-file parsing include the dropped rows, so subsets are not used
            # until the table is fully rewritten (which removes the duplicates).
            self._set_meta(has_duplicates=True)
            for r in records:
                loc = record_loc(r)
                con.execute("DELETE FROM rows WHERE loc = ?", (loc,))
                con.execute("INSERT INTO rows (loc, record) VALUES (?, ?)", (loc, r))

    @staticmethod
    def _join_states(states, header, records, chunk=100000):
        states = dict(states)
        for start in range(0, len(records), chunk):
            df = pd.read_csv(io.StringIO(header + "".join(records[start:start + chunk])), low_memory=False)
            for column in df.columns:
                states[column] = ColumnState.join(states.get(column), ColumnState.from_series(df[column]))
        return states

    # Reading
    def read_frame(self, locs=None):
        """Return the raw DataFrame that pandas.read_csv(low_memory=False) would return for the
        reflected CSV content (plus pending rows), restricted to the given locs (all rows if None),
        in file order."""
        con = self.connect()
        header = self.header
        if header is None:
            return None
        if locs is None:
            records = [r[0] for r in con.execute("SELECT record FROM rows ORDER BY rid")]
        else:
            con.execute("CREATE TEMP TABLE IF NOT EXISTS wanted (loc TEXT PRIMARY KEY)")
            con.execute("DELETE FROM wanted")
            con.executemany("INSERT OR IGNORE INTO wanted VALUES (?)", ((loc,) for loc in locs))
            records = [r[0] for r in con.execute(
                "SELECT record FROM rows JOIN wanted USING (loc) ORDER BY rid")]
            con.execute("DELETE FROM wanted")
        states = self.states
        dtype = {c: ColumnState.forced_dtype(s) for c, s in states.items() if ColumnState.forced_dtype(s) is not None}
        df = pd.read_csv(io.StringIO(header + "".join(records)), low_memory=False, dtype=dtype)
        for column, state in states.items():
            if state == ColumnState.BOOL_NA and column in df.columns and df[column].dtype != object:
                df[column] = df[column].astype(object)
        return df

    # Writing
    def append_records_text(self, text, write_csv):
        """Append the records in `text` (written by DataFrame.to_csv without header) to the database
        and, if write_csv, to the CSV file. The CSV must be the one reflected by the database."""
        records = list(split_records(text_lines(text)))
        if not records:
            return
        con = self.connect()
        con.execute("BEGIN IMMEDIATE")
        try:
            self._meta = None
            if not self.is_in_sync():
                # Someone else modified the CSV file since the last sync
                self._sync_locked()
                self._meta = None
            last_rid = con.execute("SELECT COALESCE(MAX(rid), 0) FROM rows").fetchone()[0]
            self._insert_records(records, replace=False)
            states = self._join_states(self.states, self.header, records)
            values = dict(states=states)
            if write_csv and not self.has_pending:
                with open(self.csv_path, "a", newline="") as csv_file:
                    csv_file.write(text)
                stat = file_stat(self.csv_path)
                values.update(csv_stat=list(stat), csv_fingerprint=file_fingerprint(self.csv_path, stat[0]))
            elif not write_csv and self.pending_rid is None and not self.rewrite_pending:
                values.update(pending_rid=last_rid)
            self._set_meta(**values)
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            self._meta = None
            raise
        self._meta = None
        if write_csv and self.has_pending:
            self.flush_csv()

    def replace_all_text(self, text, write_csv):
        """Replace the whole table with `text` (written by DataFrame.to_csv with header)
        and, if write_csv, write it to the CSV file too."""
        con = self.connect()
        con.execute("BEGIN IMMEDIATE")
        try:
            self._meta = None
            if write_csv:
                # Written in place, as DataFrame.to_csv does (the path may be a symbolic link)
                with open(self.csv_path, "w", newline="") as csv_file:
                    csv_file.write(text)
            records = list(split_records(text_lines(text)))
            header, records = records[0], records[1:]
            con.execute("DELETE FROM rows")
            self._insert_records(records, replace=True)
            values = dict(header=header, columns=list(pd.read_csv(io.StringIO(header), nrows=0).columns),
                          states=self._join_states({}, header, records), has_duplicates=False)
            if write_csv:
                stat = file_stat(self.csv_path)
                values.update(csv_stat=list(stat), csv_fingerprint=file_fingerprint(self.csv_path, stat[0]),
                              pending_rid=None, rewrite_pending=False)
            else:
                values.update(rewrite_pending=True, pending_rid=None)
            self._set_meta(**values)
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            self._meta = None
            raise
        self._meta = None

    def flush_csv(self):
        """Write the pending rows (if any) to the CSV file."""
        if not self.has_pending:
            return
        con = self.connect()
        con.execute("BEGIN IMMEDIATE")
        try:
            self._meta = None
            if self.rewrite_pending or file_stat(self.csv_path) is None:
                with open(self.csv_path, "w", newline="") as csv_file:
                    csv_file.write(self.header)
                    for (record,) in con.execute("SELECT record FROM rows ORDER BY rid"):
                        csv_file.write(record)
            else:
                if not self.is_in_sync():
                    raise PendingRowsConflictError(
                        f"{self.csv_path} was modified outside enb while {self.db_path} held pending rows")
                with open(self.csv_path, "a", newline="") as csv_file:
                    for (record,) in con.execute("SELECT record FROM rows WHERE rid > ? ORDER BY rid",
                                                 (self.pending_rid,)):
                        csv_file.write(record)
            stat = file_stat(self.csv_path)
            self._set_meta(csv_stat=list(stat), csv_fingerprint=file_fingerprint(self.csv_path, stat[0]),
                           pending_rid=None, rewrite_pending=False)
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            self._meta = None
            raise
        self._meta = None
