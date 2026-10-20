#!/usr/bin/env python3
"""Worker-side cache of the serialized row computation context (see enb.atable.compute_target_rows).

The cache is not kept in a module global: dill serializes the state of enb's modules by value with
the column functions, and unpickling a context (or an object returned by a worker) replaces those
globals. It is kept as an attribute of the sys module, which is always serialized by reference.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/03/01"

import sys

import dill

_CACHE_ATTRIBUTE = "_enb_row_context_cache"


def get_context(context_path, context_token, reuse):
    """Return (atable_instance, column_fun_tuples, empty_df) for a chunk. The context file is read once
    per worker and chunk. If reuse is False, a fresh copy is unpickled for every call."""
    # token -> [context bytes, unpickled context or None]. Only the context of the current chunk is kept.
    cache = sys.__dict__.setdefault(_CACHE_ATTRIBUTE, {})
    entry = cache.get(context_token)
    if entry is None:
        cache.clear()
        with open(context_path, "rb") as context_file:
            entry = cache[context_token] = [context_file.read(), None]
    if not reuse:
        return dill.loads(entry[0])
    if entry[1] is None:
        entry[1] = dill.loads(entry[0])
    return entry[1]
