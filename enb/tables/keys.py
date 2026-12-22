#!/usr/bin/env python3
"""The keys of the rows of a table: :class:`Sample` and the functions that normalize key values and file paths.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import ast
import numbers
import os
import re
import numpy as np
import pandas as pd
import enb
from enb import _platform
from enb.config import options

if TYPE_CHECKING:
    from typing import Any
    from collections.abc import Iterable


class Sample(tuple):
    """What the column functions of a table with several key fields receive as `sample`: the tuple of the key values
    (so `a, b = sample`, `sample[0]`, equality and hashing work as with any tuple), with one attribute per key field,
    e.g., `sample.file_path` and `sample.task_name` in an experiment. Experiments also set `sample.task` (the task
    object) and `sample.file` (the row of the file in the dataset table, or None if it is not there).

    Tables with a single key field receive the key value itself, not a Sample.
    """

    def __new__(cls, values: Iterable = (), fields: Iterable[str] = ()) -> Sample:
        sample = super().__new__(cls, values)
        sample.__dict__.update(zip(fields, sample))  # instance attributes: they win over e.g. tuple.count
        return sample

    def __reduce__(self):
        return type(self), (tuple(self),), self.__dict__ or None


def get_canonical_key_path(path: str | os.PathLike) -> str:
    """The key of a path in a path field (see :attr:`Table.path_fields`): relative to the project root, whether or not
    the file exists. Absolute paths are made relative to it; relative paths are taken as relative to it already, so
    this function can be applied again to its result."""
    path = os.fspath(path)
    if not isinstance(path, str) or not path:
        return path
    if not os.path.isabs(path) and _platform.slashes(os.path.normpath(path)) == path and not path.startswith(".."):
        return path
    root = enb.parallel._ray.remote_project_path() if enb.parallel._ray.is_remote_node() else options.project_root
    return _platform.slashes(_platform.relpath(os.path.join(root, path), root))


def _plain_key_value(value: object) -> object:
    """numpy scalars (e.g., np.int64(1) or np.str_("a")) get the same key as the equivalent python value."""
    if isinstance(value, np.generic) and isinstance(value, (numbers.Number, np.str_, np.bool_)):
        return value.item()
    return value


def _key_elements(index: object) -> list:
    """The list of values of a row index (the index itself if it is a single value)."""
    if isinstance(index, (str, numbers.Number, os.PathLike, np.generic)):
        return [index]
    return list(index)


def indices_to_internal_loc(values) -> str:
    """Given an index value or a tuple of values, return the string that identifies that row in the persistence.

    This is only used internally: the DataFrames returned by get_df and load_saved_df are indexed by the values
    themselves. The values are not rewritten (paths of path fields are made canonical before, see
    :attr:`Table.path_fields`), only numpy scalars are written as the equivalent python ones.

    :return: a unique string for indexing given the input values
    """
    if isinstance(values, (str, numbers.Number, np.str_, np.bool_)):
        values = [values]

    return str(tuple(_plain_key_value(v) for v in values))


_NUMPY_NUMBER_IN_LOC = re.compile(r"np\.(?:u?int|float)\d*\(([^()]*)\)")


def normalize_numpy_locs(locs: pd.Index) -> pd.Index:
    """Return the given pandas Index of internal locs with the numpy number reprs found in them replaced
    by the plain python ones, e.g., "(np.int64(3),)" -> "(3,)" (the locs written by numpy>=2 before numpy
    scalars were converted to python scalars in indices_to_internal_loc). The same Index is returned
    if there is nothing to replace."""
    if not locs.str.contains("np.", regex=False).any():
        return locs
    return locs.map(lambda loc: _NUMPY_NUMBER_IN_LOC.sub(r"\1", loc))


def internal_loc_to_index(internal_loc: str) -> Any:
    """Transform an enb-generated location (index VALUE) and return the corresponding index value.
    This value can be a single string-like object, or a tuple of string-like objects."""
    index = ast.literal_eval(internal_loc)

    if len(index) == 1:
        return index[0]

    return index


def unpack_index_value(index: object) -> list:
    """Unpack an enb-created |DataFrame| index NAME and return its elements.
    IMPORTANT: This method deals with index NAMEs, because enb currently supports; 
    this is NOT the inverse of indices_to_internal_loc (see internal_loc_to_index instead)
    
    This can be useful to iterate homogeneously regardless of whether single-element
    or multiple-element (tuple) indices are used.  

    :return: If input is a string, it returns a list with that string as its only element.
      If input is a list, it returns a copy of that list. 
    """
    if isinstance(index, (str, numbers.Number)):
        return [index]
    return list(index)


def get_canonical_path(file_path: str) -> str:
    """
    :return: the canonical version of a path to be stored in the database, to make sure
      indexing is consistent across code using |Table| and its subclasses.
    """
    if enb.parallel._ray.is_remote_node():
        return _platform.slashes(_platform.relpath(file_path, enb.parallel._ray.remote_project_path()))
    return _platform.slashes(_platform.relpath(file_path, options.project_root))
