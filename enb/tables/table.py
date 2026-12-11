#!/usr/bin/env python3
"""
.. include:: ../tag_definition.rst

:mod:`enb.tables.table`: Automatic tables with implicit column definition
-------------------------------------------------------------------

|ATable| produces |DataFrame| instances
=======================================

This module defines the |ATable| class,
which is the base for all automatic tables in |enb|.

All |ATable| subclasses generate a |DataFrame| instance when their `get_df`
method is successfully called. These are powerful dynamic tables that can be
used directly, and/or passed to some of the tools in the |aanalysis| module
to easily produce figures and tables.

|ATable| provides automatic persistence
=======================================

The produced tables are automatically stored into persistent disk storage in
CSV format. This offers several key advantages:

- It avoids recalculating already known values. This speeds up subsequent
  calls to `get_df` for the same inputs.

- It allows sharing your raw results in a convenient way.

- It can help you reuse results from different projects.

This is best supported for numeric, string, and boolean types,
which are assumed by default.
You can also use non-scalar types, e.g., list, tuple and dict types,
by setting the `has_iterable_values`
and `has_dict_values` for |ColumnProperties|'s constructor (more on that later).

Finally, you can use objects of a class that is a dataclass, or that defines `to_dict` and `from_dict`:
for this to work for a given column, set `object_class` in the aforementioned constructor.

The only restriction is not to use None nor any other value detected as null
by pandas, because these are used to efficiently signal the absence of data
(empty strings are also considered empty cells).

Persistence
===========

Every table stores its rows automatically (unless it is created with `persist=False`), by default in
`<persistence_dir>/<Table>.parquet/`, where `persistence_dir` is the option of that name (`persistence/` in the
project by default). The working persistence of a table with `csv_support_path=<dir>/persistence_<Table>.csv` is the folder
`<dir>/<Table>.parquet/` (see :mod:`enb.tables._storage`): Apache Parquet blocks of up to
`options.persistence_block_rows` rows and a manifest that is replaced atomically at the end of every chunk, so that
a killed run never leaves a partial row. Only one process can write to a table at a time (a second live writer gets
a `StoreLockedError`). The CSV file is never written automatically: it is an export of the table, built on demand with
`enb csv` or `export_csv()`. The persistence folder is always intact, even if the process is killed. An existing CSV of previous enb versions
is imported automatically when the folder does not exist.


Using existing |ATable| columns
===============================

|enb| implements several |ATable| subclasses that can be directly used in your code.
All |ATable| subclasses work as follows:

1. They accept an iterable (e.g., a list) of *indices* as an input. An
   *index* is often a string, e.g., a path to an element of your test dataset.
   Note that |enb| is capable of creating that list of indices if you point it
   to your dataset folder.

2. For each row, the set of defined data *columns*
   (e.g., the dependent/independent variables of an experiment)
   is computed and stored to disk along with the row's index.
   You can reuse existing ATable subclasses directly and/or create new subclasses.

Consider the following toy example::

        import enb

        class TableA(enb.tables.table.ATable):
            def column_index_length(self, index, row):
                return len(index)

Our `TableA` class accepts list-like values (e.g., strings) as indices,
and defines the `index_length` column as the number of elements (e.g.,
characters) in the index.

One can then use the `get_df` method to obtain a |DataFrame| instance as follows::

        table_a = TableA(index="my_index_name")
        example_indices = ["ab c" * i for i in range(10)]  # List of iterables
        df = table_a.get_df(target_indices=example_indices)
        print(df.head())

The previous code should produce the following output
(automatic timestamping columns not shown)::

                                 my_index_name  index_length
                                                           0
        ab c                              ab c             4
        ab cab c                      ab cab c             8
        ab cab cab c              ab cab cab c            12
        ab cab cab cab c      ab cab cab cab c            16


The dataframe is indexed by the key values themselves: `df.loc["ab cab c"]` is
a row. With several key fields (e.g., `index=["file_path", "quality"]`) the
index is a MultiIndex with unnamed levels, and the column functions receive a
:class:`Sample` (the tuple of the values, with an attribute per field). Key
fields that are file paths are declared with :attr:`ATable.path_fields`; their
values are made relative to the project root, and no other value is rewritten.

New columns: defining and composing |ATable| subclasses
=======================================================

|enb| defines many columns in their core and plugin classes. If you need
more, you can easily create new |ATable| subclasses with custom columns,
as explained next.

You can use string, number and boolean types for scalar columns,
and dict-like and list-like (mappings and iterables) for non-scalar columns.

Basic column definition
+++++++++++++++++++++++

The fastest way of defining a column is to subclass |ATable| and to create
methods with names that start with `column_`. The value returned by these
methods is automatically stored in the appropriate cell of the dataframe.

An example of this approach is copied from `TableA` above::

        import enb

        class TableA(enb.tables.table.ATable):
            def column_index_length(self, index, row):
                return len(index)

which defines the `index_length` column in that table.

Advanced column definition
++++++++++++++++++++++++++

To further customize your new columns, you can use the |column_function| decorator.

1.  You can add column metainformation on how |aanalysis| plots the data by
    default, e.g., labels, ranges, logarithmic axes, etc. An example column with
    descriptive label can be defined as follows::

        @enb.tables.table.column_function("uppercase", label="Uppercase version of the index")
        def set_character_sum(self, index, row):
            row["uppercase"] = index.upper()

    See the |ColumnProperties| class for all available plotting cues.

2.  You can set two or more columns with a single function. To do so, you can
    pass a list of |ColumnProperties| instances to the |column_function|
    decorator. Each instance describes one column, which can be independently
    customized.

3.  You can define columns to contain non-scalar data. The following default
    types are supported: tuples, lists, dicts. Note that using non-scalar data is
    generally slower than using scalar types, but allows easy aggregation and
    combination of variables.

4. You can mix strings and |ColumnProperties| instances in the |column_function| decorator.

The following snippet illustrates points 2 onwards::

        class TableB(TableA):
            @enb.tables.table.column_function("uppercase", label="Uppercase version of the index")
            def set_character_sum(self, index, row):
                row["uppercase"] = index.upper()

            @enb.tables.table.column_function(
                enb.tables.table.ColumnProperties(
                    "first_and_last",
                    label="First and last characters of the index",
                    has_dict_values=True),

                "constant_zero",

                enb.tables.table.ColumnProperties(
                    "space_count",
                    label="Number of spaces in the string",
                    plot_min=0),

            )
            def function_for_two_columns(self, index, row):
                row["first_and_last"] = {"first": index[0] if index else "",
                                         "last": index[-1] if index else ""}
                row["constant_zero"] = 0
                row["space_count"] = sum(1 for c in index if c == " ")

After the definition, the table's dataframe can be obtained with
`print(TableB().get_df(target_indices=example_indices).head())`
to obtain simething similar to::

                                      file_path index_length         uppercase               first_and_last space_count constant_zero
    __atable_index
    ('',)                                              0                      {'first': '', 'last': ''}           0             0
    ('ab c',)                          ab c            4              AB C  {'first': 'a', 'last': 'c'}           1             0
    ('ab cab c',)                  ab cab c            8          AB CAB C  {'first': 'a', 'last': 'c'}           2             0
    ('ab cab cab c',)          ab cab cab c           12      AB CAB CAB C  {'first': 'a', 'last': 'c'}           3             0
    ('ab cab cab cab c',)  ab cab cab cab c           16  AB CAB CAB CAB C  {'first': 'a', 'last': 'c'}           4             0
"""  # pylint: disable=line-too-long

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2019/09/19"

from typing import TYPE_CHECKING
import numbers
import numpy as np
import re
from builtins import hasattr
import ast
import collections
import collections.abc
import copy
import dataclasses
import datetime
import functools
import glob
import inspect
import itertools
import math
import os
import pickle
import sys
import contextlib
import threading
import time
import shutil
import traceback
import weakref
import pandas as pd
from typing import List

import enb.config
import enb.tables._encoding
import enb.tables._storage
import enb.tables._ram_budget
from enb.config import options
from enb._misc import get_defining_class_name

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Hashable, Iterable, Iterator, Mapping, Sequence
    from contextlib import AbstractContextManager
    from typing import Any, Literal, TypeVar
    from enb.analysis.plots import Cohort, Dataset
    from enb.tables._storage import ParquetStore
    from enb._console.reporting import Reporter, Status, TableProgress
    F = TypeVar("F", bound=Callable[..., Any])


class CorruptedTableError(Exception):
    """Raised when a table is Corrupted, e.g., when loading a
    CSV with missing indices.
    """

    def __init__(self, atable: ATable | None, ex: BaseException | None = None, msg: str | None = None) -> None:
        """
        :param msg: message describing the error that took place
        """
        super().__init__()
        self.atable = atable
        self.ex = ex
        self.msg = msg

    def __str__(self) -> str:
        attribute_strings = []
        for k, v in sorted(self.__dict__.items()):
            attribute_strings.append(f"{k}={repr(v)}")
        return f"{self.__class__.__name__}({', '.join(attribute_strings)})"

    def __repr__(self) -> str:
        return self.__str__()


class ColumnFailedError(CorruptedTableError):
    """Raised when a function failed to fill a column.
    """

    def __init__(self, atable: ATable | None = None, index: object = None, column: str | None = None,
                 msg: str | None = None, ex: BaseException | None = None,
                 exception_list: Iterable[BaseException] | None = None) -> None:
        """
        :param atable: atable instance that originated the problem
        :param column: column where the problem happened
        :param ex: main exception that lead to the problem, or None
        :param exception_list: a list of exceptions related to this one, e.g., all failing columns
        :param msg: message describing the problem, or None
        """
        # pylint: disable=too-many-arguments
        exception_list = exception_list if exception_list is not None else []
        super().__init__(atable=atable, msg=msg, ex=ex)
        self.index = index
        self.column = column
        self.exception_list = list(exception_list)

    def __str__(self) -> str:
        parts = []
        if self.exception_list:
            parts.append(f"{len(self.exception_list)} related exceptions")
        if self.index:
            parts.append(f"index={self.index}")
        if self.column:
            parts.append(f"column={self.column}")
        if self.msg:
            parts.append(
                f"msg='{repr(self.msg[:25])[1:-1]}{'...' if len(self.msg) > 25 else ''}'")

        failing_columns = set()
        for ex in itertools.chain((self.ex,), self.exception_list):
            try:
                if ex.column:
                    failing_columns.add(ex.column)
            except AttributeError:
                pass
        if failing_columns:
            parts.append(
                f"failing columns: {', '.join(repr(c) for c in failing_columns)}")

        return f"{self.__class__.__name__}({', '.join(parts)})" \
               f"{': ' + repr(self.ex) if self.ex else ''}"


class ColumnProperties:
    """All columns defined in an |ATable| subclass have a corresponding
    |ColumnProperties| instance, which provides metainformation about it. Its
    main uses are providing plotting cues and to allow non-scalar data (
    tuples, lists and dicts). Once an |ATable| subclass c is defined,
    `c.column_to_properties` contains a mapping from a column's name to its
    ColumnProperties instance. It is possible to change attributes of column
    properties instances, and to replace the ColumnProperties instances in
    `column_to_properties`. For instance, one may want to plot a column with
    its original cues first, and then create a second version with
    semi-logarithmic axes. Then it would suffice to use |aanalysis| tools
    with the |ATable| subclass default `column_to_properties` first,
    then modify one or more ColumnProperties instances, and finally apply the
    same tools again.
    """

    # pylint: disable=too-many-instance-attributes

    def __init__(self, name: str, fun: Callable | None = None, label: str | None = None,
                 plot_min: float | None = None, plot_max: float | None = None,
                 semilog_x: bool = False, semilog_y: bool = False,
                 semilog_x_base: float = 10, semilog_y_base: float = 10,
                 hist_label: str | None = None, hist_min: float | None = None, hist_max: float | None = None,
                 hist_bin_width: float | None = None,
                 has_dict_values: bool = False,
                 has_iterable_values: bool = False,
                 has_object_values: bool = False,
                 object_class: type | None = None,
                 persistent: bool = True,
                 nan_is_valid: bool = False,
                 hist_label_dict: dict | None = None,
                 **extra_attributes) -> None:
        """
        Column-function linking:

        :param name: unique name that identifies a column.
        :param fun: function to be invoked to fill a column value.
          If None, |enb| will set this for you
          when you define columns with `column_` or |column_function|.

        Type specification (mutually exclusive).

        :param has_dict_values: set to True if and only if the column cells
          contain value mappings (i.e., dicts),
          as opposed to scalar values. Both keys and values should be valid scalar values
          (numeric, string or boolean).
          It cannot be True if any other type is specified.
        :param has_iterable_values: set to True if and only if the column cells contain iterables,
          i.e., tuples or lists. It cannot be True if any other type is specified.
        :param object_class: if not None, the column cells contain instances of this class, which must be a
          dataclass, or define an instance method `to_dict(self) -> dict` and a classmethod
          `from_dict(cls, d) -> instance`. The dict form may only contain literal values (see
          :mod:`enb.tables._encoding`). It is how the objects are made persistent, and it is
          never unpickled with a plain pickle loader.
        :param has_object_values: no longer supported (arbitrary pickled objects are unsafe to load):
          if True, a ValueError tells to use `object_class` instead.
        :param persistent: if False, the column is computed but never stored in persistence, so it is computed again in
          every `get_df` call (e.g., intermediate data that cannot be made persistent).
        :param nan_is_valid: if True, a NaN (float) value in this numeric column is a computed value, not a missing
          one: it is not computed again, the column function may set it, and it is kept as NaN in the
          persistence, the CSV export (as `nan`) and the CSV import. Empty cells in the stored table (e.g.,
          rows or columns that were never computed) are still missing. If False (default), NaN cells are
          considered missing and computed again.

        .. note:: The `has_ast_values` property of the ColumnProperties instance
          will return true if and only if iterable or dict values are used.

        Plot rendering hints:

        :param label: descriptive label of the column,
          intended to be displayed in plot (e.g., axes) labels
        :param plot_min: minimum value to be plotted for the column. For histograms,
          this refers to the range of key (X-axis) values.
        :param plot_max: minimum value to be plotted for the column. For histograms,
          this refers to the range of key (X-axis) values.
        :param semilog_x: True if a log scale should be used in the X axis.
        :param semilog_y: True if a log scale should be used in the Y axis.
        :param semilog_x_base: log base to use if semilog_x is true.
        :param semilog_y_base: log base to use if semilog_y is true.

        Parameters specific to histograms, only applicable when has_dict_values is True.

        :param hist_bin_width: histogram bin used when calculating distributions
        :param hist_label_dict: None, or a dictionary with x-value to label dict
        :param secondary_label: secondary label for the column, i.e., the Y axis
          of an histogram column.
        :param hist_min: if not None, the minimum value to be plotted in histograms.
          If None, the Analyzer instance decides the range (typically (0,1)).
        :param hist_max: if not None, the maximum value to be plotted in histograms.
          If None, the Analyzer instance decides the range (typically (0,1)).
        :param hist_label: if not None, the label to be shown globally in the Y axis.

        User-defined attributes:

        :param extra_attributes: any parameters passed are set as attributes of the created
          instance (with __setattr__). These attributes are not directly used by |enb|'s core,
          but can be safely used by client code.
        """
        # pylint: disable=too-many-arguments,too-many-locals
        self.name = name
        self.fun = fun
        self.label = label if label is not None else clean_column_name(name)
        self.plot_min = plot_min
        self.plot_max = plot_max
        self.semilog_x = semilog_x
        self.semilog_y = semilog_y
        self.semilog_x_base = semilog_x_base
        self.semilog_y_base = semilog_y_base
        self.hist_bin_width = hist_bin_width
        self.has_dict_values = has_dict_values or self.hist_bin_width is not None
        self.has_iterable_values = has_iterable_values
        if has_object_values:
            raise ValueError(
                f"Column {name!r}: has_object_values is no longer supported, because arbitrary pickled objects "
                f"are unsafe to load. Declare the class of the objects with object_class=<class>: it must be a "
                f"dataclass, or define to_dict(self) -> dict and a classmethod from_dict(cls, d).")
        self.object_class = object_class
        self.persistent = persistent
        self.nan_is_valid = nan_is_valid
        if sum(1 for flag in (self.has_iterable_values,
                              self.has_dict_values,
                              self.object_class is not None) if flag) > 1:
            raise ValueError(
                "At most one of iterable, dict or object types can be specified.")
        if object_class is not None and not (
                dataclasses.is_dataclass(object_class)
                or (callable(getattr(object_class, "to_dict", None))
                    and callable(getattr(object_class, "from_dict", None)))):
            raise ValueError(
                f"Column {name!r}: object_class={object_class!r} must be a dataclass, or define "
                f"to_dict(self) -> dict and a classmethod from_dict(cls, d).")
        self.hist_label_dict = hist_label_dict
        self.hist_label = hist_label
        self.hist_min = hist_min
        self.hist_max = hist_max
        for k, v in extra_attributes.items():
            self.__setattr__(k, v)

    @property
    def has_ast_values(self) -> bool:
        """Determine whether this column requires ast for literal parsing,
        e.g., for supported non-scalar data: dicts and iterables.
        """
        return self.has_dict_values or self.has_iterable_values

    def __repr__(self) -> str:
        args = ", ".join(
            f"{repr(k)}={repr(v)}" for k, v in self.__dict__.items() if
            v is not None)
        return f"{self.__class__.__name__}({args})"


