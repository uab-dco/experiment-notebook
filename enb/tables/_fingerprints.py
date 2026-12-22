"""Private: a fingerprint of the code of each column function, stored with the results, so that a table can tell
when the stored values of a column were computed by different code than the current one."""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

import ast
import functools
import hashlib
import inspect
import textwrap

import enb


def function_fingerprint(fun) -> str | None:
    """Short hash of the source code of a column function (the function that the user wrote, under the wrappers
    that enb adds), or None if the source is not available or cannot be read. Blank lines, comments, indentation and the spacing
    of the code do not change it, because the hash is that of the parsed code."""
    try:
        while isinstance(fun, functools.partial):
            fun = fun.func
        source = textwrap.dedent(inspect.getsource(inspect.unwrap(fun)))
        tree = ast.parse(source)
    except Exception:  # pylint: disable=broad-except
        # No source (OSError, TypeError), or one that cannot be read: e.g., the file was edited while the stage ran, so that
        # the lines of the function are not those of its code any more (SyntaxError, tokenize.TokenError...). Losing the
        # rows that were computed for that would be much worse than not recording the fingerprint of the column
        return None
    return hashlib.sha256(ast.dump(tree).encode("utf-8")).hexdigest()[:16]


def column_fingerprints(table, columns) -> dict[str, str]:
    """Dict column -> fingerprint of the current function of the column (columns without source are left out)."""
    result = {}
    for column in columns:
        properties = table.column_to_properties.get(column)
        fun = getattr(properties, "fun", None)
        fingerprint = function_fingerprint(fun) if fun is not None else None
        if fingerprint is not None:
            result[column] = fingerprint
    return result


#: (store folder, stale columns with their current fingerprints) already warned about in this process
_warned = set()


def warn_if_stale(table, store, columns) -> None:
    """Log one warning (per store and set of changed columns, in this process) naming the columns of the table
    whose stored values were computed by code that is not the current one. Nothing is recomputed."""
    if store is None or not store.exists():
        return
    stored = store.fingerprints
    if not stored:
        return
    stored_columns = set(store.columns)
    current = column_fingerprints(table, [c for c in columns if c in stored and c in stored_columns])
    stale = sorted(c for c, fp in current.items() if fp != stored[c])
    if not stale:
        return
    key = (store.folder, tuple((c, current[c]) for c in stale))
    if key in _warned:
        return
    _warned.add(key)
    names = ", ".join(repr(c) for c in stale)
    enb.logger.warn(
        f"{type(table).__name__}: the stored values of column(s) {names} were computed by different code than "
        f"the current column function(s) (the code was edited, or another table class with the same name "
        f"uses the same persistence folder), and they are used as they are. To compute them again, run with "
        f"-f (--force, --overwrite) or delete the folder {store.folder!r}.")
