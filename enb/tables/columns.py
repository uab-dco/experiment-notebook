#!/usr/bin/env python3
"""Definition of the columns of a table: their properties and the decorators of the functions that
compute them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import dataclasses
import inspect
from enb._misc import get_defining_class_name

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any, TypeVar
    F = TypeVar("F", bound=Callable[..., Any])


class ColumnProperties:
    """All columns defined in a |Table| subclass have a corresponding
    |ColumnProperties| instance, which provides metainformation about it. Its
    main uses are providing plotting cues and to allow non-scalar data (
    tuples, lists and dicts). Once a |Table| subclass c is defined,
    `c.column_to_properties` contains a mapping from a column's name to its
    ColumnProperties instance. It is possible to change attributes of column
    properties instances, and to replace the ColumnProperties instances in
    `column_to_properties`. For instance, one may want to plot a column with
    its original cues first, and then create a second version with
    semi-logarithmic axes. Then it would suffice to use |analysis| tools
    with the |Table| subclass default `column_to_properties` first,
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


#: Words of a column name that are shown as acronyms or with the case of their unit in the labels that enb makes
#: from column names (`psnr_db` is `PSNR dB`). A column defined with a `label` is shown as written.
DISPLAY_WORDS = {word.lower(): word for word in (
    "PSNR", "MSE", "PAE", "SNR", "SSIM", "SAM", "RMSE", "MAE", "CDF", "PDF", "ROI", "CPU", "GPU", "RAM", "IO", "ID", "URL",
    "RGB", "PCA", "DCT", "FFT", "CSV", "SHA256", "MD5", "JPEG", "PNG", "FITS", "PGM", "PPM", "HDF5", "bpp", "bps", "bpppc",
    "dB", "Hz", "kHz", "MHz", "GHz", "KB", "MB", "GB", "TB", "KiB", "MiB", "GiB", "ms", "µs", "ns")}


def clean_column_name(column_name: object) -> str:
    """Return a cleaned version of the column name, more indicated for display: without underscores, with a capital
    first letter and the acronyms and units of :data:`DISPLAY_WORDS` as they are written (`psnr_db` is `PSNR dB`). A word
    that is already written in capitals is left as it is (`MS_ssim` is `MS SSIM`, not `ms SSIM`).
    """
    words = str(column_name).replace("_", " ").strip().split(" ")
    known = words[0].lower() in DISPLAY_WORDS
    words = [word if len(word) > 1 and word.isupper() else DISPLAY_WORDS.get(word.lower(), word) for word in words]
    if not known and words[0]:
        words[0] = words[0][:1].upper() + words[0][1:]
    return " ".join(words)


def column_function(*column_property_list, **kwargs) -> Callable[[F], F]:
    """New columns can be added to |Table| subclasses by decorating them with
    @enb.tables.column_function,
    e.g., with code similar to the following::

        class TableA(enb.tables.Table):
        @enb.tables.column_function("uppercase", label="Uppercase version of the index")
        def set_character_sum(self, index, row):
            row["uppercase"] = index.upper()

    The `column_property_list` argument can be one of the following options:

    - one or more strings, which are interpreted as the new column(s)' name(s).
      For example::

        class TableC(enb.tables.Table):
        @enb.tables.column_function("uppercase", "lowercase")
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
        # enb.tables.table imports this module, so it is imported when the decorator is applied
        from enb.tables.table import Table, MetaTable  # pylint: disable=import-outside-toplevel

        try:
            cls_name = get_defining_class_name(decorated_method)
        except IndexError as ex:
            raise SyntaxError(
                "Detected a non-class method decorated with @enb.tables.column_function, "
                "which is not supported.") from ex

        # Normalize arguments and add to the list of functions pending to be registered.
        normalized_list = Table.normalize_column_function_arguments(
            column_property_list=column_property_list, fun=decorated_method,
            **kwargs)

        MetaTable.pendingdefs_classname_fun_columnpropertylist.append(
            (cls_name, decorated_method, normalized_list))

        return decorated_method

    return inner_wrapper


def redefines_column(fun: F) -> F:
    """When a |Table| subclass defines a method with the same name as any of the
    parent classes, and when that method defines a column, it must be decorated with this.

    Otherwise, a SyntaxError is raised. This is to prevent hard-to-find bugs
    where a parent class' definition of the method is used when filling a
    row's column, but calling that method on the child's instance runs the
    child's code.

    Functions decorated with this method acquire a _redefines_column attribute,
    that is then identified by
    :meth:`enb.tables.Table.add_column_function`, i.e., the method responsible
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