class MetaTable(type):
    """Metaclass for |ATable| and all subclasses, which guarantees that the
    column_to_properties is a static OrderedDict instance different from
    other classes' column_to_properties. This way, |ATable| and all
    subclasses can access and update their dicts separately for each class,
    effectively allowing to split the definition of columns across multiple
    |ATable| instances.

    Note: Table classes should inherit from |ATable|, not |MetaTable|.
    You probably don't ever need to use this class directly.
    """
    # pylint: disable=too-many-locals,too-many-branches
    automatic_column_function_prefix = "column_"
    pendingdefs_classname_fun_columnpropertylist = []

    def __new__(cls, name: str, bases: tuple[type, ...], dct: dict[str, Any]):
        if MetaTable in bases:
            raise SyntaxError(
                "Please use ATable, not MetaTable, for subclassing.")

        # Explore parent classes and search for all column_to_properties definitions,
        # so that they are inherited into the subclass cls.
        unique_bases = []
        for base in bases:
            if base in unique_bases:
                continue
            try:
                _ = base.column_to_properties
            except AttributeError:
                base.column_to_properties = collections.OrderedDict()
            unique_bases.append(base)
        bases = tuple(unique_bases)

        # The |ATable| subclass is initialized and its column_to_properties
        # is filled by default with the parent classes' definitions.
        dct.setdefault("column_to_properties", collections.OrderedDict())
        subclass = super().__new__(cls, name, bases, dct)
        for base in bases:
            try:
                # It is ok to update keys later decorated in the
                # subclasses. That happens after meta-creation,
                # therefore overwrites the following updates
                subclass.column_to_properties.update(base.column_to_properties)
            except AttributeError:
                pass

        # Make sure that subclasses do not re-use a base class column
        # function name without it being decorated as column function
        # (unexpected behavior).
        MetaTable.set_column_mro(subclass)

        # Add pending decorated and column_* methods
        # (declared as columns before subclass existed),
        # in the order they were declared
        # (needed when there are data dependencies between columns).
        inheritedclassname_fun_columnproperties_kwargs = [
            t for t in cls.pendingdefs_classname_fun_columnpropertylist
            if t[0] != subclass.__name__]
        decorated_classname_fun_columnproperties_kwargs = [
            t for t in cls.pendingdefs_classname_fun_columnpropertylist
            if t[0] == subclass.__name__]
        for _, fun, column_properties \
                in inheritedclassname_fun_columnproperties_kwargs:
            if isinstance(column_properties, collections.abc.Iterable):
                # Passed a list of instances:
                # make sure they are all ColumnProperties
                for cp in column_properties:
                    if not isinstance(cp, ColumnProperties):
                        raise SyntaxError(
                            f"Found {repr(cp)} not a ColumnProperties instance.")
                    ATable.add_column_function(target_class=subclass,
                                               fun=fun,
                                               column_properties=cp)
            else:
                ATable.add_column_function(target_class=subclass,
                                           fun=fun,
                                           column_properties=column_properties)

        # Column functions are added to a list while the class is being defined.
        # After that, the subclass' column_to_properties attribute is updated according
        # to the column definitions.
        funname_to_class_fun_columnproperties = {
            t[1].__name__: t for t in
            decorated_classname_fun_columnproperties_kwargs}

        for fun in (f for f in subclass.__dict__.values()
                    if inspect.isfunction(f)):
            try:
                # Decorated function: the column properties are already present
                _, fun, cp_list = \
                    funname_to_class_fun_columnproperties[fun.__name__]
                for column_properties in cp_list:
                    if column_properties.label == column_properties.name:
                        column_properties.label = clean_column_name(
                            column_properties.name)
                    ATable.add_column_function(target_class=subclass,
                                               fun=fun,
                                               column_properties=column_properties)
                del funname_to_class_fun_columnproperties[fun.__name__]
            except KeyError as ex:
                # Non decorated function: decorate automatically if it starts with 'column_*'
                assert all(cp.fun is not fun
                           for cp in subclass.column_to_properties.values())
                if not fun.__name__.startswith(
                        MetaTable.automatic_column_function_prefix):
                    continue
                column_name = fun.__name__[
                              len(MetaTable.automatic_column_function_prefix):]
                if not column_name:
                    raise SyntaxError(
                        f"Function name '{fun.__name__}' "
                        f"not allowed in ATable subclasses") from ex
                wrapper = MetaTable.get_auto_column_wrapper(fun=fun)
                ATable.add_column_function(
                    target_class=subclass,
                    fun=wrapper,
                    column_properties=ColumnProperties(
                        name=column_name,
                        label=clean_column_name(column_name),
                        fun=wrapper))

        assert len(funname_to_class_fun_columnproperties) == 0, \
            ("Did not process all pending columndefinitions:",
             subclass, funname_to_class_fun_columnproperties)
        cls.pendingdefs_classname_fun_columnpropertylist.clear()

        return subclass

    @staticmethod
    def set_column_mro(subclass: type) -> None:
        """
        Redefine column properties that have been defined in the child class,
        making sure the expected method resolution order (MRO) is maintained.

        This method prevents the parent's method be invoked to fill in the |DataFrame|,
        following intuitive OOP definition.
        """
        for column, properties in subclass.column_to_properties.items():
            try:
                defining_class_name = get_class_that_defined_method(
                    properties.fun).__name__
            except AttributeError:
                defining_class_name = None
            if defining_class_name != subclass.__name__:
                ctp_fun = properties.fun
                try:
                    sc_fun = getattr(subclass, properties.fun.__name__)
                except AttributeError:
                    # Not overwritten, nothing else to check here
                    continue

                if ctp_fun != sc_fun:
                    if get_defining_class_name(ctp_fun) \
                            != get_defining_class_name(sc_fun):
                        enb.logger.debug(f"Redefining column {ctp_fun}. "
                                         f"It now becomes {sc_fun}")
                        properties = copy.copy(properties)
                        properties.fun = ATable.build_column_function_wrapper(
                            fun=sc_fun, column_properties=properties)
                        subclass.column_to_properties[column] = properties

    @staticmethod
    def get_auto_column_wrapper(fun: Callable) -> Callable:
        """Create a wrapper for a function with a signature compatible with
        column-setting functions, so that its returned value is assigned to
        the row's column.
        """

        @functools.wraps(fun)
        def wrapper(self, index, row) -> None:
            row[_column_name] = fun(self, index, row)

        try:
            # pylint: disable=protected-access
            wrapper._redefines_column = fun._redefines_column
        except AttributeError:
            pass

        return wrapper


def clean_column_name(column_name: object) -> str:
    """Return a cleaned version of the column name, more indicated for display.
    """
    column_name = str(column_name).replace("_", " ").strip()
    column_name = column_name[:1].upper() + column_name[1:]
    return column_name


def _select_loaded_rows(loaded_table: pd.DataFrame, target_locs: list[str], private_index_column: str) -> pd.DataFrame:
    """Return the rows of loaded_table whose loc is in target_locs, in the order of target_locs,
    i.e., the inner join of target_locs with loaded_table on the index.
    """
    if loaded_table.index.is_unique:
        positions = loaded_table.index.get_indexer(target_locs)
        return loaded_table.take(positions[positions >= 0])
    target_df = pd.DataFrame(target_locs, columns=[private_index_column])
    target_df.set_index(private_index_column, drop=True, inplace=True)
    return target_df.merge(right=loaded_table, how="inner", left_index=True, right_index=True, copy=False)


# Nesting depth of the get_df scopes of the tables being processed, indexed by id(table).
# Kept outside the table instances so that they are never serialized.
_persistence_scope_depths = {}
#: Silent steps after the rows are computed (reloading the table, fsync) announce themselves from this many rows on.
SLOW_STEP_MIN_ROWS = 5000


#: Name of the column that tables built from an :class:`enb.Dataset` with named cohorts get automatically.
COHORT_COLUMN = "cohort"
#: Value of the cohort column for a row whose file is in none of the cohorts of the dataset.
NO_COHORT = "(no cohort)"


def _index_path(index: object):
    """The file path of a row index: the index itself, or its first element (e.g., in an Experiment)."""
    return index[0] if isinstance(index, (tuple, list)) else index


def _set_cohort_column(self: ATable, index: object, row: pd.Series) -> str:
    """Column function of the automatic `cohort` column: the name of the first cohort that has the file."""
    path = _index_path(index)
    names = self.__dict__.get("_cohort_chunk_names")  # the names of the rows of the chunk being computed
    if names is None or path not in names:
        names = self.dataset.cohort_names()
    return names.get(path, names.get(get_canonical_path(path)
                                     if isinstance(path, str) and os.path.isabs(path) else path, NO_COHORT))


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
    """The key of a path in a path field (see :attr:`ATable.path_fields`): relative to the project root, whether or not
    the file exists. Absolute paths are made relative to it; relative paths are taken as relative to it already, so
    this function can be applied again to its result."""
    path = os.fspath(path)
    if not isinstance(path, str) or not path:
        return path
    if not os.path.isabs(path) and os.path.normpath(path) == path and not path.startswith(".."):
        return path
    root = enb.parallel._ray.remote_project_path() if enb.parallel._ray.is_remote_node() else options.project_root
    return os.path.relpath(os.path.join(root, path), root)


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


def with_persistence_scope(fun: F) -> F:
    """Decorator for the get_df and fill methods of ATable subclasses. The outermost call of a table makes
    SIGTERM end the process normally (unless a handler is already set) from the start, and makes the stored data
    durable (fsync) at the end.
    """

    @functools.wraps(fun)
    def wrapper(self, *args, **kwargs):
        key = id(self)
        _persistence_scope_depths[key] = _persistence_scope_depths.get(key, 0) + 1
        try:
            if _persistence_scope_depths[key] == 1:
                self.__dict__.pop("_cohort_cache", None)  # the cohorts are read again in every run
                self._forget_key_lookups()
                enb.tables._storage.install_sigterm_exit()
                enb._console.settings.show_once()
            result = fun(self, *args, **kwargs)
            outermost = _persistence_scope_depths[key] == 1
            if outermost:
                self._sync_persistence()
            return result
        finally:
            _persistence_scope_depths[key] -= 1
            if _persistence_scope_depths[key] <= 0:
                _persistence_scope_depths.pop(key, None)
                self.__dict__.pop("_cohort_cache", None)
                self._forget_key_lookups()

    return wrapper


