#!/usr/bin/env python3
"""Worker-side cache of the serialized row computation context (see enb.tables.table.compute_target_rows).

The cache is not kept in a module global: dill serializes the state of enb's modules by value with
the column functions, and unpickling a context (or an object returned by a worker) replaces those
globals. It is kept as an attribute of the sys module, which is always serialized by reference.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/03/01"

from typing import TYPE_CHECKING
import copy
import sys

import dill

if TYPE_CHECKING:
    import pandas as pd
    from enb.tables.table import ATable

_CACHE_ATTRIBUTE = "_enb_row_context_cache"


def get_context(context_path: str, context_token: str, reuse: bool) -> tuple[ATable, list[tuple], pd.DataFrame]:
    """Return (atable_instance, column_fun_tuples, empty_df) for a chunk. The context file is read once
    per worker and chunk.

    If reuse is True, all rows of the worker share one unpickled context (no isolation between rows).
    If reuse is False, every row receives an object graph that is pristine: the context is unpickled
    once per worker and chunk into a master that is never handed out, and each call returns a deep copy
    of it. If the master cannot be deep-copied, the rest of the chunk (in this worker) falls back to
    unpickling a fresh context for every call, and a warning is logged once.
    """
    # token -> [context bytes, unpickled master or None, deepcopy_failed]. Only the context of the
    # current chunk is kept.
    cache = sys.__dict__.setdefault(_CACHE_ATTRIBUTE, {})
    entry = cache.get(context_token)
    if entry is None:
        cache.clear()
        with open(context_path, "rb") as context_file:
            entry = cache[context_token] = [context_file.read(), None, False]
    if reuse:
        if entry[1] is None:
            entry[1] = dill.loads(entry[0])
        return entry[1]
    if entry[2]:
        return dill.loads(entry[0])
    if entry[1] is None:
        entry[1] = dill.loads(entry[0])
    try:
        return copy.deepcopy(entry[1])
    except Exception as ex:  # pylint: disable=broad-except
        entry[2] = True
        entry[1] = None
        import enb  # pylint: disable=import-outside-toplevel
        enb.logger.warn(f"The row context cannot be deep-copied ({type(ex).__name__}: {ex}). "
                        f"Falling back to unpickling it for every row of this chunk (slower).")
        return dill.loads(entry[0])
