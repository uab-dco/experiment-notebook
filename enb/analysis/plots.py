#!/usr/bin/env python3
"""Declarative interface of enb: datasets with named cohorts, analyses with plot specifications, and the automatic run
of what a script declared.

A script only declares what it needs; enb runs it, at the end of the script or when ``enb.run_stage()`` is called::

    data = enb.Dataset("datasets", cohorts={"scenes": "raw/**/*.raw", "masks": "mask*/**/*.raw"})
    experiment = MyExperiment(codecs=codecs, dataset=data["scenes"])
    analysis = enb.Analysis(experiment, style="ieee")
    analysis.transform("only8bit", lambda df: df[df.type_name == "u8be"])
    analysis.plot(enb.Scatter("bpppc", "compression_time_seconds", group_by="task_label"), transform="only8bit")
    # or, without naming it:
    analysis.plot(enb.Scatter("bpppc", "compression_time_seconds"), transform=lambda df: df[df.type_name == "u8be"])
    analysis.plot(enb.Boxplot("bpppc", group_by="task_label", baseline="LZMA level 5"))

The table of an experiment can also be obtained at any point with ``experiment.get_df()``, which computes it right
there: what was computed that way is not computed again by the analyses or at exit.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/08"

from typing import TYPE_CHECKING
import dataclasses
import difflib
import functools
import inspect
import os

import enb
from enb import _stages
from enb.config import options

if TYPE_CHECKING:
    from typing import TypeAlias
    from collections.abc import Callable, Hashable, Iterable, Sequence
    from typing import Any, NoReturn
    import pandas as pd
    from enb.analysis.analyzers.base import PlotRequest
    from enb.tables import Table, ColumnProperties
    from enb.experiments import TaskFamily
    _Step: TypeAlias = str | Callable[[pd.DataFrame], pd.DataFrame]


# ---------------------------------------------------------------------------------------------------------------
# Plot specifications

def _did_you_mean(name: object, candidates: Iterable[object]) -> str:
    """A phrase suggesting the candidate closest to `name`, or an empty string."""
    close = difflib.get_close_matches(str(name), [str(c) for c in candidates], n=1, cutoff=0.6)
    return f" Did you mean {close[0]!r}?" if close else ""


#: Options that are attributes of the analyzers but that only the figure reads (the analyzer ignores them): they are
#: always given to the figure
_OPTIONS_OF_THE_FIGURE = frozenset((
    "fig_width", "fig_height", "horizontal_margin", "vertical_margin", "legend_column_count", "semilog_y_min_bound",
    "semilog_y_base", "group_row_margin"))


def _safe_equal(a: object, b: object) -> bool:
    """a == b as a bool, also for values that compare elementwise."""
    try:
        return bool(a == b)
    except (ValueError, TypeError):
        return False


@functools.lru_cache(maxsize=None)
def known_plot_options(analyzer_name: str) -> frozenset[str]:
    """The names of all the options that plots of an analyzer class accept (besides the columns, `group_by`,
    `baseline` and `where`): those of the analyzer itself, of its `plan` method, of the figure and of the data it
    draws."""
    import enb.analysis._plotjob  # pylint: disable=import-outside-toplevel
    analyzer = getattr(enb.analysis, analyzer_name)()
    analyzer._was_get_df_called = True  # pylint: disable=protected-access  (it is only inspected)
    names = set(inspect.signature(analyzer.plan).parameters)
    names |= {f.name for f in dataclasses.fields(enb.analysis._plotjob.PlotConfig)}
    names |= set(enb.analysis._plotjob.DATA_SIDE_OPTIONS)
    names |= {f.name for f in dataclasses.fields(enb.analysis._plotjob.FacetConfig)}
    names |= {"output_analysis_dir", "facet_by", "facet_order", "max_facet_count", "group_layout", "group_label_separator"}
    names |= {n for n in dir(analyzer) if not n.startswith("_") and not callable(getattr(analyzer, n, None))}
    names -= {"self", "full_df", "target_columns", "group_by", "reference_group", "kwargs", "render_kwargs"}
    return frozenset(names)


#: Options of the analyzers that a plot specification decides on its own: given by the user, they would have no effect
_SET_BY_THE_PLOT = {
    "selected_render_modes": "the kind of plot is the class that you use (e.g. enb.Boxplot, enb.Histogram, enb.CDF).",
    "column_to_properties": "enb takes the properties of the columns from the table.",
}


_FIGURE_OPTIONS_OF_3D = ("semilog_y", "show_subgrid", "subgrid_alpha", "x_tick_label_angle", "left_y_label",
                         "vary_line_styles", "force_monochrome_group", "group_row_margin", "marker_by_group_name",
                         "grouped_legend", "row_clusters", "show_grid", "grid_alpha", "tick_direction")
_SCALAR_STD_AND_SIZE = ("show_individual_samples", "main_marker_size", "secondary_alpha", "secondary_marker_size",
                        "secondary_line_width")

#: Options that a kind of plot accepts but that have no effect on it, by (analyzer name, render mode): giving them a
#: value other than their default is an error (before, they were silently ignored)
_NO_EFFECT = {
    ("TwoNumericAnalyzer", "scatter"): ("main_line_width", "average_identical_x"),
    ("TwoNumericAnalyzer", "line"): ("show_x_std", "show_y_std", "show_individual_samples", "show_linear_regression",
                                      "secondary_alpha", "secondary_marker_size", "secondary_line_width"),
    ("DictNumericAnalyzer", "line"): ("show_x_std", "secondary_line_width", "secondary_marker_size"),
    ("ScalarNumericAnalyzer", "boxplot"): ("show_x_std", "y_min", "y_max", "y_tick_list", "y_tick_label_list",
                                           "common_group_scale"),
    ("ScalarNumericAnalyzer", "histogram"): ("show_individual_samples", "secondary_alpha", "secondary_marker_size",
                                             "secondary_line_width"),
    ("ScalarNumericAnalyzer", "cdf"): _SCALAR_STD_AND_SIZE + ("show_x_std", "common_group_scale"),
    ("ScalarNumericAnalyzer", "hbar"): ("show_individual_samples", "main_marker_size", "show_x_std", "y_min",
                                        "y_max", "y_tick_list", "y_tick_label_list", "common_group_scale"),
    ("ScalarNumeric2DAnalyzer", "colormap"): ("show_subgrid", "subgrid_alpha", "x_tick_label_angle"),
    ("ScalarNumeric3DAnalyzer", "surface"): _FIGURE_OPTIONS_OF_3D,
    ("ScalarNumeric3DAnalyzer", "contour"): _FIGURE_OPTIONS_OF_3D,
    ("ScalarNumericJointAnalyzer", "table"): (
        "show_grid", "show_subgrid", "grid_alpha", "subgrid_alpha", "tick_direction", "legend_position",
        "x_min", "x_max", "y_min", "y_max", "semilog_y", "x_tick_list", "x_tick_label_list", "y_tick_list",
        "y_tick_label_list", "vary_line_styles", "show_count", "show_global", "latex_decimal_count"),
}
#: Options that the plots of a grid of panels (`facet_by`) accept but do not use
_NO_EFFECT_IN_FACETS = ("combine_groups", "group_row_margin", "left_y_label", "title_y", "marker_by_group_name",
                        "grouped_legend", "row_clusters")


def _default_of(analyzer_name: str, name: str):
    """The value that an option has when it is not given (the one of the analyzer, else of the figure)."""
    import enb.analysis._plotjob  # pylint: disable=import-outside-toplevel
    analyzer = getattr(enb.analysis, analyzer_name)()
    analyzer._was_get_df_called = True  # pylint: disable=protected-access  (it is only inspected)
    if hasattr(analyzer, name) and not callable(getattr(analyzer, name)):
        return getattr(analyzer, name)
    for field in dataclasses.fields(enb.analysis._plotjob.PlotConfig):
        if field.name == name:
            return field.default
    return None


class PlotSpec:
    """What to plot: the columns, how to group them and the options of the plot. Subclasses are the kinds of plot
    (:class:`Scatter`, :class:`Line`, :class:`Boxplot`, :class:`Histogram`, :class:`CDF`, :class:`Bars`, :class:`Colormap`,
    :class:`Surface`, :class:`Contour`, :class:`Table`, :class:`DictLine`). Any other keyword is an option of the
    analyzer or of the figure (e.g.
    `legend_column_count=3`). Two keywords add things to the figure: `extra=` is one or a list of the elements of
    :mod:`enb.analysis.draw` (e.g. `enb.analysis.draw.HorizontalLine(1.0)`, `enb.analysis.draw.ScatterData(x_values=[1], y_values=[2])`)
    that are drawn in every subplot, and `modify=` is a function that is called with every matplotlib axes of the
    figure when it is done, to do anything else (`lambda ax: ax.annotate(...)`)."""

    #: Name of the analyzer class (in enb.analysis) and render mode that draw this kind of plot
    analyzer_name = "ScalarNumericAnalyzer"
    render_mode = None
    #: Number of columns that the spec takes: 1 (each is plotted on its own), 2 (x, y) or 3 (x, y, color)
    column_count = 1

    def __init__(self, *columns: str | Sequence[str],
                 group_by: str | Sequence[str] | Sequence[TaskFamily] | Callable | None = None,
                 baseline: Hashable | None = None, where: str | Callable[[pd.DataFrame], pd.DataFrame] | None = None,
                 facet_by: str | None = None, name: str | None = None, **options) -> None:
        """
        :param name: if not None, a name for this plot: its files go to a folder with that name inside the plots and
          analysis folders of the script. Plots whose files would otherwise have the same name (e.g., that differ only
          in `where` or in the transformation) get a folder automatically, so that none overwrites another.
        :param columns: names of the column(s) to plot.
        :param group_by: name of the column that defines the groups (e.g. "task_label").
        :param baseline: name of the group that the others are compared to.
        :param where: a pandas query string or a function DataFrame -> DataFrame that selects the rows of this plot.
        :param facet_by: name of a column: the figure is then a grid of panels, one for each of its values, each
          with the groups (series) of `group_by`, e.g. ``enb.Line("bpp", "psnr", group_by="codec", facet_by="corpus")``.
          The groups have the same color and marker in all panels, the axes are shared and there is one legend
          above the panels. Its options (keywords, with the other options): `facet_columns` (panels per row;
          default, the smaller of the number of panels and 3), `share_x` and `share_y` (default True),
          `panel_labels` (True for "(a) corpus = X", a format string with the fields `letter`, `index`, `value` and
          `column`, a function value -> title, or False), `facet_order` (list with the order of the panel values;
          default, natural order) and `facet_legend` ("shared", "each" or None). At most 12 panels.
        :param options: other options of the analyzer or of the figure.
        """
        if not columns:
            raise ValueError(f"{type(self).__name__} needs at least one column.")
        if self.column_count > 1 and len(columns) != self.column_count:
            raise ValueError(f"{type(self).__name__} takes exactly {self.column_count} columns, got {len(columns)}.")
        self.columns = list(columns)
        # Plain names for the two ways of adding things to a plot (see the class docstring)
        if "extra" in options:
            extra = options.pop("extra")
            options["extra_plds"] = [extra] if hasattr(extra, "render") else list(extra)
        if "modify" in options:
            options["modify_axes"] = options.pop("modify")
        self.group_by, self.baseline, self.where, self.options = group_by, baseline, where, options
        self.facet_by = facet_by
        if name is not None and not (isinstance(name, str) and name and os.sep not in name and name not in (".", "..")):
            raise ValueError(f"The name of a plot must be a non-empty file name (no path separators), not {name!r}.")
        self.name = name

    def group_columns(self) -> list[str]:
        """The names of the columns that `group_by` refers to (none if it is a function or task families)."""
        if isinstance(self.group_by, str):
            return [self.group_by]
        if isinstance(self.group_by, (list, tuple)) and all(isinstance(g, str) for g in self.group_by):
            return list(self.group_by)
        return []

    def signature(self) -> tuple:
        """What determines the default name of the files of the plot: two plots with the same signature would write
        the same files."""
        return (self.analyzer_name, self.render_mode, tuple(map(str, self.columns)), repr(self.group_by),
                repr(self.baseline), repr(self.facet_by))

    def unknown_options(self) -> list[str]:
        """The options of this plot that no analyzer or figure understands, as a list of error messages."""
        known = known_plot_options(self.analyzer_name)
        found = []
        for name in self.options:
            if name in _SET_BY_THE_PLOT:
                found.append(f"{type(self).__name__}: the option {name!r} cannot be given, {_SET_BY_THE_PLOT[name]}")
            elif name not in known:
                found.append(f"{type(self).__name__}: unknown option {name!r}.{_did_you_mean(name, known)}")
        found.extend(self.options_without_effect())
        return found

    def options_without_effect(self) -> list[str]:
        """The options of this plot that are known but that this kind of plot does not use, as error messages (an
        option with the value that it has by default is not reported)."""
        found = []
        kind = (self.analyzer_name, self.render_mode)
        listed = set(_NO_EFFECT.get(kind, ()))
        if self.facet_by is not None:
            listed |= set(_NO_EFFECT_IN_FACETS)
        if kind != ("ScalarNumericJointAnalyzer", "table"):
            listed.add("global_group_name")
        if self.render_mode in ("scatter", "line") and self.analyzer_name == "TwoNumericAnalyzer":
            listed.add("show_count")
        if kind in (("ScalarNumericAnalyzer", "boxplot"), ("ScalarNumericAnalyzer", "hbar"),
                    ("ScalarNumericAnalyzer", "cdf")):
            listed.add("combine_groups")
        for name in sorted(listed & set(self.options)):
            value = self.options[name]
            if name == "combine_groups" and self.facet_by is None:
                # These plots always draw the groups in one subplot, whatever the default of the analyzer
                if value:
                    continue
            elif _safe_equal(value, _default_of(self.analyzer_name, name)):
                continue
            where = "plots with facet_by" if self.facet_by is not None and name in _NO_EFFECT_IN_FACETS \
                else f"{type(self).__name__} plots"
            found.append(f"{type(self).__name__}: the option {name!r} has no effect on {where}; remove it (or use "
                         f"another kind of plot).")
        if self.options.get("show_reference_group") is False and self.baseline is None:
            found.append(f"{type(self).__name__}: show_reference_group has no effect without a baseline.")
        return found

    @property
    def target_columns(self) -> list:
        return [tuple(self.columns)] if self.column_count > 1 else list(self.columns)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({', '.join(repr(c) for c in self.columns)})"


class Scatter(PlotSpec):
    """Two columns against each other, with a color per group."""
    analyzer_name, render_mode, column_count = "TwoNumericAnalyzer", "scatter", 2


class Line(PlotSpec):
    """Two columns, joined by lines, one line per group."""
    analyzer_name, render_mode, column_count = "TwoNumericAnalyzer", "line", 2


class DictLine(PlotSpec):
    """A column whose cells are dictionaries (declare it with `enb.tables.ColumnProperties(name, has_dict_values=True)`)
    of numbers: the value of each key, one line per group (the average of the dictionaries of the group)."""
    analyzer_name, render_mode = "DictNumericAnalyzer", "line"


class Boxplot(PlotSpec):
    """The distribution of a column per group, as boxplots."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "boxplot"