class ATable(metaclass=MetaTable):
    """Automatic table with implicit column definition.

    ATable subclasses have the `get_df` method, which returns a |DataFrame|
    instance with the requested data. You can use (multiple) inheritance
    using one or more ATable subclasses to combine the columns of those
    subclasses into the newly defined one. You can then define methods with
    names that begin with `column_`, or using the
    `@enb.tables.table.column_function` decorator on them.

    See |atable| for more detailed help and examples.
    """
    #: Default input sample extension.
    #: If affects the result of `enb.tables.table.get_all_test_files`,
    dataset_files_extension = ""
    #: Name of the index used internally.
    private_index_column = "__atable_index"
    #: Column names in this list are not retrieved nor saved to persistence,
    #: even if they are defined.
    ignored_columns = []
    #: Controls how the table is given to the parallel workers (see also the `reuse_row_context` option).
    #: If None (default), enb.config.options.reuse_row_context is used (True unless changed).
    #: If True or False, it overrides that option for this table class.
    #:
    #: If True, each worker unpickles the table, its column functions and its tasks (e.g., codecs) once
    #: per chunk and uses that single copy for all the rows it processes in the chunk (fastest). No isolation
    #: is provided: nothing a row computation (column functions, codec methods, any task method) does may
    #: depend on state left by a previous row. Every attribute they set must be assigned before being
    #: read in the same call, mutations of attributes of self are not seen by other workers or by the main
    #: process, and the results must not depend on which worker computes a row or in which order.
    #: To check a table, compute it with the option off and on and compare the DataFrames.
    #:
    #: If False, every row receives a pristine copy of the table: each worker unpickles it once per chunk
    #: and gives each row a deep copy of it (if the table cannot be deep-copied, a fresh copy is unpickled
    #: for every row instead, which is slower).
    reuse_row_context = None

    #: The key fields (names of `index`) that hold file paths. The key of such a field is the path relative to the
    #: project root, whether or not the file exists (see :func:`get_canonical_key_path`), so that all the ways of
    #: naming a file give the same row; column functions receive that form. Other fields are never rewritten.
    #: It can be a name, a list of names, True (the first field) or False (none). If None (default), the first field
    #: is a path in tables created with `dataset=`, and no field is in the rest. File tables (FilePropertiesTable and
    #: its subclasses) and experiments (their file field) already declare it. The `path_fields` argument of the
    #: constructor takes precedence.
    path_fields: bool | str | Iterable[str] | None = None

    #: If True (the default), a table that is not given a `csv_support_path` stores its rows automatically in
    #: `<persistence_dir>/<ClassName>.parquet`, so that rerunning only computes what is missing. Internal tables
    #: that are derived from other data on the fly (summaries, analyzers) set it to False.
    persists_by_default = True

    def get_reuse_row_context(self) -> bool:
        """Return True if the rows of this table share one table copy per worker and chunk. The
        `reuse_row_context` class attribute, if it is not None, takes precedence over
        `enb.config.options.reuse_row_context`."""
        if self.reuse_row_context is not None:
            return bool(self.reuse_row_context)
        return bool(options.reuse_row_context)

    def __init__(self, index: str | list[str] = "index", csv_support_path: str | None = None,
                 column_to_properties: Mapping[str, ColumnProperties] | None = None,
                 progress_report_period: float | None = None, ram_fraction: float | None = None,
                 input_ram_scale: float | None = None, min_ram_scale: float | None = None,
                 dataset: Dataset | Cohort | None = None,
                 persist: bool = True,
                 path_fields: bool | str | Iterable[str] | None = None) -> None:
        """
        :param path_fields: which key fields are file paths, see :attr:`path_fields`. If None, the class attribute.
        :param persist: if False, the table is not stored (it is computed again in every run), unless a
          `csv_support_path` is given. By default, the rows are stored in the persistence folder of the project
          (`enb.config.options.persistence_dir`, `persistence/` by default), in `<ClassName>.parquet`.
        :param dataset: if not None, an :class:`enb.Dataset` (or one of its cohorts): `get_df()` without
          `target_indices` computes the table for its files, instead of all the files in the dataset dir.
        :param index: string with column name or list of column names that will be
          used for indexing. Indices provided to self.get_df must be
          either one instance (when a single column name is given)
          or a list of as many instances as elements are contained in self.index.
          See `self.indices.
        :param csv_support_path: path that sets where the table is stored (`<dir>/persistence_<Table>.csv` is
          stored in the folder `<dir>/<Table>.parquet`). Most users do not need it: if None, the default folder
          (see `persist`) is used. Use `os.devnull` to disable persistence.
        :param column_to_properties: if not None, it is a mapping from strings to callables
          that defines the columns of the table and how to obtain the cell values
        :param progress_report_period: if not None, it must be a positive number of seconds
          that are waited between progress report messages (if applicable).
        :param ram_fraction: fraction of the RAM of the machine that may be in use while rows are computed (and not more
          than 97% of the memory limit of the container). A row starts while the memory in use plus what it is expected
          to need fits; what rows need is measured and learned while they run (see
          :func:`enb.tables._ram_budget.dispatch_within_budget`, :meth:`row_input_bytes` and :meth:`row_ram_key`). A row always
          runs if it is the only one. If None, the `ram_fraction` option is used (0.9 by default); 0 disables the
          limit. Only applies to the rows that are computed, not to those loaded from persistence, and it is not
          applied when ray is used.
        :param min_ram_scale: lower bound of the RAM that a row is expected to need, as a factor of the size returned by
          :meth:`row_input_bytes`: if None, the `min_ram_scale` option (1 by default). It only matters if it is larger
          than what is measured.
        :param input_ram_scale: deprecated name of `min_ram_scale`.
        """
        # Set up the index, column properties and persistence CSV file for this table
        self.dataset = dataset
        self.index = index
        self.path_fields = self._resolve_path_fields(path_fields if path_fields is not None else self.path_fields)
        if csv_support_path is None and persist and self.persists_by_default and options.persistence_dir:
            csv_support_path = default_csv_support_path(self.__class__.__name__)
        self.csv_support_path = csv_support_path
        _declared_tables.append(weakref.ref(self))
        if column_to_properties is not None:
            #: The `column_properties` attribute keeps track of what columns
            #: have been defined, and the methods that need to be called to computed them.
            #: The keys of this attribute can be used to determine the columns defined in a given
            #: class or instance. The values are |ColumnProperties| instances, which can be set
            #: manually after definition and before calling |Analyzer| subclasses' `get_df`.
            self.column_to_properties = collections.OrderedDict(
                column_to_properties)

        # Add the row_created and row_updated columns. The latter is updated by enb
        # everytime a row is modified.
        self.add_column_function(self.__class__,
                                 fun=lambda self, index,
                                            row: datetime.datetime.now().isoformat(),
                                 column_properties=ColumnProperties(
                                     "row_created"))
        self.add_column_function(self.__class__,
                                 fun=lambda self, index,
                                            row: datetime.datetime.now().isoformat(),
                                 column_properties=ColumnProperties(
                                     "row_updated"))

        # The automatic cohort column (only of this instance: other tables of the same class may not have it)
        self._auto_cohort_column = False
        if self._wants_cohort_column():
            self.column_to_properties = collections.OrderedDict(self.column_to_properties)
            self.add_column_function(self, fun=_set_cohort_column,
                                     column_properties=ColumnProperties(COHORT_COLUMN, label="Cohort"))
            self._auto_cohort_column = True

        # Initialize the periodicity with which progress is reported when -v is specified
        # in the CLI.
        progress_report_period = progress_report_period if progress_report_period is not None \
            else enb.config.options.progress_report_period
        if progress_report_period < 0:
            raise ValueError(
                f"Invalid progress_report_period {progress_report_period}")
        self.progress_report_period = progress_report_period
        self.ram_fraction, self.min_ram_scale = enb.tables._ram_budget.validate_parameters(
            ram_fraction, min_ram_scale, input_ram_scale)

        # ATable instances are intended to be instantiated and their get_df method called.
        # This variable helps send a user-friendly message if an ATable subclass is instantiated
        # but that method is not called.
        self._was_get_df_called = False
        # True while fill() runs get_df: the rows are computed and stored, but the table is not loaded or returned
        self._fill_only = False

    def __getstate__(self) -> dict[str, Any]:
        # The table that get_df() last returned is remembered (see enb.analysis.plots) so that enb.Analysis(table) can
        # use it, but it must not travel with the table to the worker processes, nor be copied.
        state = self.__dict__.copy()
        state.pop("_enb_last_df", None)
        state.pop("_cohort_cache", None)
        state.pop("_raw_keys", None)
        state.pop("_resolved_locs", None)
        return state

    # Row keys. A row is identified by the values of its key fields (self.indices). In the persistence, they are
    # stored as the string given by indices_to_internal_loc ("loc"), which is also the index of the DataFrames that
    # the internal methods use. get_df and load_saved_df return the DataFrame indexed by the values themselves.

    def _resolve_path_fields(self, declared: bool | str | Iterable[str] | None) -> tuple[str, ...]:
        """The tuple of the names of the path fields, given any of the forms of :attr:`path_fields`."""
        names = unpack_index_value(self.index)
        if declared is None:
            declared = self.dataset is not None
        if declared is True or declared is False:
            return tuple(names[:1]) if declared else ()
        declared = (declared,) if isinstance(declared, str) else tuple(declared)
        unknown = [name for name in declared if name not in names]
        if unknown:
            raise ValueError(f"{self.__class__.__name__}: path_fields {unknown} are not key fields (index={names}).")
        return declared

    def _canonicalize_indices(self, indices: Iterable) -> list:
        """The indices with the values of the path fields in their canonical form. How each one was given is
        remembered during the current get_df call, to find rows stored by previous versions of enb."""
        names = self.indices
        positions = [i for i, name in enumerate(names) if name in self.path_fields]
        indices = [tuple(index) if isinstance(index, Sample) else index for index in indices]
        if not positions:
            return indices
        cache = {}

        def canonical(value: object) -> object:
            if not isinstance(value, (str, os.PathLike)):
                return value
            if value not in cache:
                cache[value] = get_canonical_key_path(value)
            return cache[value]

        raw_keys = self.__dict__.setdefault("_raw_keys", {})
        result = []
        for index in indices:
            new_index = index
            if len(names) == 1:
                if isinstance(index, tuple) and len(index) == 1:
                    new_index = canonical(index[0])
                else:
                    new_index = canonical(index)
            elif isinstance(index, (tuple, list)) and len(index) == len(names):
                new_index = tuple(canonical(v) if i in positions else v for i, v in enumerate(index))
            if new_index is not index and (type(new_index) is not type(index) or new_index != index):
                raw_keys[new_index] = index
            result.append(new_index)
        return result

    def _forget_key_lookups(self) -> None:
        """Forget what is only valid during a get_df call (see _canonicalize_indices and _stored_locs)."""
        self.__dict__.pop("_raw_keys", None)
        self.__dict__.pop("_resolved_locs", None)

    def _legacy_locs(self, index: object, raw_index: object, cache: dict) -> Iterator[tuple[str, list]]:
        """The other locs under which enb before 2.0.0 may have stored the row of `index` (given as `raw_index`).
        Those versions rewrote any string that was an existing path (in any field) relative to the project root, and
        did not rewrite it if it was not, so the stored form depended on the files present at that moment.

        :return: tuples (loc, unsure), where unsure lists the (position, value) of the fields that are not paths and
          have been rewritten in that loc: _is_row_of tells whether the stored row is really the requested one.
        """
        names = self.indices
        elements, raw_elements = _key_elements(index), _key_elements(raw_index)
        if len(elements) != len(raw_elements):
            raw_elements = elements
        field_forms = []
        for position, (value, raw) in enumerate(zip(elements, raw_elements)):
            name = names[position] if len(names) > 1 and position < len(names) else names[0]
            plain = _plain_key_value(value)
            as_given = raw.item() if isinstance(raw, np.generic) and isinstance(raw, numbers.Number) else raw
            try:
                forms = cache[(name, plain, type(raw), raw)]
            except (KeyError, TypeError):
                rewritten = get_canonical_path(raw) if isinstance(raw, (str, os.PathLike)) and raw else None
                is_path = name in self.path_fields and isinstance(plain, str) and plain \
                    and (len(names) > 1 or len(elements) == 1)
                if is_path:
                    candidates = [(plain, False), (rewritten, False), (as_given, False),
                                  (os.path.join(options.project_root, plain), False)]
                else:
                    candidates = [(plain, False), (as_given, False),
                                  (rewritten, True) if isinstance(raw, str) else (None, False)]
                forms, seen = [], set()
                for form, unsure in candidates:
                    if form is not None and repr(form) not in seen:
                        seen.add(repr(form))
                        forms.append((form, (position, raw) if unsure else None))
                try:
                    cache[(name, plain, type(raw), raw)] = forms
                except TypeError:  # unhashable value
                    pass
            field_forms.append(forms)
        if all(len(forms) == 1 for forms in field_forms):
            return
        primary = indices_to_internal_loc(index)
        for combination in itertools.product(*field_forms):
            loc = str(tuple(form for form, _ in combination))
            if loc != primary:
                yield loc, [unsure for _, unsure in combination if unsure is not None]

    def _is_row_of(self, store: ParquetStore, loc: str, unsure: list) -> bool:
        """True if the stored row `loc` is the one of the requested values of the fields listed in `unsure` (see
        _legacy_locs): the old versions of enb identified them because they are existing (or absolute) paths, or the
        row has stored exactly that value."""
        names = self.indices
        for position, raw in unsure:
            if os.path.isabs(raw) or os.path.exists(raw):
                continue
            if position >= len(names) or names[position] not in store.columns:
                return False
            if store.read_rows([loc], [names[position]], as_python=True)[names[position]].iloc[0] != raw:
                return False
        return True

    def _stored_locs(self, indices: Sequence, store: ParquetStore | None = None) -> list[str]:
        """The loc of each index: the one under which its row is stored (which may be one of those used by previous
        versions of enb, so that those results are not computed again), or the one that a new row gets."""
        locs = [indices_to_internal_loc(index) for index in indices]
        store = store if store is not None else self._get_store()
        if store is None:
            return locs
        stored = store.key_positions()
        missing = [n for n, loc in enumerate(locs) if loc not in stored]
        if not missing or not stored:
            return locs
        claimed = set(locs)  # one stored row is never given to two indices
        raw_keys = self.__dict__.get("_raw_keys", {})
        cache = {}
        for n in missing:
            index = indices[n]
            raw_index = raw_keys.get(index, index) if raw_keys else index
            for loc, unsure in self._legacy_locs(index, raw_index, cache):
                if loc in stored and loc not in claimed and self._is_row_of(store, loc, unsure):
                    claimed.add(loc)
                    locs[n] = loc
                    self.__dict__.setdefault("_resolved_locs", {})[index] = loc
                    break
        return locs

    def _loc_of(self, index: object) -> str:
        """The loc of one index, after _stored_locs has been called for it."""
        resolved = self.__dict__.get("_resolved_locs")
        if resolved and index in resolved:
            return resolved[index]
        return indices_to_internal_loc(index)

    def _sample_of(self, index: object) -> object:
        """What the column functions receive as `sample` for a row index: the value itself if the table has one key
        field, else a :class:`Sample`."""
        names = self.indices
        if len(names) > 1 and isinstance(index, (tuple, list)) and len(index) == len(names):
            return Sample(index, names)
        return index

    def _stored_keys(self, df: pd.DataFrame) -> list:
        """The key values of the rows of a DataFrame indexed by loc, as loaded from the persistence."""
        names = self.indices
        positions = [i for i, name in enumerate(names) if name in self.path_fields]
        cache = {}
        keys = []
        for loc, *values in zip(df.index, *[df[name].tolist() for name in names]):
            if str(tuple(values)) != loc:
                # The columns do not hold the key as it is (e.g., tuples are stored as text): read it from the loc
                try:
                    parsed = ast.literal_eval(loc)
                    assert isinstance(parsed, tuple)
                except (ValueError, SyntaxError, TypeError, AssertionError):
                    parsed = None
                if parsed is not None and len(names) == 1 and len(parsed) != 1:
                    values = [parsed]
                elif parsed is not None and len(parsed) == len(names):
                    values = [v if isinstance(v, str) and isinstance(p, str) else p for v, p in zip(values, parsed)]
            for position in positions:
                value = values[position]
                if isinstance(value, str):
                    if value not in cache:
                        cache[value] = get_canonical_key_path(value)
                    values[position] = cache[value]
            keys.append(values[0] if len(names) == 1 else tuple(values))
        return keys

    def _with_key_index(self, df: pd.DataFrame, keys: list) -> pd.DataFrame:
        """df (indexed by loc) indexed by the key values `keys` (one per row): a flat index for one key field,
        a MultiIndex with unnamed levels for several (unnamed, so that the key columns are never ambiguous)."""
        names = self.indices
        df = df.copy(deep=False)
        if len(names) == 1:
            keys = [_plain_key_value(k[0] if isinstance(k, tuple) and len(k) == 1 else k) for k in keys]
            columns = [keys]
            df.index = pd.Index(keys, tupleize_cols=False, dtype=None if keys else object)
        else:
            keys = [tuple(_plain_key_value(v) for v in _key_elements(k)) for k in keys]
            if all(len(k) == len(names) for k in keys):
                columns = [list(c) for c in zip(*keys)] if keys else [[] for _ in names]
                df.index = pd.MultiIndex.from_arrays(columns, names=[None] * len(names))
            else:
                columns = []
                df.index = pd.Index(keys, tupleize_cols=False)
        # The key columns hold the same values as the index (rows of old versions may have stored another spelling)
        for name, values in zip(names, columns):
            if name in df.columns and all(isinstance(v, (str, tuple)) for v in values) \
                    and df[name].tolist() != values:
                df[name] = pd.Series(values, index=df.index, dtype=object)
        return df

    def _wants_cohort_column(self) -> bool:
        """True if the table gets the automatic `cohort` column: its dataset (or the dataset of its cohort) was created
        with named cohorts, and the table does not define a column with that name itself."""
        return bool(getattr(self.dataset, "has_cohorts", False)) \
            and hasattr(self.dataset, "cohort_names") and COHORT_COLUMN not in self.column_to_properties

    def _expected_cohorts(self, target_indices: Iterable) -> list[str] | None:
        """The current cohort of each of the target indices (a list), or None if the table has no automatic cohort
        column. The cohorts are read once per outermost call of get_df (or fill)."""
        if not self.__dict__.get("_auto_cohort_column"):
            return None
        names = self.__dict__.get("_cohort_cache")
        if names is None:
            names = self.dataset.cohort_names()
            if _persistence_scope_depths.get(id(self)):
                self.__dict__["_cohort_cache"] = names
        expected = []
        for index in target_indices:
            path = _index_path(index)
            name = names.get(path)
            if name is None and isinstance(path, str) and os.path.isabs(path):
                name = names.get(get_canonical_path(path))
            expected.append(NO_COHORT if name is None else name)
        return expected

    @staticmethod
    def _stale_cohort_locs(stored: pd.Series, locs: list[str], expected: list[str]) -> pd.Index:
        """The locs of `stored` (a Series of stored cohorts indexed by loc) whose value is not the expected one
        (`expected` is aligned with `locs`); empty cells are not stale (they are computed anyway)."""
        wanted = pd.Series(expected, index=locs)
        wanted = wanted[~wanted.index.duplicated()].reindex(stored.index)
        return stored.index[(stored.notna() & (stored != wanted)).to_numpy()]

    # Methods related to defining columns and retrieving them afterwards

    @classmethod
    def column_function(cls, *column_properties, **kwargs) -> Callable[[F], F]:
        """Decorator for functions that produce values for column_name when
        given the current index and current column values.

        Decorated functions are expected to have signature (atable, index,
        row), where atable is an ATable instance, index is a tuple of index
        values (corresponding to self.index), and row is a dict-like instance
        to be filled in by f.

        Columns are sorted by the order in which they are defined, i.e., when
        a function is decorated for the corresponding column.
        Redefinitions are not allowed.

        A variable _column is added to the decorated function's scope, e.g.,
        to assign values to the intended column of the row object.

        :param column_properties: a list of one or more of the following types of elements:

          * a string with the column's name to be used in the table.
            A new |ColumnProperties| instance
            is then created, passing `**kwargs` to the initializer.

          * a ColumnProperties instance. In this case `**kwargs` is ignored.
        """

        def decorator_wrapper(fun: F) -> F:
            for properties in ATable.normalize_column_function_arguments(
                    column_property_list=column_properties, fun=fun, **kwargs):
                ATable.add_column_function(
                    target_class=cls, fun=fun, column_properties=properties)
            return fun

        return decorator_wrapper

    @classmethod
    def redefines_column(cls, fun: F) -> F:
        """Decorator to be applied on overwriting methods that are meant to fill
        the same columns as the base class' homonym method.
        """
        # pylint: disable=protected-access
        fun._redefines_column = True
        return fun

    @staticmethod
    def add_column_function(target_class: type[ATable] | ATable, fun: Callable,
                            column_properties: ColumnProperties) -> Callable:
        """Main entry point for column definition in |ATable| subclasses.

        Methods decorated with |column_function|, or with a name beginning
        with `column_` are automatically "registered" using this function. It
        can be invoked directly to add columns manually, although it is not
        recommended in most scenarios.

        :param target_class: the |ATable| subclass to which a new column
          is to be added.
        :param column_properties: a |ColumnProperties| instance describing
          the column to be created. This list may also contain strings,
          which are interpreted as column names, creating the corresponding
          columns.
        :param fun: column-setting function. It must have a signature
          compatible with a call `(self, index, row)`, where `index` is the
          row's index and `row` is a dict-like object where the new column is
          to be stored. Previously set columns can also be read from `row`.
          When a column-setting method is decorated, fun is automatically set
          so that the decorated method is called, but it is not guaranteed that
          fun is the decorated method.
        """
        if isinstance(target_class, type) \
                and not issubclass(target_class, ATable) \
                and not isinstance(target_class, ATable):
            raise SyntaxError(
                "Column definition is only supported for classes that inherit from ATable, "
                f"but {target_class} was found.")
        if not isinstance(column_properties, ColumnProperties):
            raise SyntaxError(
                "Only subclasses of ColumnProperties are allowed "
                "for the column_properties argument "
                f"(found type {type(column_properties)} -- {column_properties})")

        # Effectively register the column function into the class
        fun_wrapper = target_class.build_column_function_wrapper(
            fun=fun, column_properties=column_properties)
        column_properties.fun = fun_wrapper
        target_class.column_to_properties[
            column_properties.name] = column_properties

        return fun_wrapper

    @staticmethod
    def normalize_column_function_arguments(column_property_list: Iterable, fun: Callable,
                                            **kwargs) -> list[ColumnProperties]:
        """Helper method to verify and normalize the `column_property_list`
        varargs passed to add_column_function.
        Each element of that list is passed as the `column_properties`
        argument to this function.

        - If the element is a string, it is interpreted as a column name,
          and a new ColumnProperties object is is created with that name and
          the `fun` argument to this function. The kwargs argument is passed to
          that initializer.

        - If the element is a |ColumnProperties| instance,
          it is returned without modification.
          The kwargs argument is ignored in this case.

        - Otherwise, a SyntaxError is raised.

        :param column_property_list: one of the elements of the
          `*column_property_list` parameter to add_column_function.
        :param fun:
          the function being decorated.
        :return: a nonempty list of valid ColumnProperties instances
        """
        normalized_cp_list = []
        for column_properties in column_property_list:
            if isinstance(column_properties, str):
                normalized_cp_list.append(
                    ColumnProperties(name=column_properties, fun=fun, **kwargs))
            elif isinstance(column_properties, ColumnProperties):
                normalized_cp_list.append(column_properties)
            elif isinstance(column_properties, collections.abc.Iterable):
                normalized_cp_list.extend(
                    ATable.normalize_column_function_arguments(
                        column_property_list=column_properties, fun=fun))
            else:
                raise SyntaxError(
                    "Invalid arguments passed to add_column_function: "
                    f"{column_properties} "
                    f"(type {type(column_properties)}), {fun}, {kwargs} ")

        return normalized_cp_list

    @classmethod
    def build_column_function_wrapper(cls, fun: Callable, column_properties: ColumnProperties) -> Callable:
        """Build the wrapper function applied to all column-setting functions given
        a column properties instance.

        |ATable|'s implementation of `build_column_function_wrapper` adds two variables
        to the column-setting function's scope: `_column_name` and `_column_properties`,
        in addition to verifying the column-setting function's signature.

        Notwithstanding, this behavior can be altered in |ATable| subclasses,
        affecting only the wrappers for that class' column-setting functions.

        :param fun: function to be called by the wrapper.
        :param column_properties: |ColumnProperties| instance with properties associated
          to the column.
        :return: a function that wraps fun adding `_column_name`
          and `_column_properties` to its scope.
        """
        # Match fun's signature with the expected one (self, index, row).
        # Variable names are not checked.
        fun_spec = inspect.getfullargspec(fun)
        if len(fun_spec.args) != 3 and fun_spec.varargs is None and fun_spec.varkw is None:
            raise SyntaxError(
                f"Trying to add a column-setting method {fun} to {cls.__name__}, "
                f"but an invalid signature was found. "
                f"Column-setting methods should have a (self, index, row) signature. "
                f"Instead, the following signature was provided: {fun_spec}.")

        # Create a wrapper that adds some temporary globals
        @functools.wraps(fun)
        def column_function_wrapper(self, index, row) -> None:
            # The _column_name and _column_properties globals are
            # defined to help define more concise column functions.
            if isinstance(fun, functools.partial):
                global_variables = fun.func.__globals__
            else:
                global_variables = fun.__globals__
            # Only these two names are restored afterwards: other globals (re)bound by fun are kept
            missing = object()
            old_values = {k: global_variables.get(k, missing)
                          for k in ("_column_name", "_column_properties")}
            global_variables.update(_column_name=column_properties.name,
                                    _column_properties=column_properties)

            # The current working dir is updated for remote processes
            # in the head or the remote nodes
            try:
                enb.parallel._ray.chdir_project_root()
                returned_value = fun(self, index, row)
                if returned_value is not None:
                    row[column_properties.name] = returned_value
            finally:
                for k, v in old_values.items():
                    if v is missing:
                        global_variables.pop(k, None)
                    else:
                        global_variables[k] = v

        try:
            # pylint: disable=protected-access
            column_function_wrapper._redefines_column = fun._redefines_column
        except AttributeError:
            pass

        return column_function_wrapper

    @property
    def indices(self) -> list[str]:
        """If `self.index` is a string, it returns a list with that string as its only element. 
        If `self.index` is a list, it returns a copy of `self.index`.
        """
        return unpack_index_value(self.index)

    @property
    def indices_and_columns(self) -> list[str]:
        """
        :return: a list of all defined columns, i.e., those for which a function has been defined.
        """
        return self.indices + list(
            k for k in self.column_to_properties.keys()
            if k not in itertools.chain(self.indices, self.ignored_columns))

    # Methods to generate a DataFrame instance with the requested data
    @with_persistence_scope
    def get_df(self, target_indices: Iterable | None = None, fill: bool | None = None,
               overwrite: bool | int | None = None, chunk_size: int | None = None,
               progress_tracker: TableProgress | Literal[False] | None = None,
               all: bool = False) -> pd.DataFrame:
        """Core method for all |ATable| subclasses to obtain the table's content.
        The following principles guide the way `get_df` works:

        - This method returns a |DataFrame| containing one row per element in
          `target_indices`, indexed by the key values themselves (a MultiIndex with
          unnamed levels if the table has several key fields, so that e.g.
          `df.loc["x"]` or `df.loc[("data/a.raw", "task name")]` work; the values of
          the path fields are relative to the project root, see
          :attr:`path_fields`), and as many columns as there are defined in
          self.column_to_properties. If `target_indices` is None, all files in
          enb.config.options.base_dataset_dir are used (after filtering by
          self.dataset_files_extension) by default.

        - Any persistence data already present is loaded, and only new
          indices or columns are added. This way, each column-setting function
          needs to be called only once per index for any given |ATable| subclass.

        - Results are returned only for `target_indices`, even if you
          previously computed other rows. Thus, only not-already-present
          indices and new columns require actual computation. Any new result
          produced by this call is appended to the already existing persistence
          data.

        - Rows computed in a previous call to this `get_df` are not deleted
          from persistent data storage, even if `target_indices` contains fewer
          or different indices than in previous calls.

        - Beware that if you remove a column definition from this |ATable|
          subclass and run `get_df`, that column will be removed from
          persistent storage. If you add a new column, that value will be
          computed for all rows in `target_indices`,

        - You can safely select new and/or different `target_indices`. New data
          are stored, and existent rows are not removed. If you add new column
          definitions, those are computed for `target_indices` only. If there
          are other previously existing rows, they are flagged as incomplete,
          and those new columns will be computed only when those rows' indices
          are included in `target_indices`.

        Recall that table cell values are restricted to be
        numeric, string, boolean or non-scalar, i.e., list, tuple or dict.

        :param target_indices: list of indices that are to be contained in
          the table, or None to infer automatically from the dataset.
        :param fill: If True or False, it determines whether values are
          computed for the selected indices. If None, values are only computed
          if enb.config.options.no_new_results is False.
        :param overwrite: values selected for filling are computed even if
          they are present in permanent storage. Otherwise, existing values are
          skipped from the computation.
        :param chunk_size: deprecated, see `enb.config.options.save_period`. A chunk is the unit of
          task computation and checkpointing: results are made persistent every time a chunk is completed.
          If None (default) and options.chunk_size is None, the chunk size is adaptive, so that
          results are saved about every options.save_period seconds. If chunk_size (or, when it is None,
          options.chunk_size) is a positive integer, the list of target indices is split in chunks of at most
          that many rows, and a message about the deprecation is logged once. Setting chunk_size to -1
          requests a single chunk with all the rows, without
          displaying "Starting chunk 1/1..." (useful if the chunk partitioning
          is performed outside, i.e., by an Experiment class).
        :param progress_tracker: if not None, the :class:`enb._console.reporting.TableProgress` where the progress of an upper
          level is being reported.
        :param all: if True, the complete persisted table is returned as stored (in the stored order):
          the dataset is not scanned, nothing is computed and no rows are selected. Then `target_indices`
          must be None and `fill` must be explicitly False, i.e., `get_df(fill=False, all=True)` is the only
          accepted form (ValueError otherwise). If False (default), the behavior
          is the one described above.
        :return: a DataFrame instance containing the requested data
        :raises: CorruptedTableError, ColumnFailedError, when an error is
          encountered processing the data.
        """
        if all:
            if target_indices is not None:
                raise ValueError(f"{self.__class__.__name__}.get_df(all=True) does not accept target_indices.")
            if fill is not False:
                raise ValueError(f"{self.__class__.__name__}.get_df(all=True) requires an explicit fill=False.")
            self._was_get_df_called = True
            loaded_df = self._load_rows(target_locs=None)
            return self._with_key_index(loaded_df, self._stored_keys(loaded_df))

        if target_indices is not None:
            target_indices = self._canonicalize_indices(target_indices)
            if len(target_indices) != len(set(target_indices)):
                raise ValueError(f"{self.__class__.__name__}.get_df() "
                                 f"invoked with duplicated parameters.")

        # Avoid sending a false warning of not having invoked self.get_df
        self._was_get_df_called = True

        # pylint: disable=too-many-arguments
        # Parallelization with ray is only used if it is enabled at this point,
        # i.e., if ray is installed, the current platform is supported, and
        # a cluster configuration file was found. Otherwise, the multiprocessing
        # library is employed. See the parallel_decorator and enb.parallel._ray
        # modules for more information.
        enb.parallel.init()

        # All columns are computed, except the ignored ones (neither computed nor stored)
        target_columns = [c for c in self.column_to_properties.keys()
                          if c not in self.ignored_columns]

        overwrite = overwrite if overwrite is not None else options.force
        fill = fill if fill is not None else not options.no_new_results

        # Use the provided target indices or discover automatically from the dataset folder
        if target_indices is None:
            target_indices = self._canonicalize_indices(self.get_all_input_indices(ext=self.dataset_files_extension))

        if not target_indices:
            enb.logger.error(f"No target indices (data samples) "
                             f"could be found at base_dataset_dir={repr(options.base_dataset_dir)}. "
                             f"Please double check that:\n"
                             f"(a) the base_dataset_dir={repr(options.base_dataset_dir)} variable "
                             f"is correctly set, and contains the expected samples;\n"
                             f"(b) you are passing the right value to the "
                             f"`target_indices` argument of get_df() if not using the default;\n"
                             f"(c) the experiment class you are using has the intended "
                             f"`dataset_files_extension` attribute set. It is currently "
                             f"{repr(self.dataset_files_extension)}. If empty, all files under "
                             f"the dataset folder should be obtained by default. Please visit "
                             f"https://miguelinux314.github.io/experiment-notebook/data_curation.html for additional"
                             f"information")
            raise ValueError(f"No target indices could be found at base_dataset_dir={repr(options.base_dataset_dir)}. ")

        # Split the work into one or more chunks, which are completed before
        # moving on to the next one. A chunk is the unit of computation and checkpointing.
        # The progress tracker is None for calls made by the user (as opposed to those of Experiment).
        negative_chunk_size = chunk_size is not None and chunk_size < 0
        fixed_size, adaptive = resolve_chunking(chunk_size, warn=progress_tracker is None)
        chunk_count = 0

        # Split in chunks and add/update the persistent storage
        df = None
        complete_table_loaded = False

        def load_complete_table(tracker: TableProgress | Literal[False] | None) -> pd.DataFrame:
            """Return the df of all the target rows, showing in the progress of `tracker` that it is being loaded."""
            with _progress_activity(tracker, enb._console.reporting.Status.LOADING,
                                    f"{len(target_indices)} rows from persistence"):
                return self.get_df_one_chunk(
                    target_indices=target_indices,
                    target_columns=target_columns,
                    fill_needed=fill or overwrite,
                    overwrite=False,
                    run_sanity_checks=enb.config.options.force_sanity_checks,
                    progress_tracker=False)

        if fill or overwrite:
            chunk_iterator = iter_chunks(target_indices, fixed_size, adaptive)
            nothing_to_compute = False
            if not overwrite:
                with _progress_activity(progress_tracker, enb._console.reporting.Status.LOADING,
                                        f"{len(target_indices)} rows from persistence"):
                    nothing_to_compute = self._nothing_to_compute(target_indices, target_columns)
            if nothing_to_compute:
                # Everything is stored and complete: no need to go through the chunks one by one
                enb.logger.debug(f"[{self.__class__.__name__}:get_df] All {len(target_indices)} rows are stored.")
                chunk_iterator = iter(())
                if progress_tracker:
                    progress_tracker.update_chunk_stored_rows(len(target_indices))
            own_progress = None
            if progress_tracker is None:
                tracker_chunk_size = None if adaptive else (
                    fixed_size if fixed_size is not None else len(target_indices))
                own_progress = enb._console.reporting.create_progress(self, len(target_indices), tracker_chunk_size)
            if own_progress is not None:
                with own_progress as tracker:
                    if nothing_to_compute:
                        tracker.update_chunk_stored_rows(len(target_indices))
                    for chunk in chunk_iterator:
                        chunk_count += 1
                        df = self.get_df_one_chunk(
                            target_indices=chunk, target_columns=target_columns,
                            fill_needed=True,
                            overwrite=overwrite,
                            run_sanity_checks=False,
                            progress_tracker=tracker)
                        tracker.complete_chunk(rows=len(chunk))
                    # Loaded before the progress box is closed, so that it tells what is going on
                    if not self._fill_only and (chunk_count > 1 or df is None):
                        df = load_complete_table(tracker)
                        complete_table_loaded = True
            else:
                rows_before = 0
                for chunk in chunk_iterator:
                    chunk_count += 1
                    if not negative_chunk_size:
                        enb.logger.debug(
                            f"[{self.__class__.__name__}:get_df] Starting chunk "
                            f"{chunk_count} ({len(chunk)} rows, "
                            f"{100 * rows_before / len(target_indices):.1f}"
                            f"-{100 * (rows_before + len(chunk)) / len(target_indices):.1f}% "
                            f"of {len(target_indices)} total rows) "
                            f"@ {datetime.datetime.now()}")
                    rows_before += len(chunk)

                    df = self.get_df_one_chunk(
                        target_indices=chunk, target_columns=target_columns,
                        fill_needed=True,
                        overwrite=overwrite,
                        run_sanity_checks=False,
                        progress_tracker=progress_tracker or False)

        if self._fill_only:
            return None  # type: ignore[return-value]  # only fill() gets this, and it returns nothing

        # Get the target df again
        if not complete_table_loaded and (chunk_count > 1 or df is None):
            df = load_complete_table(progress_tracker)

        if fill or overwrite:
            assert len(df) == len(target_indices), (
                len(df), len(target_indices), target_indices, df)
            enb.logger.debug(
                f"[{self.__class__.__name__}:get_df] "
                f"Retrieved filled dataframe with {len(df)} rows.")
        else:
            enb.logger.debug(
                f"[{self.__class__.__name__}:get_df] "
                f"Retrieved unfilled dataframe with {len(df)} rows.")

        key_of_loc = dict(zip(self._stored_locs(target_indices), target_indices))
        return self._with_key_index(df, [key_of_loc[loc] for loc in df.index])

    @with_persistence_scope
    def fill(self, target_indices: Iterable | None = None, overwrite: bool | int | None = None,
             chunk_size: int | None = None) -> None:
        """Compute and store, chunk by chunk, the values of the target rows that are not yet in the
        persistence (all of them if overwrite is True), exactly as :meth:`get_df` of this class does (so that,
        e.g., the files of the dataset are found in the same way), but without loading the complete table
        from the persistence afterwards. Nothing is returned: use this method when only the persistence is
        needed.

        :param target_indices: see :meth:`get_df`.
        :param overwrite: see :meth:`get_df`.
        :param chunk_size: see :meth:`get_df`.
        """
        arguments = dict(target_indices=target_indices, fill=True, overwrite=overwrite)
        if chunk_size is not None:
            arguments["chunk_size"] = chunk_size
        self._fill_only = True
        try:
            self.get_df(**arguments)
        finally:
            self._fill_only = False

    def get_all_input_indices(self, ext: str | None = None, base_dataset_dir: str | None = None) -> list:
        """Get a list of all input indices (recursively) contained in base_dataset_dir.
        By default, the global function enb.tables.table.get_all_input_files is called.
        """
        # pylint: disable=no-self-use
        return get_all_input_files(ext=ext, base_dataset_dir=base_dataset_dir)

    def get_df_one_chunk(self, target_indices: Sequence, target_columns: list[str], fill_needed: bool | int | None,
                         overwrite: bool | int | None, run_sanity_checks: bool,
                         progress_tracker: TableProgress | Literal[False] | None = None) -> pd.DataFrame:
        """Internal implementation of the :meth:`get_df` functionality,
        to be applied to a single chunk of indices. It is essentially a
        self-contained call to meth:`enb.tables.table.ATable.get_df` as described
        in its documentation, where data are stored in memory until all
        computations are done, and then the persistent storage is updated if
        needed.

        :param target_indices: list of indices for this chunk
        :param target_columns: list of column names to be filled in this call
        :param fill_needed: if False, results are not computed (they default to None).
          Instead, data are only extracted from persistent storage.
        :param overwrite: values selected for filling are computed even if they are present
          in permanent storage. Otherwise, existing values are skipped from the computation.
        :param run_sanity_checks: if True, sanity checks are performed on the data
        :param progress_tracker: the TableProgress where progress is reported
          of this call, or None if None is being used, or False if no progress tracker is
          to be employed.

        :return: a DataFrame instance containing the requested data
        :raises ColumnFailedError: an error was encountered while computing the data.
        """
        # pylint: disable=too-many-arguments,too-many-locals
        # Target index values are marshalled into unique strings,
        # which are the actual index used in the dataframe.
        target_locs = self._stored_locs(target_indices)

        # Load the stored rows of the target locs from the persistence (or get an empty dataframe).
        # Either way, all columns in self.indices_and_columns are defined in loaded_table, but
        # the columns that were missing in the persistence can be retrieved.
        missing_column_list = []
        loading_activity = progress_tracker.activity("loading", f"{len(target_locs)} rows from persistence") \
            if progress_tracker else contextlib.nullcontext()
        if run_sanity_checks:
            with loading_activity:
                loaded_table = self._load_rows(target_locs=None, run_sanity_checks=True,
                                               missing_column_list=missing_column_list, keep_nan_cells=True)
            loaded_table = _select_loaded_rows(loaded_table=loaded_table, target_locs=target_locs,
                                               private_index_column=self.private_index_column)
        else:
            with loading_activity:
                loaded_table = self._load_rows(target_locs=target_locs, missing_column_list=missing_column_list,
                                               keep_nan_cells=True)

        # If the data is already available for all target indices,
        # there is no need to run the computations for those rows.
        # loaded_table only has the target rows that exist in the persistence (inner join, in the order of
        # target_locs). Its length may be smaller than the requested index length, meaning
        # that some rows would still need to be computed.
        target_df = loaded_table

        # The cohorts of the dataset may have been redefined since the rows were stored: the stored cohorts that are
        # not the current ones are emptied, so that only that column is computed again for those rows
        expected_cohorts = self._expected_cohorts(target_indices)
        if expected_cohorts is not None and COHORT_COLUMN in target_df.columns and len(target_df):
            stale = self._stale_cohort_locs(target_df[COHORT_COLUMN], target_locs, expected_cohorts)
            if len(stale):
                loaded_table = target_df = target_df.copy()
                if fill_needed or overwrite:
                    target_df.loc[stale, COHORT_COLUMN] = None
                else:  # nothing is computed: the rows still show the current cohort
                    current = pd.Series(expected_cohorts, index=target_locs)
                    target_df.loc[stale, COHORT_COLUMN] = current[~current.index.duplicated()][stale].to_numpy()

        assert len(target_df) <= len(target_locs), \
            (f"Error: Duplicated target indices? "
             f"|target_df| = {len(target_df)}, |target_locs| = {len(target_locs)}")

        # Find the rows that have a null value in any of the requested columns.
        # All locs in target_df are in target_locs (inner join above).
        null_locs = set(target_df[self._rows_with_missing_values(target_df, target_columns)].index)

        # The df needs filling if is missing any row or column, or overwrite is forced
        fill_needed = fill_needed and (
                (len(target_df) < len(target_indices))
                or len(missing_column_list) > 0
                or len(null_locs) > 0)

        computed_count = 0  # rows of this chunk that are computed; the rest are stored
        if fill_needed or overwrite:
            # With overwrite, all target rows are computed again, not only the incomplete ones
            indices_to_compute = list(target_indices) if overwrite \
                else self._in_target_order(target_indices, target_locs,
                                           null_locs.union(loc for loc in target_locs if loc not in target_df.index))
            computed_count = len(indices_to_compute)
        if progress_tracker:
            progress_tracker.update_chunk_stored_rows(len(target_indices) - computed_count)

        if fill_needed or overwrite:
            stored_locs = set(target_df.index)  # rows that are in persistence: storing them again replaces them
            saved_locs = set()  # rows already stored while the others were computed

            def store_partial(partial_df: pd.DataFrame) -> None:
                self._checkpoint(computed_df=partial_df, stored_locs=stored_locs)
                saved_locs.update(partial_df.index)
                stored_locs.update(partial_df.index)

            # Process only row with columns that need an update, and rows that did not exist.
            if self.csv_support_path:
                self._store_partial = store_partial  # read by compute_target_rows
            if expected_cohorts is not None:  # sent to the workers with the table (only the cohorts of this chunk)
                self._cohort_chunk_names = {_index_path(i): c for i, c in zip(target_indices, expected_cohorts)}
            try:
                computed_df = self.compute_target_rows(
                    # By passing target_df instead of loaded_table,
                    # there is less memory (and possibly network traffic) footprint.
                    loaded_df=loaded_table,
                    target_df=target_df,
                    target_indices=indices_to_compute,
                    target_columns=target_columns,
                    overwrite=overwrite,
                    progress_tracker=progress_tracker)
            finally:
                self.__dict__.pop("_cohort_chunk_names", None)
            self.__dict__.pop("_store_partial", None)  # for subclasses that compute the rows their own way

            # Insert or update rows
            target_df = pd.concat([df for df in (target_df, computed_df) if not df.empty])
            target_df = target_df[~target_df.index.duplicated(keep="last")]
            assert len(target_df) == len(target_indices), (
                len(target_df), len(target_indices), target_indices, target_df)

            # Not all columns might have been requested
            if self.ignored_columns:
                target_df = target_df[[c for c in loaded_table.columns
                                       if c not in self.ignored_columns]]

            # The new df is available. Store the new and updated rows (those not stored yet) into persistence (one
            # atomic checkpoint)
            if saved_locs:
                computed_df = computed_df[~computed_df.index.isin(list(saved_locs))]
            if self.csv_support_path and not (saved_locs and computed_df.empty):
                if progress_tracker:
                    with progress_tracker.activity("saving", f"{len(computed_df)} rows to persistence"):
                        self._checkpoint(computed_df=computed_df, stored_locs=stored_locs)
                else:
                    self._checkpoint(computed_df=computed_df, stored_locs=stored_locs)

        if progress_tracker:
            progress_tracker.update_chunk_completed_rows(computed_count)

        return self._nan_columns_to_float(target_df)

    def load_saved_df(self, csv_support_path: str | None = None, run_sanity_checks: bool = True,
                      missing_column_list: list[str] | None = None) -> pd.DataFrame:
        """Load the df stored in permanent support (if any) and return it.
        If not present, an empty dataset is returned instead.

        :param csv_support_path: if not None, the persistence of that path is loaded instead
          of this table's persistence.
        :param run_sanity_checks: if True, data are verified to detect corruption.
          This may increase computation time, but provides an extra layer
          of data reliability.
        :param missing_column_list: if not None, it must be a list-like object that will be emptied
          and then set of columns that are missing in the persistence with respect to this table's column definition.

        :return: the loaded table_df, which may be empty, indexed by the key values like the result of get_df
        :raise CorruptedTableError: if run_run_sanity_checks is True and
          a problem is detected.
        """
        loaded_df = self._load_rows(target_locs=None, csv_support_path=csv_support_path,
                                    run_sanity_checks=run_sanity_checks, missing_column_list=missing_column_list)
        return self._with_key_index(loaded_df, self._stored_keys(loaded_df))

    def _load_rows(self, target_locs: list[str] | None, csv_support_path: str | None = None,
                   run_sanity_checks: bool = False, missing_column_list: list[str] | None = None,
                   keep_nan_cells: bool = False) -> pd.DataFrame:
        """Return the DataFrame of load_saved_df with only the stored rows of target_locs (in that order),
        or with all the rows if target_locs is None. Only the blocks that contain those rows are read.

        :param keep_nan_cells: if True, the columns declared with nan_is_valid have object dtype, with None for the
          empty cells and NaN for the stored NaN values (as needed to tell what is missing). If False, they are
          regular float columns."""
        # Each load logs a single message (the progress box shows the "loading" status meanwhile)
        started = time.monotonic()
        csv_support_path = csv_support_path if csv_support_path is not None else self.csv_support_path
        store = self._get_store(csv_support_path)
        raw_df = None
        if store is not None:
            columns = self._persistent_columns()
            nan_columns = self._nan_columns(columns)
            raw_df = store.read_all(columns, nan_columns=nan_columns) if target_locs is None \
                else store.read_rows(target_locs, columns, nan_columns=nan_columns)
        if raw_df is None:
            enb.logger.debug(f"{self.__class__.__name__} could not find df at {csv_support_path!r}: "
                             "creating empty.")
            loaded_df = pd.DataFrame(columns=self.indices_and_columns + [self.private_index_column])
            for column in self.indices_and_columns:
                loaded_df[column] = None
            loaded_df.set_index(self.private_index_column, drop=True, inplace=True)
            return loaded_df
        loaded_df = self._postprocess_loaded_df(loaded_df=raw_df, stored_columns=store.columns,
                                                persistence_path=store.folder,
                                                run_sanity_checks=run_sanity_checks,
                                                missing_column_list=missing_column_list)
        enb.logger.debug(f"{self.__class__.__name__} loaded df with {len(loaded_df)} rows from {store.folder!r} "
                         f"(took {time.monotonic() - started:.2f}s).")
        return loaded_df if keep_nan_cells else self._nan_columns_to_float(loaded_df)

    def _postprocess_loaded_df(self, loaded_df: pd.DataFrame, stored_columns: Collection[str],
                               persistence_path: str | None, run_sanity_checks: bool,
                               missing_column_list: list[str] | None) -> pd.DataFrame:
        """Turn the DataFrame read from the persistence store into the DataFrame returned by load_saved_df."""
        # Columns defined since the last invocation are initially set to None for all previously existing data.
        missing_columns = [c for c in self.indices_and_columns if c not in stored_columns]
        for column in missing_columns:
            loaded_df[column] = None
        if missing_column_list is not None:
            missing_column_list.clear()
            missing_column_list.extend(sorted(missing_columns))

        if run_sanity_checks:
            with enb.logger.debug_context(
                    "Verifying that no null data is stored in the persistence..."):
                for index_name in self.indices:
                    if loaded_df[index_name].isnull().any():
                        raise CorruptedTableError(
                            atable=self,
                            msg=f"Loaded table from {persistence_path} with empty "
                                f"values for index {index_name} (at least)")

        # Some columns may have been deleted since the first rows
        # were added to persistence. Only defined columns are selected here,
        # so that (a) no bogus data is passed to the user (b) the columns
        # whose definition is removed can be removed from persistence
        # when the df is written into persistence.
        loaded_df = loaded_df[self.indices_and_columns]
        for column, properties in self.column_to_properties.items():
            if column in self.ignored_columns or column in missing_columns \
                    or enb.tables._encoding.special_kind(properties) is None:
                continue
            # Empty cells (NaN) are kept as they are, so that they are
            # computed when needed (e.g., rows not in target_indices when the column was added)
            loaded_df[column] = enb.tables._encoding.decode_special_column(
                loaded_df[column], column, properties)

        loaded_df.index.name = self.private_index_column

        if run_sanity_checks:
            with enb.logger.debug_context("Verifying index unity"):
                try:
                    check_unique_indices(loaded_df)
                except CorruptedTableError as ex:
                    raise CorruptedTableError(
                        atable=self,
                        msg=f"Error loading table from {persistence_path}: {ex.msg}") from ex

        return loaded_df

    @staticmethod
    def _in_target_order(target_indices: Iterable, target_locs: list[str], needed_locs: Collection[str]) -> list:
        """Return the indices whose loc is needed, in the order in which they appear in target_indices, so that the
        order of dispatch (e.g., all rows of a file together) does not depend on what is already stored."""
        return [index for index, loc in zip(target_indices, target_locs) if loc in needed_locs]

    @property
    def input_ram_scale(self) -> float:
        """Deprecated name of :attr:`min_ram_scale`."""
        return self.min_ram_scale

    def row_input_bytes(self, index: object) -> float:
        """Return the size in bytes of the input data that the computation of the row with the given index
        reads, used as a surrogate of the RAM needed by that row (see `ram_fraction` and `min_ram_scale`).

        By default, if the index is a path to an existing file, or a tuple or list whose first element is
        (e.g., (file_path, task_name) in an :class:`enb.experiments.Experiment`), the size of the file that the
        path finally points to (symbolic links are dereferenced) is returned. Relative paths are looked up
        in `options.project_root` first and then in the working dir. Otherwise (no path, a missing file or a
        directory) the result is 0, i.e., the row has no known input size. Override it if the input of a row
        is something else.
        """
        candidate = index[0] if isinstance(index, (tuple, list)) and index else index
        if not isinstance(candidate, (str, os.PathLike)):
            return 0
        # Rows of the same file share a lookup while the weights of a chunk are computed
        cache = self.__dict__.setdefault("_input_size_cache", {})
        candidate = os.fspath(candidate)
        if candidate not in cache:
            size = 0
            for path in (os.path.join(options.project_root, candidate), candidate):
                real_path = os.path.realpath(path)
                if os.path.isfile(real_path):
                    size = os.path.getsize(real_path)
                    break
            cache[candidate] = size
        return cache[candidate]

    def compute_target_rows(self,
                            loaded_df: pd.DataFrame,
                            target_df: pd.DataFrame,
                            target_indices: list,
                            target_columns: list[str],
                            overwrite: bool | int | None,
                            progress_tracker: TableProgress | Literal[False] | None = None) -> pd.DataFrame:
        """Generate and return a |DataFrame| with as many rows as given by
        `target_indices`, with the columns given in `target_columns`, 
        using this table's column-setting functions. 
        
        This method does not interact with persistence files. 

        This method is run when there are one or more known missing values in the
        requested df, e.g., there are:

        - missing columns of existing rows, and/or
        - new rows to be added (i.e., `target_locs` contains at least one index not
          in `loaded_df`).

        The calling function must choose target_indices to be the list of needed indices (not locs).

        Note that this method does not modify `loaded_df`.

        :param loaded_df: the full loaded dataframe read from persistence (or
          created anew). It is used to avoid recomputation of existing columns,
          but it is not modified by this method.

        :param target_df: a dataframe with identical column structure as
          loaded_table, with the subset of loaded_table's rows that match the
          target indices (i.e., inner join)

        :param target_indices: list of indices to be filled

        :param target_columns: list of columns that are to be computed. |enb|
          defaults to calling this function with all columns in the table.

        :param overwrite: if True, all cell values are computed even when storage
          data was present. In that case, the newly computed results replace the old ones.

        :param progress_tracker: if not None, an enb._console.reporting.TableProgress instance
          currently being used to keep track of this ATable's get_df call.

        :return: a |DataFrame| instance with the same column structure as loaded_df
          (i.e., following this class' column defintion). Each row corresponds to
          one element in target_indices, maintaining the same order.

        :raises ColumnFailedError: if any of the column-setting functions crashes
          or fails to set a value to their assigned table cell.

        If :meth:`get_df_one_chunk` set a function to store results (`_store_partial`), it is called every
        `options.save_period` seconds while the rows are computed with a DataFrame (like the one returned) of the rows
        that finished since the previous call.
        """
        # pylint: disable=too-many-arguments
        # Taken now: it must not be part of the table that is serialized for the workers
        store_partial = self.__dict__.pop("_store_partial", None)
        # Get a list of all (column, fun) tuples,
        # where fun is the function that sets column for a given row
        try:
            column_fun_tuples = [(c, self.column_to_properties[c].fun) for c in
                                 target_columns]
            missing_fun_tuples = [fun_tuple for fun_tuple in column_fun_tuples
                                  if fun_tuple[1] is None]
            if missing_fun_tuples:
                enb.logger.debug(f"Wrong target_columns for {self}. "
                                 "It has None associated functions for the following columns:")
                enb.logger.debug("\n\t-".join(
                    cft[0] for cft in column_fun_tuples if cft[1] is None))
                enb.logger.debug("These will be ignored")
                column_fun_tuples = [cft for cft in column_fun_tuples if
                                     cft[1] is not None]
        except KeyError as ex:
            raise ValueError(
                "Invoked with target columns not present in self.column_to_properties. "
                f"target_columns={repr(target_columns)}, "
                f"column_to_properties.keys()="
                f"{repr(list(self.column_to_properties.keys()))}") from ex

        enb.logger.debug(
            f"Filling {len(target_indices)} rows, {len(target_columns)} columns...")

        with _progress_activity(progress_tracker, enb._console.reporting.Status.PREPARING, f"{len(target_indices)} rows"):
            # Start computation of new and updated rows in parallel_decorator
            if _SERIALIZE_ROW_CONTEXT_ONCE:
                # The table and its column functions are serialized once for all rows,
                # instead of once per row (which dominated the run time with cheap columns).
                # Workers still deserialize a fresh copy for every row, as before.
                # Each row receives only its own data from target_df.
                serialized_context = _serialize_row_context(atable_instance=self,
                                                            column_fun_tuples=column_fun_tuples,
                                                            empty_df=target_df.iloc[:0])
                # The context is written once to a temporary file, which each worker reads once,
                # instead of being sent with every row (it may be large, e.g., the dataset table of an Experiment)
                context_path, context_token = _write_row_context_file(serialized_context)
                target_df_positions = {loc: i for i, loc in enumerate(target_df.index)}
                def make_starter(index: object) -> Callable:
                    loc = self._loc_of(index)
                    position = target_df_positions.get(loc)
                    # The row's slice is pickled here with the standard (C) pickler: the local engine would
                    # pickle the DataFrame with dill (pure Python), about 10x slower, for every stored row
                    return lambda: parallel_compute_one_row_serialized.start(
                        serialized_context=serialized_context if context_path is None else None,
                        row_df=pickle.dumps(target_df.iloc[[position]]) if position is not None else None,
                        index=index, loc=loc, overwrite=overwrite,
                        context_path=context_path, context_token=context_token,
                        reuse_context=self.get_reuse_row_context())

                starters = [make_starter(index) for index in target_indices]
            else:
                context_path = None
                def row_scheduling(index):
                    # Rows of dataset entries that some nodes of the cluster may not run (see enb.parallel._cluster)
                    resources = enb.parallel._ray.row_resources(index)
                    return dict(_ray_resources=resources) if resources else {}

                starters = [(lambda index=index: parallel_compute_one_row.start(
                    atable_instance=self,
                    filtered_df=target_df,
                    index=index, loc=self._loc_of(index),
                    column_fun_tuples=column_fun_tuples,
                    overwrite=overwrite, **row_scheduling(index),
                    # The same objects for all the rows: put in the object store once, not once per row
                    _ray_shared=("atable_instance", "filtered_df", "column_fun_tuples"))) for index in target_indices]

            def results_df(results: list) -> pd.DataFrame:
                """The DataFrame of the requested rows and columns, from the results of the rows."""
                df = pd.DataFrame(results, columns=[self.private_index_column] + list(loaded_df.columns))
                df.set_index(self.private_index_column, inplace=True)
                return df

            saver = None
            if store_partial is not None:
                def store_results(results: list) -> None:
                    if results:
                        if progress_tracker:
                            with progress_tracker.activity("saving", f"{len(results)} rows to persistence"):
                                store_partial(results_df(results))
                        else:
                            store_partial(results_df(results))

                saver = _FinishedRowSaver(options.save_period, store_results)

            # Rows are started right away, unless the RAM they use limits how many run at once
            ram_target = self._ram_target_bytes()
            input_sizes, ram_keys = None, None
            if ram_target is not None:
                input_sizes = [self.row_input_bytes(index) for index in target_indices]
                ram_keys = [self.row_ram_key(index) for index in target_indices]
                self.__dict__.pop("_input_size_cache", None)  # not part of the table that workers receive
        if ram_target is None:
            pending_ids = []
            with _progress_activity(progress_tracker, enb._console.reporting.Status.SUBMITTING, f"0/{len(starters)}"):
                for starter in starters:
                    pending_ids.append(starter())
                    if progress_tracker:
                        # Handing a row can take long (e.g., serializing it for ray): show how many are
                        getattr(progress_tracker, "update_status_detail", lambda detail: None)(
                            f"{len(pending_ids)}/{len(starters)}")
        else:
            pending_ids = None

        try:
            # Iterating a progressive getter continues until all rows are obtained
            with enb.logger.debug_context(
                    f"Parallel computation of {len(starters)} "
                    f"rows using {self.__class__.__name__} [CPU limit: {enb.config.options.cpu_limit}]",
                    sep="...\n"):
                if pending_ids is None:
                    enb.logger.debug(f"RAM target: {ram_target / 2 ** 20:.0f} MiB "
                                     f"(ram_fraction={self.ram_fraction}, min_ram_scale={self.min_ram_scale}); "
                                     f"largest input: {max(input_sizes, default=0) / 2 ** 20:.0f} MiB")
                    pending_ids = enb.tables._ram_budget.dispatch_within_budget(
                        starters, input_sizes, ram_target, keys=ram_keys, min_scale=self.min_ram_scale,
                        state=self.__dict__.setdefault("_ram_state", {}),
                        on_completed=(lambda n: progress_tracker.update_chunk_completed_rows(n))
                        if progress_tracker else None,
                        on_running=progress_tracker.update_running_jobs if progress_tracker else None,
                        on_calibration=getattr(progress_tracker, "update_calibration", None) if progress_tracker else None,
                        on_finished=saver.add if saver else None,
                        workers=options.cpu_limit if options.cpu_limit and options.cpu_limit > 0
                        else os.cpu_count())
                progressive_getter = enb.parallel.ProgressiveGetter(
                    id_list=pending_ids,
                    iteration_period=self.progress_report_period,
                    alive_bar=None)
                if progress_tracker:
                    # Shown at once; the loop below only refreshes it once per progress_report_period
                    progress_tracker.update_running_jobs(len(progressive_getter.pending_ids))
                for _ in progressive_getter:
                    if saver:
                        saver.add(progressive_getter.completed_ids)
                    if not progress_tracker:
                        enb.logger.debug(progressive_getter.report())
                    else:
                        progress_tracker.update_chunk_completed_rows(len(progressive_getter.completed_ids))
                        progress_tracker.update_running_jobs(len(progressive_getter.pending_ids))
                if progress_tracker:
                    progress_tracker.update_running_jobs(0)
                    with progress_tracker.activity("collecting", f"{len(pending_ids)} results"):
                        computed_series = enb.parallel.get(pending_ids)
                else:
                    computed_series = enb.parallel.get(pending_ids)
        except KeyboardInterrupt:
            enb.parallel.shutdown_pool()
            raise
        finally:
            enb.parallel._ray.clear_shared_puts()
            if context_path is not None:
                try:
                    os.remove(context_path)
                except OSError:
                    pass

        # Verify that everything went well
        found_exceptions = [e for e in computed_series if
                            isinstance(e, Exception)]
        if found_exceptions:
            raise ColumnFailedError(
                atable=self,
                msg=f"Error setting {len(found_exceptions)}/{len(target_indices)} indices"
                f" with {self.__class__.__name__}",
                exception_list=found_exceptions)

        # Return the dataframe with the requested rows and columns, without attempting to updated
        # the loaded dataframe (that is done by methods calling this one)
        with enb.logger.debug_context(msg="Merging requested rows"):
            target_df = results_df(computed_series)

        return target_df

    def available_ram_bytes(self) -> int:
        """Return the RAM in bytes that new rows can use right now (see :func:`enb.tables._ram_budget.available_ram_bytes`)."""
        return enb.tables._ram_budget.available_ram_bytes()

    def progress_reporters(self, progress: TableProgress) -> list[Reporter]:
        """Return the reporters of the progress of a get_df call of this table (see :mod:`enb._console.reporting`). `progress` is
        the :class:`enb._console.reporting.TableProgress` that they will read. By default, those of
        `enb._console.reporting.Reporters.progress_factories` (the live box of the console, if progress is shown). Override it to add
        or replace reporters for a kind of table."""
        return enb._console.reporting.default_reporters(progress)

    def row_ram_key(self, index: object) -> Hashable:
        """Return the kind of the row with the given index for the estimation of the RAM it needs: rows of the same kind
        are expected to need a similar amount of RAM for inputs of a similar size (see :class:`enb.tables._ram_budget.MemoryModel`).
        By default, all the rows of a table are of the same kind."""
        return self.__class__.__name__

    def _ram_target_bytes(self) -> float | None:
        """Return the bytes that may be in use while the rows are computed, or None if no limit applies
        (`ram_fraction` is 0, or ray is used)."""
        if not self.ram_fraction:
            return None
        if enb.parallel._ray.is_ray_enabled():
            if not enb.tables._ram_budget.ray_note_issued[0]:
                enb.tables._ram_budget.ray_note_issued[0] = True
                enb.logger.verbose("The RAM of the rows is not measured nor limited with ray: only the memory "
                                   "limits of the containers apply.")
            return None
        return enb.tables._ram_budget.MemoryMeter().target(self.ram_fraction)

    def compute_one_row(self, filtered_df: pd.DataFrame, index: object, loc: str,
                        column_fun_tuples: list[tuple[str, Callable]],
                        overwrite: bool | int | None) -> pd.Series | ColumnFailedError:
        """Process a single row of an ATable instance, returning a Series
        object corresponding to that row. If an error is detected,
        an exception is returned instead of a Series. Note that the exception
        is not raised here, but intended to be detected by the
        compute_target_rows(), i.e., the dispatcher function.

        :param filtered_df: |DataFrame| retrieved from persistent storage,
          with index compatible with loc. The loc argument itself needs not be
          present in filtered_df, but is used to avoid recomputing in case
          overwrite is not True and columns had been set.
        :param index: index value or values corresponding to the row to
          be processed.
        :param loc: location compatible with .loc of filtered_df (although it
          might not be present there), and that will be set into the full
          loaded_df also using its .loc accessor.
        :param column_fun_tuples: a list of (column, fun) tuples,
           where fun is to be invoked to fill column
        :param overwrite: if True, existing values are overwritten with
          newly computed data. 
          Otherwise, only missing or None columns are populated (and therefore only their column functions called)

        :return: a `pandas.Series` instance corresponding to this row,
          with a column named as given by self.private_index_column set to the
          `loc` argument passed to this function.
        """
        # pylint: disable=too-many-arguments,too-many-branches,too-many-locals
        try:
            row = filtered_df.loc[loc].copy()
        except KeyError:
            row = pd.Series({k: None for k in self.column_to_properties.keys()})

        sample = self._sample_of(index)
        with enb.logger.debug_context(
                f"Computing {self.__class__.__name__}'s row for index {index}"):
            called_functions = set()
            for column, fun in column_fun_tuples:
                if fun in called_functions:
                    if row[column] is None:
                        raise ValueError(
                            f"{self.__class__.__name__} failed to fill column {column} "
                            f"with a not-None value. " + (
                                "Note that functions starting with column_ should either "
                                "return a value or raise an exception"
                                if fun.__name__.startswith(
                                    MetaTable.automatic_column_function_prefix) else ""))
                    enb.logger.debug(
                        f"Already called function {fun.__name__} "
                        f"<{self.__class__.__name__}>")
                    continue
                if options.selected_columns and column not in options.selected_columns:
                    enb.logger.debug(f"Skipping non-selected column {column}")
                    continue

                if overwrite or column not in row or row[column] is None:
                    skip = False
                elif getattr(self.column_to_properties.get(column), "nan_is_valid", False):
                    # NaN is a computed value, empty cells are None
                    skip = row[column] is not pd.NA
                else:
                    try:
                        skip = not math.isnan(float(row[column]))
                    except (ValueError, TypeError):
                        skip = len(str(row[column])) > 0
                if skip:
                    enb.logger.debug(
                        f"Skipping existing value for column {repr(column)},  "
                        f"index={repr(index)} <{self.__class__.__name__}>")
                    continue

                enb.logger.debug(f"Calculating {repr(column)} for "
                                 f"index={repr(index)}, fun={fun}, "
                                 f"<{self.__class__.__name__}>")
                try:
                    result = fun(self, sample, row)
                    called_functions.add(fun)

                    if row[column] is None:
                        raise ValueError(
                            f"{self.__class__.__name__} failed to fill "
                            f"column {repr(column)}, index {repr(index)}")

                    if result is not None \
                            and enb.logger.level_active(enb.logger.level_info.name) \
                            and not fun.__name__.startswith(
                        MetaTable.automatic_column_function_prefix):
                        enb.logger.warn(
                            f"Function {fun.__name__} returned a non-None value "
                            f"({repr(result)} "
                            f"when setting column {repr(column)}. "
                            f"This value is ignored, and row['{column}'] is used instead.")

                # SystemExit is not an Exception: left uncaught (e.g., a `sys.exit(1)` in a column function), it would
                # kill the worker of the pool, and the table would wait for its result forever
                # pylint: disable=broad-except
                except (Exception, SystemExit) as ex:
                    stack_start_message = \
                        "-" * (shutil.get_terminal_size()[0] // 5) + \
                        f" [START stack trace @ {enb._misc.get_node_name()}" \
                        f"#{os.getpid()} " \
                        f"({ex.__class__.__name__}) <{self.__class__.__name__}>]"
                    stack_end_message = \
                        "-" * (shutil.get_terminal_size()[0] // 5) + \
                        f" [END stack trace @ {enb._misc.get_node_name()}" \
                        f"#{os.getpid()} " \
                        f"({ex.__class__.__name__}) <{self.__class__.__name__}>]"
                    stack_format = f"{{msg:->{shutil.get_terminal_size()[0]}s}}"
                    msg = f"{self.__class__.__name__}: " \
                          f"Error computing column {repr(column)}:" \
                          f"\n\t- Node: {enb._misc.get_node_name()}. " \
                          f"PID: {os.getpid()}" \
                          f"\n\t- Failing function: {fun.__qualname__}" \
                          f"\n\t- Failing index: {repr(index)}" \
                          f"\n\t- Caught exception: {repr(ex)}. " \
                          f"Showing stack trace next:\n" \
                          + stack_format.format(
                        msg=stack_start_message) + "\n" + \
                          f"{traceback.format_exc().strip()}\n" \
                          + stack_format.format(msg=stack_end_message)
                    if isinstance(ex,
                                  OSError) and ex.errno == 28:  # pylint: disable=no-member
                        msg += \
                            "NOTE: It seems to be an out-of-space error. " \
                            "If your disks have enough space, " \
                            "you might be running out of space in /dev/shm " \
                            "(or the equivalent in-memory " \
                            "file used for temporary execution in the " \
                            "experiments by default). If this is the case, " \
                            "you might need to change " \
                            "enb.config.options.base_tmp_dir to an existing dir in " \
                            "a partition with enough space, " \
                            "e.g., running with --base_tmp_dir=./tmp.\n"
                    cfe = ColumnFailedError(atable=self, index=index,
                                            column=column, ex=ex, msg=msg)

                    if enb.config.options.verbose >= 0:
                        # Tests can set the verbose level to less than 0
                        # to avoid showing errors on
                        # specific points of their code
                        enb.logger.error(f"\n{msg}\n")

                    return cfe

            # Update the index (indices) of this row
            for index_name, index_value in zip(self.indices, unpack_index_value(index)):
                row[index_name] = index_value

            row["row_updated"] = datetime.datetime.now().isoformat()
            row[self.private_index_column] = loc

        return row

    # Persistence: a Parquet folder (see enb.tables._storage), exported to CSV on demand

    @property
    def persistence_folder(self) -> str | None:
        """Folder of the Parquet persistence of this table, or None if persistence is disabled
        (csv_support_path is None or empty). It is next to csv_support_path, named after the table
        without the `persistence_` prefix, e.g., `persistence_MyTable.csv` -> `MyTable.parquet`.
        """
        return persistence_folder_of(self.csv_support_path)

    def _get_store(self, csv_support_path: str | None = None) -> ParquetStore | None:
        """Return the persistence store of the table (or of the given CSV path), or None
        if persistence is disabled or nothing was stored yet. An old CSV persistence
        is imported into the store the first time it is needed."""
        csv_support_path = csv_support_path if csv_support_path is not None else self.csv_support_path
        folder = persistence_folder_of(csv_support_path)
        if folder is None:
            return None
        store = enb.tables._storage.get_store(
            folder=folder, key_column=self.private_index_column, block_rows=options.persistence_block_rows)
        if not store.exists():
            if not os.path.isfile(csv_support_path) or os.path.getsize(csv_support_path) == 0:
                return None
            self._import_old_csv(store=store, csv_support_path=csv_support_path)
        return store

    def _persistent_columns(self) -> list[str]:
        """The columns (in table order) that are stored in persistence."""
        return [c for c in self.indices_and_columns
                if getattr(self.column_to_properties.get(c), "persistent", True)]

    def _nan_columns(self, columns: Collection[str] | None = None) -> list[str]:
        """List of the columns (of `columns`, or of all if None) declared with `nan_is_valid`, which are not ignored."""
        return [c for c, p in self.column_to_properties.items()
                if getattr(p, "nan_is_valid", False) and c not in self.ignored_columns
                and (columns is None or c in columns)]

    def _rows_with_missing_values(self, df: pd.DataFrame, columns: list[str]) -> pd.Series:
        """Return the Series of the rows of df that have a missing value in any of the columns.
        For the columns declared with nan_is_valid, only None is missing, not NaN."""
        nan_columns = self._nan_columns(columns)
        regular = [c for c in columns if c not in nan_columns]
        missing = df[regular].isnull().any(axis=1) if regular else pd.Series(False, index=df.index)
        for column in nan_columns:
            missing = missing | df[column].map(lambda v: v is None or v is pd.NA)
        return missing

    def _nan_columns_to_float(self, df: pd.DataFrame) -> pd.DataFrame:
        """Return df with the nan_is_valid columns as regular float columns (empty cells as NaN), if they can be."""
        nan_columns = [c for c in self._nan_columns() if c in df.columns and df[c].dtype == object]
        if not nan_columns:
            return df
        df = df.copy()
        for column in nan_columns:
            try:
                df[column] = df[column].astype(np.float64)
            except (TypeError, ValueError):
                pass
        return df

    def _special_columns(self) -> dict[str, ColumnProperties]:
        """Dict column -> ColumnProperties of the columns stored encoded (dict/list/object columns)."""
        return {c: p for c, p in self.column_to_properties.items()
                if c not in self.ignored_columns and p.persistent
                and enb.tables._encoding.special_kind(p) is not None}

    def _import_old_csv(self, store: ParquetStore, csv_support_path: str) -> None:
        """Create the store from the persistence CSV file of previous enb versions. The CSV file is not modified."""
        start = datetime.datetime.now()
        special = self._special_columns()
        legacy_cells = {}
        converters = {
            c: functools.partial(enb.tables._encoding.csv_text_to_stored, column=c, properties=p,
                                 stats=legacy_cells)
            for c, p in special.items()}
        with enb.logger.debug_context(f"Importing old persistence CSV {csv_support_path} into {store.folder}",
                                      msg_after=" imported"):
            store.import_csv(csv_support_path, binary_converters=converters,
                             key_normalizer=normalize_numpy_locs,
                             nan_columns=self._nan_columns(self._persistent_columns()))
        for column, count in legacy_cells.items():
            enb.logger.warn(
                f"{self.__class__.__name__}: {count} cells of column {column!r} in {csv_support_path!r} are pickled "
                f"objects of the old format, which are not loaded for safety reasons: they are treated as "
                f"missing (the rows are computed again when needed).")
        enb.logger.info(f"{self.__class__.__name__}: imported {store.row_count} rows from {csv_support_path!r} "
                        f"in {(datetime.datetime.now() - start).total_seconds():.1f} s")

    def _nothing_to_compute(self, target_indices: Iterable, target_columns: list[str]) -> bool:
        """True if all the target rows are stored with a value in all the target columns, i.e., get_df
        has nothing to compute for them (the number of empty cells of each stored column is known)."""
        if not self.csv_support_path:
            return False
        store = self._get_store()
        if store is None:
            return False
        stored_columns = set(store.columns)
        nulls = store.nulls
        if any(c not in stored_columns or nulls.get(c, 0) > 0 for c in target_columns):
            return False
        locs = self._stored_locs(target_indices, store)
        if not store.contains_all(locs):
            return False
        expected_cohorts = self._expected_cohorts(target_indices)
        if expected_cohorts is not None:  # the cohorts of the dataset may have changed since the rows were stored
            stored = store.read_rows(locs, [COHORT_COLUMN])
            return stored is not None and len(self._stale_cohort_locs(stored[COHORT_COLUMN], locs, expected_cohorts)) == 0
        return True

    def _persistence_df_to_store_ready(self, df: pd.DataFrame) -> pd.DataFrame:
        """Return df (a copy) with the columns that hold non-scalar values or objects encoded as stored."""
        special = self._special_columns()
        if not special:
            return df
        df = df.copy()
        for column, properties in special.items():
            if column in df.columns:
                df[column] = enb.tables._encoding.encode_special_column(df[column], column, properties)
        return df

    def _checkpoint(self, computed_df: pd.DataFrame, stored_locs: Collection[str]) -> None:
        """Atomically store the rows of computed_df: the ones whose loc is in stored_locs replace the stored
        values, the others are appended."""
        if self.persistence_folder is None:
            # persistence disabled: csv_support_path is None, empty or os.devnull
            return
        store = enb.tables._storage.get_store(
            folder=self.persistence_folder, key_column=self.private_index_column,
            block_rows=options.persistence_block_rows)
        if not store.exists() and os.path.isfile(self.csv_support_path) \
                and os.path.getsize(self.csv_support_path) > 0:
            self._import_old_csv(store=store, csv_support_path=self.csv_support_path)
        columns = self._persistent_columns()
        computed_df = computed_df[columns]
        is_update = computed_df.index.isin(list(stored_locs))
        kept_columns = []
        if options.keep_removed_columns and store.exists():
            kept_columns = [c for c in store.columns if c not in columns]
        if kept_columns:
            # Columns that the table no longer defines stay in the store: the rows that are replaced keep the values
            # they had, and the new rows leave them empty
            # As stored (objects), so that large integers are not turned into floats by the empty cells
            old_values = store.read_rows(list(computed_df.index[is_update]), columns=kept_columns, as_python=True)
            old_values = old_values[kept_columns].reindex(computed_df.index).astype(object)
            computed_df = computed_df.join(old_values.where(old_values.notna(), None), how="left")
            columns = columns + kept_columns
        forced_kinds = {c: enb.tables._storage.KIND_BINARY for c in self._special_columns()}
        nan_columns = self._nan_columns(columns[:len(columns) - len(kept_columns)])
        if kept_columns:
            old_kinds = store.kinds
            forced_kinds.update({c: enb.tables._storage.KIND_BINARY for c in kept_columns
                                 if old_kinds.get(c) == enb.tables._storage.KIND_BINARY})
        with enb.logger.debug_context(
                msg=f"Storing {len(computed_df)} entries into {store.folder}", msg_after=" stored"):
            store.commit(columns=columns,
                         updates=self._persistence_df_to_store_ready(computed_df[is_update]),
                         appends=self._persistence_df_to_store_ready(computed_df[~is_update]),
                         forced_kinds=forced_kinds, nan_columns=nan_columns)

    def export_csv(self, force: bool = False) -> bool:
        """Export the table to its CSV file (`csv_support_path`) in the format of previous enb versions,
        unless the persistence is disabled, nothing is stored, or the file already holds the stored version
        of the table (unless force is True).

        :return: True if the file was written.
        """
        if not self.csv_support_path:
            return False
        folder = self.persistence_folder
        if folder is None:
            return False
        store = enb.tables._storage.get_store(
            folder=folder, key_column=self.private_index_column, block_rows=options.persistence_block_rows)
        if not store.exists():
            return False
        if not force and store.csv_export_version == store.version and os.path.isfile(self.csv_support_path):
            return False
        encoders = {
            c: functools.partial(enb.tables._encoding.stored_to_csv_text, column=c, properties=p)
            for c, p in self._special_columns().items()}
        with enb.logger.debug_context(
                msg=f"Exporting {store.row_count} entries to CSV file {self.csv_support_path}",
                msg_after=" exported"):
            store.export_csv(self.csv_support_path, text_encoders=encoders,
                             nan_columns=self._nan_columns(self._persistent_columns()))
        return True

    @staticmethod
    @contextlib.contextmanager
    def _slow_step_message(rows: int, message: str) -> Iterator[None]:
        """Log message (info level) before a block that is silent and takes long for big tables
        (the progress panel is already closed when these steps run). Nothing is logged for small tables."""
        if rows >= SLOW_STEP_MIN_ROWS:
            enb.logger.info(f"{message}...")
        yield

    def _sync_persistence(self) -> None:
        """Make the stored data durable (fsync) if this process wrote any."""
        folder = self.persistence_folder
        if folder is None:
            return
        store = enb.tables._storage.get_open_store(folder)
        if store is not None:
            with self._slow_step_message(
                    store.row_count if store._unsynced else 0,
                    f"{self.__class__.__name__}: writing the stored rows to disk (fsync)"):
                # The fsync runs in a daemon thread that this one waits for in short steps, so that Ctrl-C and SIGTERM
                # abort the wait at once (the file system finishes or drops the pending sync on its own)
                sync_thread = threading.Thread(target=store.sync, daemon=True)
                sync_thread.start()
                while sync_thread.is_alive():
                    sync_thread.join(0.2)

    def expected_indices(self) -> list | None:
        """The indices that `get_df()` would compute by default, if they can be known without computing anything
        (the files of the table's dataset), else None. Used by `enb check`."""
        files = getattr(getattr(self, "dataset", None), "files", None)
        return list(files()) if files is not None else None

    def persistence_status(self) -> dict[str, Any]:
        """What the persistence of this table has stored, read without computing anything (it can take a while for
        tables with millions of rows). Returns a dict with: `table`, `persistent` (False if the table is not stored),
        `folder`, `exists`, `stored_rows`, `size_bytes`, `expected_rows` and `expected_stored` (how many of the rows
        that `get_df()` would compute by default are already stored; None if that is not known), `new_columns`
        (defined and not stored: they will be computed for every row), `removed_columns` (stored and no longer
        defined) and `empty_cells` (the number of empty cells of each stored column, which are computed again) and, if
        stored, `modified` (time of the last change)."""
        folder = self.persistence_folder
        status = dict(table=self.__class__.__name__, persistent=folder is not None, folder=folder, exists=False,
                      stored_rows=0, size_bytes=0, expected_rows=None, expected_stored=None, new_columns=[],
                      removed_columns=[], empty_cells={})
        if folder is None:
            return status
        expected = self.expected_indices()
        if expected is not None:
            status["expected_rows"] = len(expected)
        store = enb.tables._storage.get_store(folder=folder, key_column=self.private_index_column,
                                                block_rows=options.persistence_block_rows)
        if not store.exists():
            status["expected_stored"] = 0 if expected is not None else None
            return status
        status["exists"] = True
        try:
            status["modified"] = os.path.getmtime(store.manifest_path)
        except OSError:
            pass
        status["stored_rows"] = store.row_count
        status["size_bytes"] = sum(os.path.getsize(store.block_path(entry)) for entry in store.blocks
                                   if os.path.isfile(store.block_path(entry)))
        defined = self._persistent_columns()
        stored = store.columns
        status["new_columns"] = [c for c in defined if c not in stored]
        status["removed_columns"] = [c for c in stored if c not in defined]
        status["empty_cells"] = {c: n for c, n in store.nulls.items() if n and c in defined}
        if expected is not None:
            keys = self._stored_locs(self._canonicalize_indices(expected), store)
            status["expected_stored"] = sum(1 for key in keys if store.contains(key))
            self._forget_key_lookups()
        return status

    def remove_persistence(self) -> None:
        """Delete the persistence of this table: its Parquet folder and its CSV file."""
        folder = self.persistence_folder
        if folder is not None and os.path.isdir(folder):
            enb.tables._storage.get_store(folder, self.private_index_column).remove()
        if self.csv_support_path and os.path.isfile(self.csv_support_path):
            os.remove(self.csv_support_path)

    def get_matlab_struct_str(self, target_indices: Iterable) -> str:
        """Return a string containing MATLAB code that defines a list of structs
        (one per target index), with the fields being the columns defined
        for this table.
        """
        result_df = self.get_df(target_indices=target_indices)
        struct_str_lines = []
        struct_str_lines.append("image_list = [")
        for i in range(len(result_df)):
            row = result_df.iloc[i]
            row_str = "struct(" \
                      + f"'{self.index}',{repr(row[self.index])}, " \
                      + ", ".join(f"'{c}',{repr(row[c])}" for c in
                                  self.column_to_properties.keys()) \
                      + ");"
            struct_str_lines.append("".join(
                row_str.replace("True", "true").replace("False", "false")))
        struct_str_lines.append("]';")
        return "\n".join(struct_str_lines)

    @property
    def name(self) -> str:
        """Return the name of the table. Defaults to the table class name.
        """
        return f"{self.__class__.__name__}"

    def assert_df_sanity(self, df: pd.DataFrame) -> None:
        """Perform a sanity check on the df, assuming it was
        produced by enb (e.g., via `get_df` or `load_saved_df`).

        :raises CorruptedTableError: if the sanity check is not passed.
        """
        for index_name in self.indices:
            if df[index_name].isnull().any():
                raise CorruptedTableError(
                    atable=self,
                    msg=f"Loaded table from {self.csv_support_path} with empty "
                        f"values for index {index_name} (at least)")

        check_unique_indices(df)

    def __del__(self) -> None:
        """Upon deletion of an ATable instance, if the get_df method had not been called at
        some point, then a warning message is shown. This is to help new users realize
        a potential bug in their scripts that prevent the actual utilities of enb to be employed.
        """
        try:
            if not self._was_get_df_called:
                msg = f"\nWARNING: Instance {self} was initialized " \
                      f"but its get_df() method was never called.\nThis is not the expected " \
                      f"behaviour. Please check the documentation in case of doubt."
                try:
                    enb.logger.warn(msg)
                except:
                    # The enb.logger subsystem is not available anymore
                    print(msg)
        except AttributeError:
            pass


class SummaryTable(ATable):
    """Summary tables allow to define custom group rows of dataframes,
    e.g., produced by ATable subclasses,
    and to define new columns (measurements) for each of those groups.

    Column functions can be defined in the same way as for any ATable. In
    this case, the index elements passed to the column functions are the
    group labels returned by split_groups(). Column functions can then access
    the corresponding dataframe with self.label_to_df[label].

    Note that this behaviour is not unlike the groupby() method of pandas.
    The main differences are:

    - Grouping can be fully customized, instead of only allowing splitting
      by one or more column values

    - The newly defined columns can aggregate data in the group in any
      arbitrary way. This is of course true for pandas, but SummaryTable
      tries to gracefully integrate that process into enb, allowing
      automatic persistence, easy plotting, etc.

    SummaryTable can be particularly useful as an intermediate step between a
    complex table's (or enb.Experiment's) get_df and the analyze_df method of
    analyzers en :mod:`enb.analysis.analyzers.base`.
    """

    persists_by_default = False  # derived from the given dataframe, which may change between runs

    def __init__(self, full_df: pd.DataFrame, column_to_properties: Mapping[str, ColumnProperties] | None = None,
                 copy_df: bool = False, csv_support_path: str | None = None,
                 group_by: str | list[str] | Callable | None = None, include_all_group: bool = False) -> None:
        """
        Initialize a summary table.
         Group splitting is not invoked until needed by calling self.get_df().

        Column-setting columns are given the group label and the row to be
        completed. They can access self.label_to_df to get the dataframe
        corresponding to the row's group.

        :param full_df: reference pandas dataframe to be summarized.
        :param column_to_properties: if not None,
        it should be the column_to_properties attribute
          of the table that produced reference_df.
        :param copy_df: if not True, a pointer to the original reference_df is used.
          Otherwise, a copy is made.
          Note that reference_df is typically evaluated each time split_groups() is called.
        :param csv_support_path: if not None, a CSV file is used at that for persistence.
        :param include_all_group: if True, a group "All" with all
          samples is included in the summary.
        """
        # pylint: disable=too-many-arguments
        super().__init__(csv_support_path=csv_support_path, index="group_label")
        self.reference_df = full_df if copy_df is not True else pd.DataFrame.copy(
            full_df)
        self.reference_column_to_properties = dict(
            column_to_properties) if column_to_properties is not None else None
        self.group_by = group_by
        self.include_all_group = include_all_group

    def split_groups(self, reference_df: pd.DataFrame | None = None,
                     include_all_group: bool | None = None) -> Iterable[tuple[Any, pd.DataFrame]]:
        """Split the reference_df |DataFrame| into an iterable of (label, dataframe) tuples.
        This splitting is performed based on the value of self.group_by:

        - If it is None, a single group labelled "all" is created, associated to reference_df.
        - If it is not None:
            - It can be a |DataFrame| column index, e.g., a column name or a list of column names.
              In this case, the result pandas' groupby is returned.
            - It can be a callable with a single argument reference_df.
              In this case, the result of calling that method with reference_df as argument
              is returned by the call to split_groups().


        Subclasses can easily implement grouping custom grouping methods,
        which must adhere to the following constraints:
        - It must return an iterable of group_label, group_df tuples.
        - Unique group_label values must be returned.

        Also note that:

        - It is NOT needed that the union of all group_df tuples yield
          reference_df.
        - It is NOT needed that the intersection of the any two group_df elements is empty.
        - The group_df dataframes normally contain all columns in reference_df, but
          it is NOT mandatory to maintain this behavior.


        :param reference_df: if not None, a reference dataframe to split.
          If None, self.reference_df is employed instead.
        :param include_all_group: if True, an "All" group is added, containing all input samples,
          regardless of the groups produced based on groupby. If None, self's class is queried
          for that attribute.
        :return: an iterable of (label, dataframe) tuples.
        """
        reference_df = reference_df if reference_df is not None else self.reference_df
        all_group_iterable = [("All", reference_df)]
        include_all_group = include_all_group \
            if include_all_group is not None else self.include_all_group

        if self.group_by is None:
            return all_group_iterable
        try:
            return itertools.chain(sorted(self.group_by(reference_df)),
                                   all_group_iterable if include_all_group else [])
        except TypeError:
            groups = list(
                itertools.chain(sorted(reference_df.groupby(self.group_by)),
                                all_group_iterable if include_all_group else []))
            return groups

    def get_df(self, *args, reference_df: pd.DataFrame | None = None, include_all_group: bool | None = None,
               **kwargs) -> pd.DataFrame:
        """Get the summary dataframe. This class only defines the
        'group_size' column for the output dataframe. Subclasses may add as
        many columns to the summary as desired.

        :param reference_df: if not None, the dataframe to be used as
          reference for the summary. If None, the one provided at
          initialization is used.

        :return: the summary dataframe with all columns defined for self's class.
        """
        # pylint: disable=arguments-differ
        if hasattr(self, "label_to_df"):
            raise RuntimeError(
                "self.label_to_df should not be defined externally")
        # pylint: disable=attribute-defined-outside-init
        self.label_to_df = collections.OrderedDict()
        try:
            for label, df in self.split_groups(reference_df=reference_df,
                                               include_all_group=include_all_group):
                label = str(
                    label)  # Needed to force labels being displayable strings
                if label in self.label_to_df:
                    raise ValueError(
                        f"[E]rror: split_groups of {self} returned label "
                        f"{label} at least twice. "
                        f"Group labels must be unique.")
                self.label_to_df[label] = df
            target_indices = list(self.label_to_df.keys())
            return super().get_df(target_indices=target_indices, *args,
                                  **kwargs)
        finally:
            try:
                del self.label_to_df
            except AttributeError:
                pass

    def column_group_size(self, index: str, row: pd.Series) -> int:
        """Number of elements (rows from full_df) in the group.
        """
        # pylint: disable=unused-argument
        return len(self.label_to_df[index])

    def column_group_label(self, index: str, row: pd.Series) -> str:
        """Set the name of the group in a column.
        """
        # pylint: disable=unused-argument,no-self-use
        return index


class _TableRegistry(list):
    """Weak references to the tables created in this process. It is never sent to worker processes (functions are
    serialized together with the globals of their module): it is pickled as an empty registry."""

    def __reduce__(self):
        return _TableRegistry, ()


_declared_tables = _TableRegistry()


def declared_tables() -> list[ATable]:
    """The tables that were created so far in this process and are still alive, in creation order."""
    alive = [ref() for ref in _declared_tables]
    return [table for table in alive if table is not None]

def default_csv_support_path(table_name: str) -> str:
    """The `csv_support_path` that a table gets by default: in the persistence dir of the project, named after the
    table class. Its persistence is the folder `<persistence_dir>/<table_name>.parquet`."""
    return os.path.join(options.persistence_dir, f"persistence_{table_name}.csv")


def persistence_folder_of(csv_support_path: str | None) -> str | None:
    """Return the folder of the Parquet persistence that corresponds to a table's csv_support_path, or None
    if there is no persistence (empty path or os.devnull). `dir/persistence_MyTable.csv` -> `dir/MyTable.parquet`;
    other names only get their extension replaced by .parquet.
    """
    if not csv_support_path or os.path.abspath(csv_support_path) == os.path.abspath(os.devnull):
        return None
    directory, name = os.path.split(os.path.abspath(csv_support_path))
    stem = name[:-len(".csv")] if name.lower().endswith(".csv") else name
    if stem.startswith("persistence_") and len(stem) > len("persistence_"):
        stem = stem[len("persistence_"):]
    return os.path.join(directory, stem + ".parquet")


def check_unique_indices(df: pd.DataFrame) -> None:
    """Verify that df has no duplicated indices, or raise a CorruptedTableError.
    """
    # Verify consistency
    duplicated_indices = df.index.duplicated()
    if duplicated_indices.any():
        msg = "Loaded table with the following DUPLICATED indices:\n\t: "
        msg += "\n\t:: ".join(str(loc) for loc in df.index[duplicated_indices])
        raise CorruptedTableError(atable=None, msg=msg)


def indices_to_internal_loc(values) -> str:
    """Given an index value or a tuple of values, return the string that identifies that row in the persistence.

    This is only used internally: the DataFrames returned by get_df and load_saved_df are indexed by the values
    themselves. The values are not rewritten (paths of path fields are made canonical before, see
    :attr:`ATable.path_fields`), only numpy scalars are written as the equivalent python ones.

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


@enb.parallel.parallel()
def parallel_compute_one_row(atable_instance: ATable, filtered_df: pd.DataFrame, index: object, loc: str,
                             column_fun_tuples: list[tuple[str, Callable]], overwrite: bool | int | None):
    """Ray wrapper for :meth:`ATable.process_row`
    """
    # pylint: disable=too-many-arguments
    return enb.tables._ram_budget.run_measured(lambda: atable_instance.compute_one_row(
        filtered_df=filtered_df,
        index=index,
        loc=loc,
        column_fun_tuples=column_fun_tuples,
        overwrite=overwrite))


#: True if rows are computed with the local (fallback) engine, which serializes every
#: task argument with dill. In that case the row computation context (the table and its
#: column functions) is serialized once per chunk instead of once per row.
#: This uses the same decision that enb.parallel.parallel() makes when decorating.
_SERIALIZE_ROW_CONTEXT_ONCE = not enb.parallel._ray.is_ray_enabled()


def _write_row_context_file(serialized_context: bytes) -> tuple[str, str] | tuple[None, None]:
    """Write the serialized row context to a temporary file in options.base_tmp_dir.
    Return (path, token), or (None, None) if it cannot be written (it is then sent with every row)."""
    # pylint: disable=import-outside-toplevel
    import tempfile
    import uuid
    try:
        descriptor, path = tempfile.mkstemp(prefix="enb_row_context_", dir=options.base_tmp_dir)
        with os.fdopen(descriptor, "wb") as context_file:
            context_file.write(serialized_context)
        return path, uuid.uuid4().hex
    except OSError:
        return None, None


def _serialize_row_context(atable_instance: ATable, column_fun_tuples: list[tuple[str, Callable]],
                           empty_df: pd.DataFrame) -> bytes:
    """Serialize the arguments shared by all rows of a chunk, exactly as the local
    engine would serialize them for each row."""
    # pylint: disable=import-outside-toplevel
    from multiprocess.reduction import ForkingPickler
    return bytes(ForkingPickler.dumps((atable_instance, column_fun_tuples, empty_df)))


@enb.parallel.parallel()
def parallel_compute_one_row_serialized(serialized_context: bytes | None, row_df: bytes | None, index: object, loc: str,
                                        overwrite: bool | int | None, context_path: str | None = None,
                                        context_token: str | None = None, reuse_context: bool = False):
    """Wrapper for :meth:`ATable.compute_one_row` that receives the table and
    column functions serialized (see `_serialize_row_context`), either as bytes or as the path
    of a file written once per chunk, and only the data of its row (`row_df`, a one-row slice
    of the chunk's target df pickled with the standard pickler, or None if the row is not in it).
    """
    # pylint: disable=import-outside-toplevel,too-many-arguments
    def compute():
        # Loaded here so that the RAM of the copy of the table of this row counts as RAM that the row needs
        if serialized_context is None:
            from enb.tables import _row_context
            atable_instance, column_fun_tuples, empty_df = _row_context.get_context(
                context_path=context_path, context_token=context_token, reuse=reuse_context)
        else:
            import dill
            atable_instance, column_fun_tuples, empty_df = dill.loads(serialized_context)
        return atable_instance.compute_one_row(
            filtered_df=pickle.loads(row_df) if row_df is not None else empty_df,
            index=index,
            loc=loc,
            column_fun_tuples=column_fun_tuples,
            overwrite=overwrite)

    return enb.tables._ram_budget.run_measured(compute)


def column_function(*column_property_list, **kwargs) -> Callable[[F], F]:
    """New columns can be added to |ATable| subclasses by decorating them with
    @enb.tables.table.column_function,
    e.g., with code similar to the following::

        class TableA(enb.tables.table.ATable):
        @enb.tables.table.column_function("uppercase", label="Uppercase version of the index")
        def set_character_sum(self, index, row):
            row["uppercase"] = index.upper()

    The `column_property_list` argument can be one of the following options:

    - one or more strings, which are interpreted as the new column(s)' name(s).
      For example::

        class TableC(enb.tables.table.ATable):
        @enb.tables.table.column_function("uppercase", "lowercase")
        def set_character_sum(self, index, row):
            row["uppercase"] = index.upper()
            row["lowercase"] = index.lower()


    - one or more |ColumnProperties| instances, one for each defined column.
    - a list of |ColumnProperties| instances, e.g., by invoking
      `@column_function([cp1,cp2])`,
      where `cp1` and `cp2` are |ColumnProperties| instances.
      This option is deprecated and provided for backwards compatibility only.
      If `properties=[cp1,cp2]`, then `@column_function(l)` (deprecated)
      and `@column_function(*l)`
      should result in identical column definitions.


    Decorator to allow definition of table columns for still undefined
    classes. To do so, MetaTable keeps track of |column_function|-decorated
    methods while the class is being defined. Then, when the class is
    created, MetaTable adds the columns defined by the decorated functions.

    :param column_property_list: list of column property definitions, as described above.
    :return: the wrapper that actually decorates the function using the
      column_property_list and kwargs parameters.
    """
    kwargs = dict(kwargs)

    column_property_list = list(column_property_list)

    def inner_wrapper(decorated_method: F) -> F:
        try:
            cls_name = get_defining_class_name(decorated_method)
        except IndexError as ex:
            raise SyntaxError(
                "Detected a non-class method decorated with @enb.tables.table.column_function, "
                "which is not supported.") from ex

        # Normalize arguments and add to the list of functions pending to be registered.
        normalized_list = ATable.normalize_column_function_arguments(
            column_property_list=column_property_list, fun=decorated_method,
            **kwargs)

        MetaTable.pendingdefs_classname_fun_columnpropertylist.append(
            (cls_name, decorated_method, normalized_list))

        return decorated_method

    return inner_wrapper


def redefines_column(fun: F) -> F:
    """When an |ATable| subclass defines a method with the same name as any of the
    parent classes, and when that method defines a column, it must be decorated with this.

    Otherwise, a SyntaxError is raised. This is to prevent hard-to-find bugs
    where a parent class' definition of the method is used when filling a
    row's column, but calling that method on the child's instance runs the
    child's code.

    Functions decorated with this method acquire a _redefines_column attribute,
    that is then identified by
    :meth:`enb.tables.table.ATable.add_column_function`, i.e., the method responsible
    for creating columns.

    Note that _redefines_column attributes for non-column and non-overwritting
    methods are not employed by |enb| thereafter.

    :param fun: rewriting function being decorated
    """
    # pylint: disable=protected-access
    fun._redefines_column = True
    return fun


def get_class_that_defined_method(meth: Callable) -> type | None:
    """From the great answer at
    https://stackoverflow.com/questions/3589311/get-defining-class-of-unbound-method-object-in-python-3/25959545#25959545
    """
    if inspect.ismethod(meth):
        for cls in inspect.getmro(meth.__self__.__class__):
            if cls.__dict__.get(meth.__name__) is meth:
                return cls
        meth = meth.__func__  # fallback to __qualname__ parsing
    if inspect.isfunction(meth):
        cls = getattr(
            inspect.getmodule(meth),
            meth.__qualname__.split('.<locals>', 1)[0].rsplit('.', 1)[0])
        if isinstance(cls, type):
            return cls
    return getattr(meth, '__objclass__', None)


def get_all_input_files(ext: str | None = None, base_dataset_dir: str | None = None) -> list[str]:
    """Get a list of all input files (recursively) contained in base_dataset_dir.

    :param ext: if not None, only files with names ending with ext will be
    :param base_dataset_dir: if not None, the dir where test files are searched
      for recursively. If None, options.base_dataset_dir is used instead.
    :return: the sorted list of canonical paths to the found input files.
    """
    # Set the input dataset dir
    base_dataset_dir = base_dataset_dir or options.base_dataset_dir
    if base_dataset_dir is None or not os.path.isdir(base_dataset_dir):
        raise enb.analysis.plots.DatasetError(
            f"Cannot get the input files: the dataset folder {base_dataset_dir!r} does not exist (or is not a "
            f"folder). Create it with the input files, or choose another one with --base_dataset_dir, with an "
            f"enb.ini file or with enb.Dataset(root).")

    # Recursively get all files, filtering only those that match the extension, if provided.
    sorted_path_list = sorted(
        (get_canonical_path(p) for p in glob.glob(
            os.path.join(base_dataset_dir, "**", f"*{ext}" if ext else "*"),
            recursive=True)
         if os.path.isfile(p)),
        key=lambda p: get_canonical_path(p).lower())

    # If quick is selected, return at most as many paths as the quick parameter count
    all_input_files = sorted_path_list if not options.quick else sorted_path_list[:options.quick]
    

    return all_input_files



#: Maximum number of rows of a chunk when the chunk size is adaptive (see :class:`AdaptiveChunker`).
MAX_ADAPTIVE_CHUNK_SIZE = 2 ** 17

_chunk_size_deprecation_warned = False


def _progress_activity(progress_tracker: TableProgress | Literal[False] | None, status: Status,
                       detail: str) -> AbstractContextManager:
    """The context of an activity of `progress_tracker` (see :meth:`enb._console.reporting.TableProgress.activity`), which may
    be None or False if progress is not reported."""
    return progress_tracker.activity(status, detail) if progress_tracker else contextlib.nullcontext()


class _FinishedRowSaver:
    """While the rows of a chunk are computed, stores every `period` seconds the ones that finished, so that a run
    that is stopped or killed loses at most the rows being computed and those that finished in the last period,
    however long the chunk takes."""

    def __init__(self, period: float, store_results: Callable[[list], object],
                 clock: Callable[[], float] = time.monotonic) -> None:
        """
        :param period: seconds between two stores
        :param store_results: function that stores a list of row results
        :param clock: function returning the current time in seconds (monotonic)
        """
        self.period = period
        self.store_results = store_results
        self.clock = clock
        self.last_store = clock()
        self.waiting = []  # completed futures whose results are not stored yet
        self._seen = set()

    def add(self, completed: Iterable) -> None:
        """Take note of completed futures (those already given are ignored) and store the waiting results if `period`
        seconds passed since the last time."""
        for future in completed:
            if id(future) not in self._seen:
                self._seen.add(id(future))
                self.waiting.append(future)
        if self.waiting and self.clock() - self.last_store >= self.period:
            results = enb.parallel.get(self.waiting)
            self.waiting = []
            # Failed rows are reported when all the rows of the chunk are done
            self.store_results([r for r in results if not isinstance(r, Exception)])
            self.last_store = self.clock()


class AdaptiveChunker:
    """Decide how many rows each chunk of a get_df call has, so that each chunk (computation plus saving
    its results) takes about `save_period` seconds. A chunk is the unit of task computation and checkpointing.

    Usage: for each chunk, call :meth:`next_chunk_size`, process that many rows, and call
    :meth:`chunk_done` with the number of rows actually processed.

    - The first chunk is a probe of max(4 * workers, 16) rows.
    - After each chunk, the rate (rows per second over the whole wall time of the chunk, including its
      checkpoint) is averaged with an exponential moving average (alpha 0.5), and the next size is
      round(rate * save_period), clamped to [4 * workers, MAX_ADAPTIVE_CHUNK_SIZE].
    - A chunk is never more than 4 times larger than the previous one (a lucky fast chunk cannot create
      a huge one), but it can shrink freely. Chunks that take no time (e.g., rows that are already
      stored) make the size grow by 4 at each step up to the maximum.
    """

    probe_min_rows = 16
    growth_limit = 4
    smoothing_alpha = 0.5

    def __init__(self, save_period: float, workers: int, clock: Callable[[], float] = time.monotonic) -> None:
        """
        :param save_period: target seconds per chunk
        :param workers: number of parallel workers
        :param clock: function returning the current time in seconds (monotonic)
        """
        if save_period <= 0:
            raise ValueError(f"save_period must be positive, not {save_period}")
        self.save_period = float(save_period)
        self.workers = max(1, int(workers))
        self.clock = clock
        self.min_chunk = 4 * self.workers
        self.max_chunk = MAX_ADAPTIVE_CHUNK_SIZE
        self.rate = None  # smoothed rows per second
        self.last_size = None
        self._start = None

    def next_chunk_size(self) -> int:
        """Return the number of rows of the next chunk and start timing it."""
        if self.last_size is None:
            size = max(4 * self.workers, self.probe_min_rows)
        else:
            if self.rate is None:
                target = self.last_size * self.growth_limit
            else:
                target = round(self.rate * self.save_period)
            size = max(self.min_chunk, min(target, self.max_chunk, self.last_size * self.growth_limit))
        size = min(size, self.max_chunk)
        self.last_size = size
        self._start = self.clock()
        return size

    def chunk_done(self, rows: int) -> None:
        """Report that the chunk started by the last call to next_chunk_size, now with `rows` rows
        processed and saved, is complete."""
        elapsed = self.clock() - self._start
        if rows <= 0 or elapsed <= 0:
            return
        rate = rows / elapsed
        self.rate = rate if self.rate is None \
            else self.smoothing_alpha * rate + (1 - self.smoothing_alpha) * self.rate


def get_default_workers() -> int:
    """Number of parallel workers assumed by the adaptive chunk size."""
    return enb.parallel._ray.cluster_cpu_count() or options.cpu_limit or os.cpu_count() or 1


def resolve_chunking(chunk_size: int | None, warn: bool = True) -> tuple[int | None, bool]:
    """Decide how the rows of a get_df call are split in chunks.

    :param chunk_size: the chunk_size argument of get_df. Positive: fixed number of rows. Negative: a single
      chunk (unless options.chunk_size is set). None: options.chunk_size, if not None, or else adaptive.
    :param warn: if True and a fixed chunk size is going to be used because the user requested it, log
      once per process that chunk_size is deprecated.
    :return: (fixed_size, adaptive): fixed_size is a positive integer or None for a single chunk;
      adaptive is True if the chunk size is adaptive (and then fixed_size is None).
    """
    global _chunk_size_deprecation_warned  # pylint: disable=global-statement
    negative = chunk_size is not None and chunk_size < 0
    if negative:
        chunk_size = None
    requested = chunk_size if chunk_size is not None else options.chunk_size
    if requested is not None:
        if requested <= 0:
            raise SyntaxError(f"Invalid chunk_size {requested}. Re-run with -h for syntax help.")
        if warn and not negative and not _chunk_size_deprecation_warned:
            _chunk_size_deprecation_warned = True
            enb.logger.warn(
                "chunk_size is deprecated: enb now saves every `save_period` seconds "
                f"(currently {options.save_period} s); chunk_size still overrides it.")
        return requested, False
    if negative:
        return None, False
    return None, True


def iter_chunks(items: Sequence, fixed_size: int | None, adaptive: bool,
                adaptive_chunker: AdaptiveChunker | None = None) -> Iterator[Sequence]:
    """Yield consecutive slices (chunks) of items, preserving their order. The chunk size is fixed_size
    (or all items if None) unless adaptive is True, in which case an AdaptiveChunker decides it. In the
    adaptive case, the time spent by the caller between receiving a chunk and asking for the next one
    is the chunk's time. Nothing is yielded for an empty `items`."""
    if not adaptive:
        size = fixed_size if fixed_size is not None else max(1, len(items))
        for start in range(0, len(items), size):
            yield items[start:start + size]
        return
    chunker = adaptive_chunker if adaptive_chunker is not None else AdaptiveChunker(
        save_period=options.save_period, workers=get_default_workers())
    position = 0
    while position < len(items):
        chunk = items[position:position + chunker.next_chunk_size()]
        position += len(chunk)
        yield chunk
        chunker.chunk_done(len(chunk))


def get_canonical_path(file_path: str) -> str:
    """
    :return: the canonical version of a path to be stored in the database, to make sure
      indexing is consistent across code using |ATable| and its subclasses.
    """
    if enb.parallel._ray.is_remote_node():
        return os.path.relpath(file_path, enb.parallel._ray.remote_project_path())
    return os.path.relpath(file_path, options.project_root)