class Histogram(PlotSpec):
    """The distribution of a column, per group."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "histogram"


class CDF(PlotSpec):
    """The empirical cumulative distribution of a column (fraction of the samples that are at most each value),
    one curve per group, all in the same subplot."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "cdf"


class Bars(PlotSpec):
    """The mean of a column per group, as horizontal bars."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "hbar"


class Colormap(PlotSpec):
    """A column (the third) as a function of two others (x, y), as a colormap."""
    analyzer_name, render_mode, column_count = "ScalarNumeric2DAnalyzer", "colormap", 3


class Surface(PlotSpec):
    """A numeric column (the third) over two continuous numeric columns (x, y), in a 3D axes. The samples can be
    scattered (they are triangulated) or on a grid. Options: `kind` ("surface", "wireframe" or "scatter"), `elev` and
    `azim` (point of view in degrees), `z_min` and `z_max`, `alpha`, `color_map`; with `group_by`, the surfaces of
    the groups share the axes with transparency (`combine_groups=False` gives a panel per group)."""
    analyzer_name, render_mode, column_count = "ScalarNumeric3DAnalyzer", "surface", 3


class Contour(PlotSpec):
    """Iso-lines of a numeric column (the third) over two continuous numeric columns (x, y), with the value written
    on each line: e.g. an efficiency profile that depends on two variables. The samples can be scattered (they are
    triangulated) or on a grid. Options: `levels` (a number, or the list of z values), `filled=True` (colored regions
    and a color bar), `label_levels`, `label_format`, `show_points`, `z_min`, `z_max`, `color_map`; with `group_by`,
    the lines of each group have a color (filled contours take a panel per group)."""
    analyzer_name, render_mode, column_count = "ScalarNumeric3DAnalyzer", "contour", 3


class JointTable(PlotSpec):
    """Summary tables (csv and LaTeX) of the columns, per group."""
    analyzer_name, render_mode, column_count = "ScalarNumericJointAnalyzer", "table", 3


# ---------------------------------------------------------------------------------------------------------------
# Analysis

def _without_function(column: ColumnProperties) -> ColumnProperties:
    """A copy of the ColumnProperties without the function that computes the column."""
    import copy
    column = copy.copy(column)
    column.fun = None
    return column


class _NotSent:
    """Stands for a declarative object that was found in the globals of a script when a worker process received a
    function of that script (workers only need the functions, never the analyses or datasets)."""

    def __getattr__(self, name: str) -> NoReturn:
        raise AttributeError(f"This is not the object that you declared: enb does not send analyses or datasets to the "
                             f"worker processes, and there is no {name!r} here. Use them in the main process only.")

    def __repr__(self) -> str:
        return "<declarative object that was not sent to a worker process>"


def _not_sent() -> _NotSent:
    return _NotSent()


class Analysis:
    """The plots of an experiment (or of any DataFrame), declared one by one and drawn together, in one parallel batch.

    The table comes from the `experiment` (its `get_df()` is called the first time it is needed, unless you already
    called it: then that result is used) or from the `df` argument. Named transformations
    (:meth:`transform`) are plain functions DataFrame -> DataFrame that plots select with ``transform="name"``.
    """

    def __init__(self, experiment: Table | None = None, df: pd.DataFrame | None = None,
                 style: str | list[str] | tuple[str, ...] | None = None) -> None:
        """
        :param experiment: the table whose `get_df()` provides the data (an Experiment or any Table).
        :param df: a DataFrame to use instead (e.g., after your own processing with pandas).
        :param style: name of a matplotlib style for all the plots (e.g. "ieee").
        """
        if experiment is None and df is None:
            raise ValueError("An Analysis needs an experiment or a DataFrame.")
        self.experiment = experiment
        self._df = df
        self.style = style
        self.transforms = {}
        self.plots = []
        self._ran = 0  # how many of the plots have been drawn already
        self._folders = []  # the output folder (None: the default one) of each plot drawn
        self.requests = []
        with _stages._lock:
            _stages._registry["analyses"].append(self)

    def __copy__(self) -> NoReturn:
        raise TypeError("An Analysis cannot be copied: declare another one with enb.Analysis(...) and add its plots.")

    def __deepcopy__(self, memo: dict):
        return self.__copy__()

    def __reduce__(self) -> tuple[Callable[[], _NotSent], tuple]:
        # The analysis refers to the experiment, whose columns are functions of the script: serializing the globals
        # of the script (which workers do for those functions) would otherwise recurse through it.
        return _not_sent, ()

    @property
    def df(self) -> pd.DataFrame:
        """The table to plot, before any transformation."""
        if self._df is None:
            experiment = self.experiment
            # The table remembered by a get_df() of the experiment is used unless its class defines its own get_df
            # (which may return something else than the table that this one remembered)
            wrapped = getattr(type(experiment).get_df, "_enb_declarative", False) if hasattr(experiment, "get_df") else False
            self._df = getattr(experiment, "_enb_last_df", None) if wrapped else None
            if self._df is None:
                self._df = experiment.get_df()
        return self._df

    @df.setter
    def df(self, value: pd.DataFrame | None) -> None:
        self._df = value

    @property
    def done(self) -> bool:
        """True if every plot declared so far has been drawn (plots declared later are drawn by the next run)."""
        return self._ran >= len(self.plots)

    @done.setter
    def done(self, value: bool) -> None:
        self._ran = len(self.plots) if value else 0

    def available_columns(self) -> list[str] | None:
        """The names of the columns of the table to plot, or None if they cannot be known without computing it."""
        if self._df is not None:
            return list(self._df.columns)
        experiment = self.experiment
        joined = getattr(experiment, "joined_column_to_properties", None)
        properties = joined if joined is not None else getattr(experiment, "column_to_properties", None)
        if properties is None:
            return None
        names = list(properties)
        names.extend(c for c in ("index", "row_created", "row_updated") if c not in names)
        return names

    def problems(self, spec: PlotSpec, transform: _Step | Sequence[_Step] | None = None) -> list[str]:
        """The mistakes that can be found in a plot without computing anything: unknown options, and columns that the
        table does not have (only when no transformation can have added them)."""
        found = spec.unknown_options()
        columns = self.available_columns()
        if columns is not None and not transform:
            wanted = [c for column in spec.columns for c in ([column] if isinstance(column, str) else column)]
            wanted += spec.group_columns() + ([spec.facet_by] if isinstance(spec.facet_by, str) else [])
            for column in dict.fromkeys(wanted):
                if column not in columns:
                    found.append(f"{type(spec).__name__}: {column!r} is not a column of the table.{_did_you_mean(column, columns)}")
        return found

    def transform(self, name: str, function: Callable[[pd.DataFrame], pd.DataFrame]) -> Analysis:
        """Register a function DataFrame -> DataFrame under a name, to be selected by plots with `transform=name`."""
        if not callable(function):
            raise TypeError(f"The transform {name!r} must be a function DataFrame -> DataFrame.")
        self.transforms[name] = function
        return self

    @staticmethod
    def _steps(transform: _Step | Sequence[_Step] | None) -> list[_Step]:
        """The steps of a `transform` argument as a list: a name, a function DataFrame -> DataFrame, or a list of them."""
        if transform is None:
            return []
        return [transform] if isinstance(transform, str) or callable(transform) else list(transform)

    def _function_of(self, step: _Step) -> Callable[[pd.DataFrame], pd.DataFrame]:
        """The function of a transformation step: the step itself if it is a function, else the registered one."""
        if callable(step):
            return step
        try:
            return self.transforms[step]
        except KeyError:
            raise KeyError(f"No transform named {step!r}; the registered ones are "
                           f"{', '.join(repr(t) for t in self.transforms) or 'none'}. "
                           f"You can also pass a function: transform=lambda df: df[...]") from None

    def get_df(self, transform: _Step | Sequence[_Step] | None = None) -> pd.DataFrame:
        """The table after the transformation(s), in order (`transform`: a registered name, a function
        DataFrame -> DataFrame, or a list of them)."""
        df = self.df
        for step in self._steps(transform):
            df = self._function_of(step)(df)
        return df

    def plot(self, spec: PlotSpec, transform: _Step | Sequence[_Step] | None = None) -> Analysis:
        """Add a plot (a :class:`PlotSpec`) to the analysis. `transform`: what is applied to the table before this
        plot: the name of a registered transformation, a function DataFrame -> DataFrame (e.g.
        ``transform=lambda df: df[df.size > 100]``), or a list of them."""
        if not isinstance(spec, PlotSpec):
            raise TypeError(f"Expected a plot such as enb.Scatter(...), not {spec!r}.")
        for step in self._steps(transform):
            if not callable(step) and step not in self.transforms:
                raise KeyError(f"No transform named {step!r}; register it with analysis.transform({step!r}, function), "
                               f"or pass a function.")
        errors = self.problems(spec, transform)
        if errors:
            raise ValueError("\n".join(errors))
        self.plots.append((spec, transform))
        return self

    def run(self) -> list[PlotRequest]:
        """Draw the plots that have not been drawn yet: compute the table if needed, plan the figures and render them
        in one batch. Plots declared after a previous run are drawn by the next one."""
        _stages.stop_if_checking()
        pending = self.plots[self._ran:]
        if not pending:
            return self.requests
        analyzers = []
        properties = getattr(self.experiment, "column_to_properties", None)
        if properties is not None:
            # Plots need labels and limits, not the functions that compute the columns (whose globals may be the
            # whole script, and would be sent to every worker with each figure)
            properties = {name: _without_function(column) for name, column in properties.items()}
        base_plot_dir, base_analysis_dir = options.plot_dir, options.analysis_dir
        for spec, transform in pending:
            df = self.get_df(transform)
            if spec.where is not None:
                df = spec.where(df) if callable(spec.where) else df.query(spec.where)
            analyzer = getattr(enb.analysis, spec.analyzer_name)()
            render_kwargs = {}
            for key, value in spec.options.items():
                # The figure size is always an option of the figure: the attribute of the analyzer is only the default
                # of the plots that do not give it
                if (hasattr(analyzer, key) and not callable(getattr(analyzer, key))
                        and key not in _OPTIONS_OF_THE_FIGURE):
                    setattr(analyzer, key, value)
                else:
                    render_kwargs[key] = value
            if self.style:
                render_kwargs.setdefault("style_list", list(self.style) if isinstance(self.style, (list, tuple))
                                         else [self.style])
            if spec.facet_by is not None:
                render_kwargs["facet_by"] = spec.facet_by
            folder = self._output_folder(spec, transform)
            self._folders.append(folder)
            if folder:
                render_kwargs.setdefault("output_plot_dir", os.path.join(base_plot_dir, folder))
                render_kwargs.setdefault("output_analysis_dir", os.path.join(base_analysis_dir, folder))
            self.requests.append(analyzer.plan(
                full_df=df, target_columns=spec.target_columns, group_by=spec.group_by,
                reference_group=spec.baseline, selected_render_modes=[spec.render_mode],
                column_to_properties=properties, **render_kwargs))
            analyzers.append(analyzer)
        self._ran = len(self.plots)
        if analyzers:
            enb.analysis.render_all(analyzers)
        return self.requests

    @staticmethod
    def _assign_folder(spec: PlotSpec, transform: _Step | Sequence[_Step] | None,
                       taken_by_signature: dict[tuple, set]) -> str | None:
        """The subfolder of the plots and analysis folders for a plot, given the folders that earlier plots with the same
        files took (`taken_by_signature`, updated): its `name`, None for the first plot with those files, else the name
        of its transformation or a number."""
        if spec.name:
            return spec.name
        label = "_".join(step if isinstance(step, str) else getattr(step, "__name__", "") for step in
                         Analysis._steps(transform)).replace("<lambda>", "").strip("_") or None
        taken = taken_by_signature.setdefault(spec.signature(), set())
        if None not in taken:
            taken.add(None)
            return None
        folder, number = label or "2", 2
        while folder in taken:
            number += 1
            folder = f"{label or ''}_{number}" if label else str(number)
        taken.add(folder)
        return folder

    def _output_folder(self, spec: PlotSpec, transform: _Step | Sequence[_Step] | None) -> str | None:
        """The folder that :meth:`_assign_folder` gives to a plot that is about to be drawn (it keeps what each plot of
        the script took, so that none of them overwrites another)."""
        with _stages._lock:
            folder = self._assign_folder(spec, transform, _stages._registry.setdefault("output_folders", {}))
        if folder and not spec.name:
            enb.logger.info(f"{spec!r} has the same files as an earlier plot: its files go to the folder {folder!r}. "
                            f"Give the plot a name= to choose it.")
        return folder

    def _planned_files(self) -> list[tuple[PlotSpec, str | None, list[str]]]:
        """For each plot, in the order of `plots`: `(spec, folder, pdf paths)`, where `folder` is the subfolder of the
        plots and analysis folders that the plot uses (None if it has none), without drawing anything."""
        with _stages._lock:
            taken = {signature: set(folders) for signature, folders in _stages._registry.get("output_folders", {}).items()}
        found = []
        for number, (spec, transform) in enumerate(self.plots):
            if number < len(self._folders):
                folder = self._folders[number]  # drawn already: the folder it got is known
            else:
                folder = self._assign_folder(spec, transform, taken)
            analyzer = getattr(enb.analysis, spec.analyzer_name)()
            analyzer._was_get_df_called = True  # pylint: disable=protected-access
            plot_dir = os.path.join(options.plot_dir, folder) if folder else options.plot_dir
            found.append((spec, folder, [analyzer.get_output_pdf_path(
                column_selection=column, group_by=spec.group_by, reference_group=spec.baseline,
                output_plot_dir=plot_dir, render_mode=spec.render_mode) for column in spec.target_columns]))
        return found

    def figure_paths(self) -> list[list[str]]:
        """The PDF files that :meth:`run` writes for each plot (a list of lists, in the order of `plots`), without
        drawing anything. The PNG of each figure is written next to it."""
        return [paths for _, _, paths in self._planned_files()]

    def report_plots(self) -> list[dict[str, Any]]:
        """What each plot writes, as the data that `enb report` needs (absolute paths, whether they exist or not): a
        list, in the order of `plots`, of dicts with the `title` of the plot (its name, or the plot itself), its
        `analyzer`, `columns` (a text), `group_by`, `folder`, its `figures` (one dict per figure, with its `title` and
        `pdf`) and its `tables` (one dict, with its `title` and the `tex` of its analysis table)."""

        def column_text(column: object) -> str:
            return " vs ".join(map(str, column)) if isinstance(column, (tuple, list)) else str(column)

        plots = []
        for spec, folder, paths in self._planned_files():
            title = spec.name or repr(spec)
            figures = [dict(title=title if len(paths) == 1 else f"{title}: {column_text(column)}", pdf=pdf)
                       for column, pdf in zip(spec.target_columns, paths)]
            tables = []
            if options.analysis_dir:
                analyzer = getattr(enb.analysis, spec.analyzer_name)()
                analyzer._was_get_df_called = True  # pylint: disable=protected-access
                analysis_dir = os.path.join(options.analysis_dir, folder) if folder else options.analysis_dir
                tex = analyzer.get_output_pdf_path(
                    column_selection=spec.target_columns, group_by=spec.group_by, reference_group=spec.baseline,
                    output_plot_dir=analysis_dir, render_mode=spec.render_mode)[:-len(".pdf")] + ".tex"
                tables.append(dict(title=f"{title} (table)", tex=tex))
            group_by = spec.group_by if isinstance(spec.group_by, str) else ", ".join(spec.group_columns()) or None
            plots.append(dict(title=title, analyzer=spec.analyzer_name, columns=", ".join(
                column_text(c) for c in spec.target_columns), group_by=group_by, folder=folder, figures=figures,
                              tables=tables))
        return plots
