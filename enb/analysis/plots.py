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
    # several plots in one figure
    analysis.plot(enb.analysis.Grid([[enb.analysis.Image("preview_path", where="psnr > 40"),
                                      enb.analysis.Line("bpp", "psnr", group_by="codec")]]))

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
import re

import enb
from enb import _stages
from enb import _platform
from enb.config import options
from enb.analysis import _inputs, _naming
from enb.analysis._inputs import BOOL, DICT, LIST, NUMBER, TEXT, InputTypeError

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
    names |= {"output_analysis_dir", "facet_by", "facet_order", "max_facet_count", "group_layout", "group_label_separator",
              "weight_by", "weight_mode"}
    names |= {n for n in dir(analyzer) if not n.startswith("_") and not callable(getattr(analyzer, n, None))}
    names -= {"self", "full_df", "target_columns", "group_by", "reference_group", "kwargs", "render_kwargs"}
    return frozenset(names)


#: Options of the analyzers that a plot specification decides on its own: given by the user, they would have no effect
_SET_BY_THE_PLOT = {
    "selected_render_modes": "the kind of plot is the class that you use (e.g. enb.Boxplot, enb.Histogram, enb.CDF).",
    "column_to_properties": "enb takes the properties of the columns from the table.",
    "modify": "it was removed: use extra=enb.analysis.Custom(function).",
    "modify_axes": "it was removed from the plots: use extra=enb.analysis.Custom(function).",
}


_FIGURE_OPTIONS_OF_3D = ("semilog_y", "show_subgrid", "subgrid_alpha", "x_tick_label_angle", "left_y_label",
                         "vary_line_styles", "force_monochrome_group", "group_row_margin", "marker_by_group_name",
                         "grouped_legend", "row_clusters", "show_grid", "grid_alpha", "tick_direction")
_SCALAR_STD_AND_SIZE = ("show_individual_samples", "main_marker_size", "secondary_alpha", "secondary_marker_size",
                        "secondary_line_width")

#: Options that a kind of plot accepts but that have no effect on it, by (analyzer name, render mode): giving them a
#: value other than their default is an error (before, they were silently ignored)
_NO_EFFECT = {
    ("TwoNumericAnalyzer", "scatter"): ("main_line_width", "average_identical_x", "targets", "tolerance",
                                        "target_param"),
    # (Line.options_without_effect removes from these what the plot does use)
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
    """What to plot: the columns, how to group them and the options of the plot. Subclasses are the kinds of plot, each
    named after what it draws (:class:`Scatter`, :class:`Line`, :class:`MeanBars`, :class:`Boxplot`,
    :class:`Histogram`, :class:`CDF`, :class:`Colormap`, :class:`Surface`, :class:`Contour`, :class:`JointTable`,
    :class:`Image`, :class:`Grid`). Each one accepts some types of cells (numbers, true/false, text, lists,
    dictionaries, pictures) and refuses the others with an error. Any other keyword is an option of the analyzer or of
    the figure (e.g. `legend_column_count=3`). `extra=` adds one or a list of the elements of
    :mod:`enb.analysis.draw` to every subplot, e.g. `enb.analysis.HorizontalLine(1.0)`, `enb.analysis.Callout("max")`
    or `enb.analysis.Custom(function)`, which calls a function of yours with the matplotlib axes. Several plots can be
    put in one figure with :class:`Grid`."""

    #: Name of the analyzer class (in enb.analysis) and render mode that draw this kind of plot (of numbers)
    analyzer_name = "ScalarNumericAnalyzer"
    render_mode = None
    #: Number of columns that the spec takes: 1 (each is plotted on its own), 2 (x, y) or 3 (x, y, color)
    column_count = 1
    #: Attributes of the analyzer that this kind of plot sets, unless given as options
    analyzer_defaults = {}
    #: Only Scatter draws linear fits (see its documentation)
    fit = False
    show_r = False
    #: The parameters of the plot that say how to read the cells (those given), see input_parameters()
    inputs: dict = {}

    def __init__(self, *columns: str | Sequence[str],
                 group_by: str | Sequence[str] | Sequence[TaskFamily] | Callable | None = None,
                 baseline: Hashable | None = None, where: str | Callable[[pd.DataFrame], pd.DataFrame] | None = None,
                 facet_by: str | None = None, name: str | None = None, x_label: str | None = None,
                 y_label: str | None = None, **options) -> None:
        """
        :param name: if not None, the name of the files of this plot (without extension), in the plots folder of the
          script (and in the analysis folder, for its tables). By default the name says what is plotted, e.g.
          ``line_psnr_vs_bpp_by_codec``; plots that would write the same file (e.g., that differ only in `where`) get
          what tells them apart added to it.
        :param x_label: label of the x axis (by default, that of the column).
        :param y_label: label of the y axis (by default, that of the column).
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
        :param options: other options of the analyzer or of the figure. `show_count=True` or `False` writes, or not,
          the number of rows of each group after its name in the legend or the row labels, e.g. "A (369)", in
          every kind of plot that has groups (with `facet_by`, the rows of the group in all the panels). When it is
          not given, :class:`Scatter` and :class:`Line` of two columns and the plots with `facet_by` do not show it
          and the others do.
        """
        if not columns:
            raise ValueError(f"{type(self).__name__} needs at least one column.")
        if self.column_count > 1 and len(columns) != self.column_count:
            raise ValueError(f"{type(self).__name__} takes exactly {self.column_count} columns, got {len(columns)}.")
        self.columns = list(columns)
        # A plain name for the way of adding things to a plot (see the class docstring)
        if "extra" in options:
            extra = options.pop("extra")
            options["extra_plds"] = [extra] if hasattr(extra, "render") else list(extra)
        self.group_by, self.baseline, self.where, self.options = group_by, baseline, where, options
        self.facet_by = facet_by
        self.name = _check_name(name)
        self.x_label, self.y_label = x_label, y_label

    def input_parameters(self, **parameters) -> None:
        """Keep the parameters that say how the cells are read (mode=, order=...) that were given."""
        self.inputs = {name: value for name, value in parameters.items() if value is not None}

    def group_columns(self) -> list[str]:
        """The names of the columns that `group_by` refers to (none if it is a function or task families)."""
        if isinstance(self.group_by, str):
            return [self.group_by]
        if isinstance(self.group_by, (list, tuple)) and all(isinstance(g, str) for g in self.group_by):
            return list(self.group_by)
        return []

    def unknown_options(self) -> list[str]:
        """The options of this plot that no analyzer or figure understands, as a list of error messages."""
        known = known_plot_options(self.analyzer_name)
        found = []
        for name in self.options:
            if name in _SET_BY_THE_PLOT:
                found.append(f"{type(self).__name__}: the option {name!r} cannot be given, {_SET_BY_THE_PLOT[name]}")
            elif name not in known:
                found.append(f"{type(self).__name__}: unknown option {name!r}.{_did_you_mean(name, known)}")
        if self.analyzer_name == "TwoNumericAnalyzer":
            from enb.analysis.analyzers import _spread  # pylint: disable=import-outside-toplevel
            found.extend(f"{type(self).__name__}: {error}" for error in _spread.option_errors(self.options))
        found.extend(self.options_without_effect())
        found.extend(self._splits_errors())
        return found

    def _splits_errors(self) -> list[str]:
        """The problems of the `splits` option of this plot (see :class:`AxisSplit`), as error messages: it is not a valid
        dictionary of splits, or the kind of plot (or its facets, or one subplot per group) cannot have splits yet."""
        if self.options.get("splits") is None:
            return []
        name = type(self).__name__
        try:
            enb.analysis.draw.prepare_splits(self.options["splits"])
        except (TypeError, ValueError) as ex:
            return [f"{name}: splits: {ex}"]
        if isinstance(self, (Colormap, Surface, Contour, JointTable, Image, Grid)) \
                or (isinstance(self, Histogram) and self.inputs.get("style") == "heatmap"):
            return [f"{name}: splits are not supported on this kind of plot (they are for points, lines, histograms "
                    f"and bars)."]
        if self.facet_by is not None:
            return [f"{name}: splits are not supported yet on plots with facet_by."]
        if self.group_by is not None and self.render_mode not in ("boxplot", "hbar", "cdf") \
                and not self.options.get("combine_groups", _default_of(self.analyzer_name, "combine_groups")):
            return [f"{name}: splits are not supported yet when each group has its own subplot: give "
                    f"combine_groups=True to draw all the groups in the same axes."]
        return []

    def _unused_by_kind(self) -> set[str]:
        """The names of the options that this plot does not use because of its kind."""
        unused = set(_NO_EFFECT.get((self.analyzer_name, self.render_mode), ()))
        if self.analyzer_name == "TwoNumericAnalyzer" and self.options.get("x_spread") is None \
                and self.options.get("y_spread") is None:
            unused.add("spread_clip")
        return unused

    def options_without_effect(self) -> list[str]:
        """The options of this plot that are known but that this kind of plot does not use, as error messages (an
        option with the value that it has by default is not reported)."""
        found = []
        kind = (self.analyzer_name, self.render_mode)
        listed = self._unused_by_kind()
        if self.facet_by is not None:
            listed |= set(_NO_EFFECT_IN_FACETS)
        if kind != ("ScalarNumericJointAnalyzer", "table"):
            listed.add("global_group_name")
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
        if kind == ("ScalarNumericJointAnalyzer", "table"):
            found.extend(f"{type(self).__name__}: {label!r} has no effect on {type(self).__name__} plots; remove it."
                         for label in ("x_label", "y_label") if getattr(self, label) is not None)
        return found

    @property
    def target_columns(self) -> list:
        return [tuple(self.columns)] if self.column_count > 1 else list(self.columns)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({', '.join(repr(c) for c in self.columns)})"

    def display_title(self, column_to_properties: Mapping[str, enb.tables.ColumnProperties] | None = None) -> str:
        """A title for people, made of the labels of the columns, such as `Psnr db vs factor, by cohort` (`y vs x` for two
        columns, the grouping with `by` and the panels of `facet_by` with `per`). It is the title of the plot in the reports
        when it has no `name`. The labels are those of the columns (the table's `ColumnProperties`, or the column name
        without underscores), so well-chosen column names give good titles."""
        label = lambda c: _title_label(column_to_properties, c)  # pylint: disable=unnecessary-lambda-assignment
        columns = [label(c) for c in self.columns]
        if len(columns) == 2:
            title = f"{columns[1]} vs {_lower_first(columns[0])}"
        else:
            title = ", ".join(columns[:-1]) + (" and " if len(columns) > 1 else "") + (columns[-1] if columns else "")
        group = _group_title(self.group_by, label)
        if group:
            title += f", by {group}"
        if self.facet_by is not None:
            title += f", per {_lower_first(label(self.facet_by))}"
        return title


class Scatter(PlotSpec):
    """Points. With two columns (x, y), one point per row: x holds numbers, true/false or text (labels), y numbers or
    true/false (see below for the options of two columns of numbers). With one column of lists or
    dictionaries, every value of every row is a point, at its position or key.
    Where positions are labels, positions or keys and several rows fall on the same spot, they are shown as countable
    blocks of dots with their number. With `fit=True` (two columns of numbers), the linear fit of the samples (of each
    group) is drawn; `show_r=True` also writes its correlation coefficient r in the legend. `order=` gives the order of
    labels (default, that of appearance).

    Options of two columns of numbers:

    - `show_x_std=True` / `show_y_std=True`: the mean of each group, with bars of one standard deviation.
    - `x_spread=` / `y_spread=`: the point of each group with bars from the smallest to the largest sample
      (`"minmax"`), from the 25% to the 75% quantile (`"iqr"`) or between a pair of quantiles (`(0.05, 0.95)`).
    - `center="median"`: the point of each group (and the one the bars go through) is the median, not the mean.
    - `spread_clip=`: where the bars that go to infinity end: a number (the upper end) or a pair (low, high). Without
      it, they go on to the edge of the axes, with an arrow head.
    - `draw_as={"Group": "markers"|"line"|"both", "*": ...}`: how each group is drawn ("markers" is the default of a
      scatter). With "line" or "both", a scatter joins the samples of the group in x order, without the mean point and
      bars of the options above. "*" is every group that is not named.
    """
    analyzer_name, render_mode, column_count = "TwoNumericAnalyzer", "scatter", 2

    def __init__(self, *columns: str, fit: bool = False, show_r: bool = False, order: Sequence | None = None,
                 **kwargs) -> None:
        if len(columns) == 1:
            self.analyzer_name, self.column_count = "CellValueAnalyzer", 1
        super().__init__(*columns, **kwargs)
        self.input_parameters(order=order)
        self.fit = bool(fit)
        self.show_r = bool(show_r)
        if self.show_r and not self.fit:
            raise ValueError("Scatter: show_r=True is the r of the linear fit, so it needs fit=True.")
        if self.fit and self.column_count == 1:
            raise ValueError("Scatter: fit=True needs two columns of numbers.")


class Line(PlotSpec):
    """Lines, one per group. With two columns (x, y), the rows are joined in x order: x holds numbers, true/false or
    text (labels), y numbers or true/false (the y of a point is then the share of true). With one column of lists or
    dictionaries (of numbers or true/false), the average per position or key over the rows that have it. `order=` gives
    the order of labels (default, that of appearance); numbers are placed at their value.

    The rows of a group with the same x make one point, at the mean of their y, with a bar for their standard
    deviation (`average_identical_x=False` joins all the rows instead). The same with text on x and with true/false
    columns; of a true/false y, the point is the share of true, without a bar.

    Options of the points (of two columns of numbers):

    - `y_spread=` (and `x_spread=`, with targets or target_param): instead of the standard deviation, bars from the
      smallest to the largest sample (`"minmax"`), from the 25% to the 75% quantile (`"iqr"`) or between a pair of
      quantiles (`(0.05, 0.95)`).
    - `center="median"`: the points are medians, not means.
    - `spread_clip=`: where the bars that go to infinity end: a number (the upper end) or a pair (low, high). Without
      it, they go on to the edge of the axes, with an arrow head.
    - `draw_as={"Group": "markers"|"line"|"both", "*": ...}`: draw each group with markers only, as a line only or with
      both (default), e.g. simulated points and a model curve. "*" is every group that is not named.

    When the x of the rows is only near the value that was aimed at (e.g., the bit rate of a lossy codec with a target
    rate), give one of these, and each group has one point per target, at the mean x and mean y of its rows, with bars
    for the standard deviation of both:

    - `targets=[0.5, 1, 2]` and `tolerance=`: the point of a target gathers the rows whose x is within the tolerance:
      a number in the units of x (0.1), or a percentage of each target ("10%").
    - `target_param="target_bpppc"`: the rows are gathered by the value of that parameter of their task (in its
      `param_dict`), or of the column of that name, whatever their x is. No tolerance; `targets=` selects values.

    Rows that are in no point and targets without rows are reported. Other options: `show_x_std` and `show_y_std`
    (bars), and `show_individual_samples=True` to also draw the rows, faintly.
    """
    analyzer_name, render_mode, column_count = "TwoNumericAnalyzer", "line", 2
    analyzer_defaults = {"average_identical_x": True, "show_individual_samples": False}

    def _with_targets(self) -> bool:
        return any(self.options.get(name) is not None for name in ("targets", "tolerance", "target_param"))

    def _of_families(self) -> bool:
        return self.group_by is not None and not isinstance(self.group_by, str) \
            and enb.analysis.is_family_grouping(self.group_by)

    def _unused_by_kind(self) -> set[str]:
        unused = super()._unused_by_kind()
        of_points = {"show_y_std", "show_individual_samples", "secondary_alpha", "secondary_marker_size",
                     "secondary_line_width"}
        if self._with_targets():
            return (unused - of_points - {"show_x_std"}) | {"average_identical_x"}
        if self._of_families():
            if any(self.options.get(name) is not None for name in ("x_spread", "y_spread")):
                return unused - {"secondary_alpha", "secondary_line_width"}
            return unused
        if self.options.get("average_identical_x", True):
            return unused - of_points
        # All the rows are joined: there are no points to compute
        return unused | {"x_spread", "y_spread", "center"}

    def unknown_options(self) -> list[str]:
        found = super().unknown_options()
        # pylint: disable=import-outside-toplevel
        from enb.analysis.analyzers import _points
        found.extend(f"{type(self).__name__}: {error}" for error in _points.option_errors(
            *(self.options.get(name) for name in ("targets", "tolerance", "target_param"))))
        if self._with_targets() and self.baseline is not None:
            found.append(f"{type(self).__name__}: baseline cannot be used with targets nor target_param.")
        if self.analyzer_name == "TwoNumericAnalyzer" and self.options.get("x_spread") is not None \
                and not self._with_targets() and not self._of_families():
            found.append(f"{type(self).__name__}: x_spread needs targets= or target_param= in a line: the rows with the "
                         f"same x are one point and have no spread in x.")
        return found

    def __init__(self, *columns: str, order: Sequence | None = None, **kwargs) -> None:
        if len(columns) == 1:
            self.analyzer_name, self.column_count = "DictNumericAnalyzer", 1
        super().__init__(*columns, **kwargs)
        self.input_parameters(order=order)


class Boxplot(PlotSpec):
    """The distribution of a column of numbers per group, as boxplots; of a column of lists or dictionaries, one box
    per position or key."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "boxplot"

    def __init__(self, *columns: str, order: Sequence | None = None, **kwargs) -> None:
        super().__init__(*columns, **kwargs)
        self.input_parameters(order=order)


class Histogram(PlotSpec):
    """The distribution of a column, per group: of numbers (in `bins=` bins, 50 by default, or bins of `bin_width=`),
    of true/false or text (each value is counted), of lists (their values are pooled) or of dictionaries.

    With dictionaries, `mode="counts"` (cells are value -> count) or `mode="pairs"` (cells are key -> value) is
    required. The rows of a group are pooled; a key missing in a row counts as 0. `show` is "frequency" (default, the
    share), "sum" or "mean" (per row). `style` is "bars" (default), "stacked" or "heatmap"; dictionaries of
    dictionaries (mode="counts") are a heatmap with the shares within each outer key. `order=` gives the order of
    labels. With `symmetric=True`, 0 is at the middle of a bin, whatever the width of the bins is."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "histogram"

    def __init__(self, *columns: str, mode: str | None = None, show: str | None = None, bins: int | None = None,
                 bin_width: float | None = None, style: str | None = None, order: Sequence | None = None,
                 symmetric: bool | None = None, **kwargs) -> None:
        super().__init__(*columns, **kwargs)
        for option, value, valid in (("mode", mode, ("counts", "pairs")), ("show", show, ("frequency", "sum", "mean")),
                                     ("style", style, ("bars", "stacked", "heatmap"))):
            if value is not None and value not in valid:
                raise ValueError(f"Histogram: {option}={value!r} is not valid; it must be one of "
                                 f"{', '.join(map(repr, valid))}.")
        if bins is not None and bin_width is not None:
            raise ValueError("Histogram: give bins= or bin_width=, not both.")
        self.input_parameters(mode=mode, show=show, bins=bins, bin_width=bin_width, style=style, order=order,
                              symmetric=symmetric)


class CDF(PlotSpec):
    """The empirical cumulative distribution of a column (fraction of the samples that are at most each value),
    one curve per group, all in the same subplot. The values of lists are pooled; dictionaries need `mode="counts"`
    (value -> count)."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "cdf"

    def __init__(self, *columns: str, mode: str | None = None, **kwargs) -> None:
        super().__init__(*columns, **kwargs)
        if mode not in (None, "counts"):
            raise ValueError(f'CDF: mode={mode!r} is not valid; dictionaries are only accepted with mode="counts".')
        self.input_parameters(mode=mode)


class MeanBars(PlotSpec):
    """The mean of a column per group, as bars with the value written: of numbers (horizontal bars), of true/false
    (the share of true), or of lists or dictionaries (the mean per position or key). `show_values=False` does not write
    the values."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "hbar"

    def __init__(self, *columns: str, order: Sequence | None = None, show_values: bool = True, **kwargs) -> None:
        super().__init__(*columns, **kwargs)
        self.input_parameters(order=order, show_values=None if show_values else False)


class Colormap(PlotSpec):
    """A column (the third) as a function of two others (x, y), as a colormap; or a column of dictionaries with (x, y)
    keys, whose values are averaged per key."""
    analyzer_name, render_mode, column_count = "ScalarNumeric2DAnalyzer", "colormap", 3

    def __init__(self, *columns: str, order: Sequence | None = None, **kwargs) -> None:
        if len(columns) == 1:
            self.analyzer_name, self.column_count = "CellValueAnalyzer", 1
        super().__init__(*columns, **kwargs)
        self.input_parameters(order=order)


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
    """Summary tables (csv and LaTeX) of a column of numbers or true/false (the share of true) by the categories of two
    others, per group."""
    analyzer_name, render_mode, column_count = "ScalarNumericJointAnalyzer", "table", 3


def _no_rows_message(spec: PlotSpec, table: pd.DataFrame) -> str:
    """Why a plot has nothing to draw: the table has no rows, or its `where=` selects none."""
    if len(table) == 0:
        return f"{type(spec).__name__} has nothing to plot: the table has no rows."
    return f"{type(spec).__name__} has nothing to plot: where={spec.where!r} selects no row of the table."


def _check_name(name: str | None) -> str | None:
    """The `name=` of a plot as the name of its files (without extension)."""
    if name is None:
        return None
    if isinstance(name, str) and name.lower().endswith((".pdf", ".png")):
        name = name[:-4]
    if not (isinstance(name, str) and name and "/" not in name and os.sep not in name and name not in (".", "..")):
        raise ValueError(f"The name of a plot must be a non-empty file name (no path separators), not {name!r}.")
    return name


class Image(PlotSpec):
    """A picture of the table: the column holds the path of an image file, or a 2D or 3D array indexed as in enb,
    [x, y] or [x, y, z] (1, 3 or 4 components). The first row is shown, or the first one selected by `where`. Alone or
    as a cell of a :class:`Grid`."""
    analyzer_name, render_mode = None, "image"
    #: The options that a picture has, besides the common arguments
    valid_options = ("plot_title", "extra_plds", "fig_width", "fig_height", "png_dpi", "style_list",
                     "output_formats", "output_plot_dir")

    def __init__(self, column: str, where: str | Callable[[pd.DataFrame], pd.DataFrame] | None = None,
                 name: str | None = None, x_label: str | None = None, y_label: str | None = None, **options) -> None:
        super().__init__(column, where=where, name=name, x_label=x_label, y_label=y_label, **options)

    def unknown_options(self) -> list[str]:
        found = []
        for option in [n for n, v in (("group_by", self.group_by), ("baseline", self.baseline),
                                      ("facet_by", self.facet_by)) if v is not None] + list(self.options):
            if option in ("modify", "modify_axes"):
                found.append(f"Image: the option {option!r} cannot be given, {_SET_BY_THE_PLOT[option]}")
            elif option not in self.valid_options:
                found.append(f"Image: the option {option!r} does not apply to pictures."
                             f"{_did_you_mean(option, self.valid_options)}")
        return found


#: Options of a plot that make no sense in a cell of a grid, because they are about the whole figure
_NOT_IN_A_GRID = ("fig_width", "fig_height", "style_list", "legend_position", "legend_column_count", "output_formats",
                  "png_dpi", "deterministic_output", "title_y", "group_row_margin", "left_y_label", "group_layout",
                  "output_plot_dir", "output_analysis_dir", "plot_config", "facet_order") \
    + ("facet_columns", "share_x", "share_y", "panel_labels", "facet_legend")


class Grid(PlotSpec):
    """Several plots in one figure, arranged as given: ``Grid([[a, b], [c, d]])`` has two rows of two plots. Shared
    axis labels and the legend appear once, and the axes are shared by the cells of a column with the same x and by
    those of a row with the same y. Each cell is an ordinary plot (with its own `where`, `group_by`, `y_max`...);
    the same group has the same color in all of them."""
    analyzer_name, render_mode = None, "grid"

    def __init__(self, rows: Sequence[Sequence[PlotSpec]], name: str | None = None, x_label: str | None = None,
                 y_label: str | None = None) -> None:
        """
        :param rows: list of rows, each a list of plots such as ``enb.analysis.Line("bpp", "psnr")``. The figure has
          as many columns as the longest row.
        :param name: name of the files of the figure (without extension); by default it says what is plotted.
        :param x_label: label of the x axis of the whole grid, written once.
        :param y_label: label of the y axis of the whole grid, written once.
        """
        # pylint: disable=super-init-not-called
        if not (isinstance(rows, (list, tuple)) and rows
                and all(isinstance(row, (list, tuple)) and row for row in rows)
                and all(isinstance(cell, PlotSpec) and not isinstance(cell, Grid) for row in rows for cell in row)):
            raise TypeError("A Grid takes a list of rows, each a list of plots, e.g. "
                            "Grid([[enb.analysis.Line('bpp', 'psnr'), enb.analysis.Image('preview')]]).")
        self.rows = [list(row) for row in rows]
        self.name = _check_name(name)
        self.x_label, self.y_label = x_label, y_label
        self.columns, self.options, self.inputs = [], {}, {}
        self.group_by = self.baseline = self.where = self.facet_by = None

    def cells(self) -> list[tuple[int, int, PlotSpec]]:
        """(row, column, plot) of every cell."""
        return [(r, c, spec) for r, row in enumerate(self.rows) for c, spec in enumerate(row)]

    def unknown_options(self) -> list[str]:
        found = []
        for row, column, spec in self.cells():
            where = f"Grid row {row + 1}, column {column + 1}: "
            problems = []
            if isinstance(spec, JointTable):
                problems.append("a table of numbers cannot be a cell of a Grid.")
            if len(spec.target_columns) != 1:
                problems.append(f"a cell shows one plot: give one {type(spec).__name__} per column.")
            if spec.name is not None:
                problems.append("cells have no name=: name the Grid.")
            if spec.facet_by is not None:
                problems.append("facet_by cannot be used in a cell: add a cell with where= for each value.")
            if spec.group_by is not None and spec.analyzer_name in ("ScalarNumeric2DAnalyzer",
                                                                   "ScalarNumeric3DAnalyzer"):
                problems.append(f"{type(spec).__name__} cells take no group_by.")
            problems.extend(f"the option {option!r} is about the whole figure and cannot be given to a cell."
                            for option in spec.options if option in _NOT_IN_A_GRID)
            if spec.options.get("combine_groups") is False:
                problems.append("the groups of a cell are always drawn together.")
            if spec.options.get("splits") is not None:
                problems.append("splits are not supported yet in the cells of a Grid.")
            found.extend(where + problem for problem in problems)
            if not problems:
                found.extend(where + problem for problem in spec.unknown_options())
        return found

    @property
    def target_columns(self) -> list:
        return [None]

    def __repr__(self) -> str:
        return "Grid([" + ", ".join("[" + ", ".join(map(repr, row)) + "]" for row in self.rows) + "])"

    def display_title(self, column_to_properties: Mapping[str, enb.tables.ColumnProperties] | None = None) -> str:
        """The titles of the first cells of the grid, e.g. `Grid of 4 plots: Psnr vs bpp; Time`."""
        titles = [cell.display_title(column_to_properties) for _, _, cell in self.cells()]
        shown = "; ".join(titles[:2]) + ("; ..." if len(titles) > 2 else "")
        return f"Grid of {len(titles)} plots: {shown}"


# ---------------------------------------------------------------------------------------------------------------
# Titles for people

def _lower_first(text: str) -> str:
    """`text` with a lowercase first letter, unless its first word is an acronym or a unit (`PSNR`, `KiB`, `Hz`: a word of
    :data:`enb.tables.DISPLAY_WORDS`, or one with a capital letter after the first one)."""
    first = re.split(r"[\s,;:()\[\]/-]", text, maxsplit=1)[0]
    if len(text) > 1 and text[:2].isupper() or first in enb.tables.columns.DISPLAY_WORDS.values() or first[1:] != first[1:].lower():
        return text
    return text[:1].lower() + text[1:]


def _title_label(column_to_properties: Mapping[str, enb.tables.ColumnProperties] | None, column: object) -> str:
    """The label of a column for a title: that of its properties, or its name made readable."""
    from enb.analysis.analyzers.base import _column_label  # pylint: disable=import-outside-toplevel
    if not isinstance(column, str):
        return str(column)
    label = _column_label(column_to_properties, column)
    return label or column


def _group_title(group_by: object, label) -> str:
    """The grouping of a plot as words (`cohort`, `kind and codec`, `family`); empty if there is no grouping."""
    if group_by is None:
        return ""
    if isinstance(group_by, str):
        return "task" if group_by == "task_label" else _lower_first(label(group_by))
    if enb.analysis.is_family_grouping(group_by):
        return "family"
    if isinstance(group_by, (list, tuple)) and all(isinstance(g, str) for g in group_by):
        names = [_lower_first(label(g)) for g in group_by]
        return ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1]
    return ""


# ---------------------------------------------------------------------------------------------------------------
# Names of the files

def _group_words(group_by: object) -> str:
    """The grouping of a plot, as words of a file name."""
    if group_by is None:
        return ""
    if isinstance(group_by, str):
        return _naming.slug(group_by)
    if enb.analysis.is_family_grouping(group_by):
        return "family"
    if isinstance(group_by, (list, tuple)) and all(isinstance(g, str) for g in group_by):
        return "_".join(map(_naming.slug, group_by))
    return (_naming.function_name(group_by) if callable(group_by) else "") or "group"


def _x_and_what(spec: PlotSpec, selection: str | tuple) -> tuple[str, str]:
    """(x, what is shown) of a column selection, as words of a file name ("" for x if there is only one column)."""
    if isinstance(selection, str):
        return "", _naming.slug(selection)
    if spec.column_count == 2:
        return _naming.slug(selection[0]), _naming.slug(selection[1])
    return "_".join(map(_naming.slug, selection[:-1])), _naming.slug(selection[-1])


def _short_name(spec: PlotSpec, selection: str | tuple) -> str:
    """The name of a plot when nothing else has the same one: <kind>_<y>_vs_<x>[_by_<group>]."""
    kind = "table" if isinstance(spec, JointTable) else type(spec).__name__.lower()
    x, what = _x_and_what(spec, selection)
    group = _group_words(spec.group_by)
    return f"{kind}_{what}" + (f"_vs_{x}" if x else "") + (f"_by_{group}" if group else "")


def _short_grid_name(grid: Grid) -> str:
    found_x, found_what, found_groups = {}, {}, {}
    for _, _, spec in grid.cells():
        for selection in spec.target_columns:
            x, what = _x_and_what(spec, selection)
            found_what[what] = None
            if x:
                found_x[x] = None
        if spec.group_by is not None:
            found_groups[_group_words(spec.group_by)] = None
    name = "grid_" + "_".join(found_what) + (f"_vs_{'_'.join(found_x)}" if found_x else "") \
        + (f"_by_{'_'.join(found_groups)}" if found_groups else "")
    return name if len(name) <= 60 else f"grid_{next(iter(found_what))}_and_more"


def _option_words(name: str, value: object) -> str:
    if value is True:
        return _naming.slug(name)
    if value is False:
        return _naming.slug(f"no_{name}")
    if isinstance(value, (int, float, str)):
        words = _naming.slug(f"{name}_{value}")
        return words if len(words) <= _naming.MAX_PART_LENGTH else ""
    return ""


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
        self._given_df = df
        self._source_cache = None
        self.style = style
        self.transforms = {}
        self.plots = []
        self._ran = 0  # how many of the plots have been drawn already
        self._written = {}  # index of each plot drawn -> the names of its files (see enb.analysis._naming)
        self.requests = []
        with _stages._lock:
            _stages._registry["analyses"].append(self)
        _stages.plan_analysis(self)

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
        indices = getattr(experiment, "indices", None)
        names.extend(c for c in (indices if isinstance(indices, (list, tuple)) else []) if c not in names)
        names.extend(c for c in ("index", "row_created", "row_updated") if c not in names)
        return names

    def problems(self, spec: PlotSpec, transform: _Step | Sequence[_Step] | None = None) -> list[str]:
        """The mistakes that can be found in a plot without computing anything: unknown options, and columns that the
        table does not have (only when no transformation can have added them)."""
        found = spec.unknown_options()
        columns = self.available_columns()
        if columns is not None and not transform and isinstance(spec, Grid):
            for _, _, cell in spec.cells():
                found.extend(p for p in self.problems(cell) if "is not a column" in p and p not in found)
        elif columns is not None and not transform:
            wanted = [c for column in spec.columns for c in ([column] if isinstance(column, str) else column)]
            wanted += spec.group_columns() + ([spec.facet_by] if isinstance(spec.facet_by, str) else [])
            wanted += [spec.options["weight_by"]] if isinstance(spec.options.get("weight_by"), str) else []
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
        if spec.name is not None:
            for other, other_transform in self.plots:
                if other.name == spec.name and [o.identity for o in self._outputs_of(other, other_transform)] \
                        != [o.identity for o in self._outputs_of(spec, transform)]:
                    raise ValueError(f"Two different plots have name={spec.name!r}, and they would write the same "
                                     f"files: give each its own name (or none).")
        self.plots.append((spec, transform))
        _stages.plan_analysis(self)
        return self

    def compute_table(self) -> None:
        """Compute the table of the plots that have not been drawn yet, if they need it."""
        if any(not isinstance(spec, (Grid, Image)) for spec, _ in self.plots[self._ran:]):
            _ = self.df

    def run(self) -> list[PlotRequest]:
        """Draw the plots that have not been drawn yet: compute the table if needed, plan the figures and render them
        in one batch. Plots declared after a previous run are drawn by the next one."""
        _stages.stop_if_checking()
        pending = self.plots[self._ran:]
        if not pending:
            return self.requests
        self.compute_table()
        if enb.tables._failures.skip_outputs():  # some rows failed: no plots
            self._ran = len(self.plots)
            return self.requests
        analyzers, jobs, failures = [], [], []
        properties = getattr(self.experiment, "column_to_properties", None)
        if properties is not None:
            # Plots need labels and limits, not the functions that compute the columns (whose globals may be the
            # whole script, and would be sent to every worker with each figure)
            properties = {name: _without_function(column) for name, column in properties.items()}
        with _stages._lock:
            named = self._named_outputs()
        for number, (spec, transform) in enumerate(pending, start=self._ran):
            outputs = named[(id(self), number)]
            self._written[number] = [dataclasses.replace(o, written=o.stem) for o in outputs]
            if isinstance(spec, (Grid, Image)):
                try:
                    jobs.append(self._figure_of_cells(spec, transform, outputs[0], properties))
                except Exception as ex:  # pylint: disable=broad-except
                    enb.logger.error(f"Error preparing {spec!r}: {ex!r}")
                    failures.append((repr(spec), repr(ex)))
                continue
            table = self.get_df(transform)
            df = self._selected(spec, table)
            if len(df) == 0:  # the other plots are drawn anyway
                message = _no_rows_message(spec, table)
                enb.logger.error(f"Error preparing {spec!r}: {message}")
                failures.append((repr(spec), message))
                continue
            for selection, output in zip(spec.target_columns, outputs):
                try:
                    analyzer, request = self._plan(spec, selection, output.stem, df, properties)
                except InputTypeError as ex:  # the other plots are drawn anyway
                    enb.logger.error(f"Error preparing {spec!r}: {ex}")
                    failures.append((repr(spec), str(ex)))
                    continue
                self.requests.append(request)
                analyzers.append(analyzer)
        self._ran = len(self.plots)
        if analyzers or jobs or failures:
            enb.analysis.render_all(analyzers, extra_jobs=jobs, extra_failures=failures)
        return self.requests

    @staticmethod
    def _selected(spec: PlotSpec, df: pd.DataFrame) -> pd.DataFrame:
        """The rows of the plot (its `where`)."""
        if spec.where is None:
            return df
        return spec.where(df) if callable(spec.where) else df.query(spec.where)

    def _plan(self, spec: PlotSpec, selection: str | tuple, stem: str, df: pd.DataFrame,
              properties: dict | None, in_grid: bool = False) -> tuple:
        """An analyzer set up for one figure of a plot, and its request. Which analyzer draws it depends on the type
        of the cells of its columns."""
        route = _inputs_route(spec, selection, df, properties)
        analyzer = getattr(enb.analysis, route.analyzer_name)()
        analyzer._declared = enb.analysis._plotjob.Declared(  # pylint: disable=protected-access
            stem=stem, x_label=spec.x_label if spec.x_label is not None else route.x_label,
            y_label=spec.y_label if spec.y_label is not None else route.y_label, fit=spec.fit, show_r=spec.show_r)
        if in_grid:
            analyzer.show_count = False  # the legend is shared by plots with different counts
        for key, value in route.attributes.items():
            setattr(analyzer, key, value)
        render_kwargs = dict(route.render_kwargs)
        for key, value in spec.analyzer_defaults.items():
            setattr(analyzer, key, value)
        for key, value in spec.options.items():
            if route.analyzer_name != spec.analyzer_name and key not in known_plot_options(route.analyzer_name):
                if _safe_equal(value, _default_of(spec.analyzer_name, key)):
                    continue
                raise InputTypeError(f"{type(spec).__name__}: the option {key!r} has no effect on the plot of "
                                     f"{', '.join(map(repr, spec.columns))} because of the type of its values; "
                                     f"remove it.")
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
        if in_grid:
            render_kwargs.update(combine_groups=True, group_layout="flat")
        return analyzer, analyzer.plan(
            full_df=route.df, target_columns=[route.selection], group_by=spec.group_by, reference_group=spec.baseline,
            selected_render_modes=[route.render_mode], column_to_properties=route.properties,
            show_count=spec.options.get("show_count"), **render_kwargs)

    def _figure_of_cells(self, figure: Grid | Image, transform: _Step | Sequence[_Step] | None,
                         output: _naming.Output, properties: dict | None):
        """The PlotJob of a Grid, or of an Image (a grid of one cell). The cells are computed here (their analysis
        tables go to a folder with the name of the figure), and drawn together by the job."""
        # pylint: disable=import-outside-toplevel,protected-access,too-many-locals
        from enb.analysis import _grid
        cells = figure.cells() if isinstance(figure, Grid) else [(0, 0, figure)]
        table = self.get_df(transform)
        selected = [self._selected(spec, table) for _, _, spec in cells]
        stems = self._cell_stems(figure)

        # Histograms of the same column have the same bins, so that their frequencies can be compared
        bins = {}
        for (_, _, spec), df in zip(cells, selected):
            if isinstance(spec, Histogram) and spec.baseline is None and spec.columns[0] in df.columns \
                    and pandas_is_numeric(df[spec.columns[0]]):
                values = df[spec.columns[0]].replace([float("inf"), float("-inf")], float("nan")).dropna()
                if len(values):
                    low, high = bins.get(spec.columns[0], (values.min(), values.max()))
                    bins[spec.columns[0]] = (min(low, values.min()), max(high, values.max()))

        analysis_dir = options.analysis_dir
        grid_cells, style_list = [], None
        for (row, column, spec), df, stem in zip(cells, selected, stems):
            where = f"row {row + 1}, column {column + 1} ({spec!r}): " if isinstance(figure, Grid) else ""
            if len(df) == 0:
                raise ValueError(f"{where}{_no_rows_message(spec, table)}")
            if isinstance(spec, Image):
                if spec.columns[0] not in df.columns:
                    raise ValueError(f"{where}{spec.columns[0]!r} is not a column of the table.")
                grid_cells.append(_grid.GridCell(
                    row, column, image=_grid.read_image(df[spec.columns[0]].iloc[0]), x_label=spec.x_label,
                    y_label=spec.y_label, title=spec.options.get("plot_title"),
                    extra_plds=tuple(spec.options.get("extra_plds", ()))))
                continue
            analyzer, request = self._plan(spec, spec.target_columns[0], stem, df, properties, in_grid=True)
            analyzer._queue.remove(request)
            if request.selected_render_modes == ["histogram"] and spec.baseline is None and spec.columns[0] in bins:
                analyzer._facet_ranges = {spec.columns[0]: bins[spec.columns[0]]}
            cell_dir = os.path.join(analysis_dir, output.stem) if analysis_dir else analysis_dir
            if cell_dir:
                os.makedirs(cell_dir, exist_ok=True)
            analyzer._normalize_request(request)
            try:
                options.analysis_dir = cell_dir
                _, (job,) = analyzer._reduce_request(request)
            finally:
                options.analysis_dir = analysis_dir
            style_list = style_list or job.config.style_list
            grid_cells.append(_grid.GridCell(row, column, job=job, grouped=spec.group_by is not None,
                                             x_label=spec.x_label, y_label=spec.y_label,
                                             **dict(zip(("x_key", "y_key"), _axis_keys(spec, job)))))

        own = figure.options if isinstance(figure, Image) else {}
        if style_list is None and self.style:
            style_list = list(self.style) if isinstance(self.style, (list, tuple)) else [self.style]
        config = enb.analysis.PlotConfig(**{
            "style_list": style_list or (),
            **{key: own[key] for key in ("style_list", "fig_width", "fig_height", "png_dpi", "output_formats")
               if key in own}})
        is_grid = isinstance(figure, Grid)
        return enb.analysis.PlotJob(
            output_path=os.path.join(output.folder, f"{output.stem}.pdf"), pds_by_group_name={},
            column_properties=None, global_x_label=None, global_y_label=None, config=config, label=output.stem,
            render_mode=figure.render_mode,
            grid=_grid.GridLayout(grid_cells, x_label=figure.x_label if is_grid else None,
                                  y_label=figure.y_label if is_grid else None))

    @staticmethod
    def _cell_stems(figure: Grid | Image) -> list[str]:
        """The names of the analysis tables of the cells of a grid, inside its folder (an Image has none)."""
        if not isinstance(figure, Grid):
            return [""]
        outputs = []
        for _, _, spec in figure.cells():
            where = spec.where
            features = {}
            if spec.baseline is not None:
                features["baseline"] = (_naming.fingerprint(spec.baseline), f"baseline_{_naming.slug(spec.baseline)}")
            if where is not None:
                features["where"] = (_naming.fingerprint(where), _where_words(where))
            for key, value in sorted([*spec.options.items(), *spec.inputs.items()]):
                features[key] = (_naming.fingerprint(value), _option_words(key, value))
            outputs.append(_naming.Output(
                folder="", base=_short_name(spec, spec.target_columns[0]), features=features,
                identity=_naming.fingerprint((type(spec).__name__, spec.columns, spec.group_by, spec.baseline,
                                              spec.where, spec.options, spec.x_label, spec.y_label, spec.fit,
                                              spec.show_r, spec.inputs))))
        _naming.assign(outputs)
        return [output.stem for output in outputs]

    def _source(self) -> tuple[str, str]:
        """(fingerprint of where the data come from, words for it in a file name)."""
        if self._source_cache is None:
            experiment = self.experiment
            if self._given_df is not None:
                try:
                    import pandas
                    rows = pandas.util.hash_pandas_object(self._given_df).values.tobytes()
                except TypeError:  # cells that cannot be hashed (dicts, arrays)
                    rows = self._given_df.to_csv().encode()
                self._source_cache = (_naming.fingerprint(
                    (list(map(str, self._given_df.columns)), _naming.short_hash(rows.hex()))), "")
            else:
                try:
                    inputs = _inputs_of(experiment)
                except Exception:  # pylint: disable=broad-except
                    inputs = None  # e.g. a missing dataset folder, which is reported where it is needed
                self._source_cache = (_naming.fingerprint(
                    (type(experiment).__qualname__, [str(t.name) for t in getattr(experiment, "tasks", ())], inputs)),
                    _naming.slug(type(experiment).__name__))
        return self._source_cache

    def _outputs_of(self, spec: PlotSpec, transform: _Step | Sequence[_Step] | None) -> list[_naming.Output]:
        """What a plot writes, to be named: one output per figure."""
        steps = self._steps(transform)
        functions = [step if callable(step) else self.transforms.get(step, step) for step in steps]
        words = "_".join(filter(None, (_naming.slug(s) if isinstance(s, str) else _naming.function_name(s)
                                       for s in steps)))
        source, source_words = self._source()
        folder = os.path.abspath(spec.options.get("output_plot_dir") or options.plot_dir)
        table_folder = spec.options.get("output_analysis_dir", options.analysis_dir)
        table_folder = f"{os.path.abspath(table_folder)}{os.sep}" if table_folder else ""
        specs = [cell for _, _, cell in spec.cells()] if isinstance(spec, Grid) else [spec]
        features = {}

        def common(attribute: str):
            """The value of an attribute if all the plots of the figure with data have the same one."""
            values = [getattr(s, attribute) for s in specs if not (len(specs) > 1 and isinstance(s, Image))]
            same = len({_naming.fingerprint(v) for v in values}) == 1
            return values[0] if same else None

        def add(key: str, value: object, text: str) -> None:
            features[key] = (_naming.fingerprint(value), text)

        if spec.facet_by is not None:
            add("facet_by", spec.facet_by, f"per_{_naming.slug(spec.facet_by)}")
        if common("baseline") is not None:
            add("baseline", common("baseline"), f"baseline_{_naming.slug(common('baseline'))}")
        if functions:
            add("transform", functions, words)
        if common("where") is not None:
            add("where", common("where"), _where_words(common("where")))
        if spec.fit:
            add("fit", True, "fit")
        for key, value in sorted([*spec.options.items(), *spec.inputs.items()]):
            add(key, value, _option_words(key, value))
        for label in ("x_label", "y_label"):
            if getattr(spec, label) is not None:
                add(label, getattr(spec, label), "")
        if self.style:
            add("style", self.style, _naming.slug("_".join(
                [self.style] if isinstance(self.style, str) else map(str, self.style))))
        add("source", source, source_words)

        declaration = [functions, source, self.style, spec.x_label, spec.y_label,
                       [(r, c) for r, c, _ in spec.cells()] if isinstance(spec, Grid) else None]
        declaration += [(type(s).__name__, s.columns, s.group_by, s.baseline, s.facet_by, s.where, s.options,
                         s.x_label, s.y_label, s.fit, s.show_r, s.inputs) for s in specs]
        identity = _naming.fingerprint(declaration)
        selections = spec.target_columns
        outputs = []
        for selection in selections:
            if spec.name is not None:
                base = spec.name if len(selections) == 1 else f"{spec.name}_{_x_and_what(spec, selection)[1]}"
            else:
                base = _short_grid_name(spec) if isinstance(spec, Grid) else _short_name(spec, selection)
            outputs.append(_naming.Output(folder=folder, base=base, features=features, named=spec.name is not None,
                                          identity=_naming.fingerprint((identity, selection)), stem=base,
                                          table_folder=table_folder))
        return outputs

    def _named_outputs(self) -> dict[tuple[int, int], list[_naming.Output]]:
        """(id of the analysis, index of the plot) -> the outputs of the plot with their names, for every plot of every
        analysis of the script: all of them write in the same folders, so they are named together."""
        analyses = [a for a in _stages._registry["analyses"] if isinstance(a, Analysis)]
        if not any(a is self for a in analyses):
            analyses.append(self)
        found = {}
        for analysis in analyses:
            for number, (spec, transform) in enumerate(analysis.plots):
                if number in analysis._written:
                    found[(id(analysis), number)] = [dataclasses.replace(o) for o in analysis._written[number]]
                elif number >= analysis._ran:  # (else marked as done without being drawn)
                    found[(id(analysis), number)] = analysis._outputs_of(spec, transform)
        _naming.assign([output for outputs in found.values() for output in outputs])
        return found

    def _planned_files(self) -> list[tuple[PlotSpec, list[_naming.Output]]]:
        """For each plot, in the order of `plots`: `(spec, outputs)`, without drawing anything."""
        with _stages._lock:
            named = self._named_outputs()
        return [(spec, named.get((id(self), number)) or self._outputs_of(spec, transform))
                for number, (spec, transform) in enumerate(self.plots)]

    def figure_paths(self) -> list[list[str]]:
        """The PDF files that :meth:`run` writes for each plot (a list of lists, in the order of `plots`), without
        drawing anything. The PNG of each figure is written next to it."""
        return [[os.path.join(output.folder, f"{output.stem}.pdf") for output in outputs]
                for _, outputs in self._planned_files()]

    def report_plots(self) -> list[dict[str, Any]]:
        """What each plot writes, as the data that `enb report` needs (absolute paths, whether they exist or not): a
        list, in the order of `plots`, of dicts with the `title` of the plot (its name, or the plot itself), its
        `name` (None if it has none), `plot_type` (the class of the plot, e.g. `Scatter`), `analyzer`, `columns` (a text), `group_by`, `folder`, its `figures` (one dict per figure, with its `title` and
        `pdf`) and its `tables` (dicts with their `title` and the `tex` of an analysis table)."""

        def column_text(column: object) -> str:
            return " vs ".join(map(str, column)) if isinstance(column, (tuple, list)) else str(column)

        plots = []
        for (spec, outputs), paths in zip(self._planned_files(), self.figure_paths()):
            title = spec.name or spec.display_title(getattr(self.experiment, "column_to_properties", None))
            cells = [cell for _, _, cell in spec.cells()] if isinstance(spec, Grid) else [spec]
            columns = [column_text(c) for cell in cells for c in cell.target_columns]
            # `id` is what a reference picks one of the figures of the plot by (`stage:name/id`)
            figures = [dict(title=title if len(paths) == 1 else f"{title}: {column}", pdf=pdf,
                            id=re.sub(r"[^0-9a-z]+", "_", column.lower()).strip("_") if len(paths) > 1 else "")
                       for column, pdf in zip(columns, paths)]
            tables = []
            analysis_dir = spec.options.get("output_analysis_dir") or options.analysis_dir
            if analysis_dir:
                if isinstance(spec, Grid):
                    stems = [(os.path.join(outputs[0].stem, stem), cell)
                             for stem, cell in zip(self._cell_stems(spec), cells)]
                else:
                    stems = [(output.stem, spec) for output in outputs]
                # What each table shows: the columns of its cell (a grid) or the column of its figure (several columns)
                shown = [", ".join(column_text(c) for c in cell.target_columns) for cell in cells] if isinstance(spec, Grid) \
                    else columns
                for number, (stem, cell) in enumerate(stems):
                    # Pictures have no table; line plots only a csv; facets write one table per panel, in folders
                    if isinstance(cell, Image) or isinstance(cell, Line) and len(cell.columns) == 2 \
                            or cell.facet_by is not None:
                        continue
                    column = shown[number] if number < len(shown) else ""
                    several = len(stems) > 1 and bool(column)
                    tables.append(dict(title=f"{title}: {column} (table)" if several else f"{title} (table)", tex=os.path.join(
                        os.path.abspath(analysis_dir), f"{stem}.tex"),
                        id=re.sub(r"[^0-9a-z]+", "_", column.lower()).strip("_") if several else ""))
            group_by = spec.group_by if isinstance(spec.group_by, str) else ", ".join(spec.group_columns()) or None
            plots.append(dict(title=title, name=spec.name, plot_type=type(spec).__name__, analyzer=spec.analyzer_name or type(spec).__name__,
                              columns=", ".join(columns), group_by=group_by, folder=None, figures=figures,
                              tables=tables))
        return plots


# ---------------------------------------------------------------------------------------------------------------
# Which analyzer draws a plot, according to the type of the cells

@dataclasses.dataclass
class _Route:
    """How one figure of a plot is made: the analyzer, its render mode and settings, and the data it is given."""
    analyzer_name: str
    render_mode: str
    selection: str | tuple
    df: pd.DataFrame
    properties: dict | None
    attributes: dict = dataclasses.field(default_factory=dict)
    render_kwargs: dict = dataclasses.field(default_factory=dict)
    x_label: str | None = None
    y_label: str | None = None


def pandas_is_numeric(series: pd.Series) -> bool:
    """True if the column holds numbers (and not true/false)."""
    import pandas  # pylint: disable=import-outside-toplevel
    return pandas.api.types.is_numeric_dtype(series.dtype) and not pandas.api.types.is_bool_dtype(series.dtype)


def _column_label_of(properties: dict | None, column: str) -> str:
    try:
        return properties[column].label
    except (KeyError, TypeError, AttributeError):
        return enb.tables.clean_column_name(column)


def _as_numbers(df: pd.DataFrame, column: str) -> pd.DataFrame:
    """A copy of the table with the true/false values of a column as 1 and 0 (missing values stay missing)."""
    values = [float("nan") if _inputs.is_missing(v) else float(v) for v in df[column]]
    return df.assign(**{column: values})


def _inputs_route(spec: PlotSpec, selection: str | tuple, df: pd.DataFrame, properties: dict | None) -> _Route:
    """The analyzer and settings for one figure of a plot, or an InputTypeError if the plot does not accept the type
    of the cells."""
    # pylint: disable=too-many-return-statements,too-many-branches
    name = type(spec).__name__
    columns = [selection] if isinstance(selection, str) else list(selection)
    usual = _Route(spec.analyzer_name, spec.render_mode, selection, df, properties)
    if any(column not in df.columns for column in columns):
        return usual  # the analyzer says what is missing
    kinds = [_inputs.column_kind(df[column], column, name) for column in columns]
    inputs = spec.inputs
    values_route = _Route("CellValueAnalyzer", enb.analysis.analyzers.values.MODES.get(name.lower(), ""), selection, df,
                          properties,
                          attributes={f"_input_{key}": value for key, value in inputs.items() if key != "show_values"})
    if inputs.get("show_values") is False:
        values_route.attributes["show_values"] = False

    def only_numbers_have_no(option: str) -> None:
        if inputs.get(option) is not None:
            raise InputTypeError(f"{name}: {option}= does not apply to a column of {_inputs.describe_types([kinds[-1]])}.")

    if isinstance(spec, (Scatter, Line)):
        if len(columns) == 2:
            for column, kind, accepted in zip(columns, kinds, ((NUMBER, BOOL, TEXT), (NUMBER, BOOL))):
                if kind not in accepted:
                    detail = " in two columns (lists and dictionaries are plotted alone)" if kind in (LIST, DICT) \
                        else " as y (text is only accepted as x)" if kind == TEXT else ""
                    raise _inputs.refuse(name, column, kind, accepted, detail)
            if kinds == [NUMBER, NUMBER]:
                only_numbers_have_no("order")
                if isinstance(spec, Scatter):
                    # One point per row, whole also at the ends of the axes; the average of each group and its
                    # standard deviations are drawn when show_x_std or show_y_std is given
                    usual.attributes = dict(show_x_std=False, show_y_std=False)
                    usual.render_kwargs = {option: 0.05 for option in ("horizontal_margin", "vertical_margin")
                                           if option not in spec.options}
                return usual
            if spec.fit:
                raise InputTypeError(f"{name}: fit=True needs two columns of numbers.")
            return values_route
        if kinds[0] not in (LIST, DICT):
            raise InputTypeError(f"{name}: the column {columns[0]!r} holds {_inputs.describe_types(kinds)}; with one "
                                 f"column, {name} needs lists or dictionaries (give two columns, x and y, otherwise).")
        if isinstance(spec, Scatter):
            return values_route
        return _dictionary_line_route(spec, columns[0], kinds[0], df, properties)

    if isinstance(spec, Colormap):
        if len(columns) == 1:
            if kinds[0] != DICT:
                raise InputTypeError(f"{name}: with one column, {name} needs dictionaries with (x, y) keys, and "
                                     f"{columns[0]!r} holds {_inputs.describe_types(kinds)}.")
            return values_route
    if isinstance(spec, (Colormap, Surface, Contour)):
        for column, kind in zip(columns, kinds):
            if kind != NUMBER:
                raise _inputs.refuse(name, column, kind, (NUMBER,))
        return usual

    if isinstance(spec, JointTable):
        for column, kind in zip(columns[:2], kinds[:2]):
            if kind not in (NUMBER, BOOL, TEXT):
                raise _inputs.refuse(name, column, kind, (NUMBER, BOOL, TEXT))
        if kinds[2] not in (NUMBER, BOOL):
            raise _inputs.refuse(name, columns[2], kinds[2], (NUMBER, BOOL), " as the value of the cells")
        if kinds[2] == BOOL:
            usual.df = _as_numbers(df, columns[2])
        return usual

    # One column: MeanBars, Boxplot, Histogram, CDF
    column, kind = columns[0], kinds[0]
    accepted = {MeanBars: (NUMBER, BOOL, LIST, DICT), Boxplot: (NUMBER, LIST, DICT),
                Histogram: (NUMBER, BOOL, TEXT, LIST, DICT), CDF: (NUMBER, LIST, DICT)}.get(type(spec))
    if accepted is None:
        return usual  # a kind of plot of the user's own
    if kind not in accepted:
        raise _inputs.refuse(name, column, kind, accepted)

    if isinstance(spec, MeanBars) and kind in (NUMBER, BOOL):
        only_numbers_have_no("order")
        usual.attributes = dict(hbar_from_zero=True, hbar_value_labels=inputs.get("show_values", True))
        if kind == BOOL:
            usual.df = _as_numbers(df, column)
            usual.attributes.update(hbar_value_format="{:.0%}", show_x_std=False)
            usual.render_kwargs = {k: v for k, v in dict(x_min=0, x_max=1.15).items() if k not in spec.options}
            usual.x_label = f"Share of true: {_column_label_of(properties, column)}"
        return usual
    if kind == NUMBER:
        if isinstance(spec, Histogram):
            if "mode" in inputs:
                raise InputTypeError(f"{name}: mode= only applies to dictionary columns.")
            if inputs.get("style") not in (None, "bars"):
                raise InputTypeError(f'{name}: a column of numbers is only shown with style="bars".')
            if inputs.get("show") == "mean":
                raise InputTypeError(f'{name}: show="mean" needs lists or dictionaries (the mean per row).')
            only_numbers_have_no("order")
            if inputs.get("bins") is not None:
                usual.attributes["histogram_bin_count"] = inputs["bins"]
            if inputs.get("bin_width") is not None:
                usual.attributes["histogram_bin_width"] = inputs["bin_width"]
            if inputs.get("show") == "sum":
                usual.attributes["histogram_show_counts"] = True
            if inputs.get("symmetric"):
                usual.attributes["histogram_symmetric"] = True
        else:
            for option in ("order", "mode"):
                only_numbers_have_no(option)
        return usual
    if spec.fit:
        raise InputTypeError(f"{name}: fit=True needs two columns of numbers.")
    # histogram_bin_count was the only way of giving the bins
    if isinstance(spec, Histogram) and "histogram_bin_count" in spec.options and "bins" not in inputs:
        values_route.attributes["_input_bins"] = spec.options["histogram_bin_count"]
    return values_route


def _dictionary_line_route(spec: PlotSpec, column: str, kind: str, df: pd.DataFrame,
                           properties: dict | None) -> _Route:
    """Line of one column of lists or dictionaries: the lists become dictionaries position -> value and the
    DictNumericAnalyzer draws the average per key."""
    keys, cells, kinds = {}, [], set()
    for cell in df[column]:
        if _inputs.is_missing(cell):
            cells.append(None)
            continue
        pairs = cell.items() if kind == DICT else enumerate(cell)
        found = {}
        for key, value in pairs:
            if _inputs.is_missing(value):
                continue
            if _inputs.value_kind(value) not in (NUMBER, BOOL):
                raise InputTypeError(f"Line of {column!r}: the value {value!r:.40} is not accepted: the values must be "
                                     f"numbers or true/false.")
            kinds.add(_inputs.value_kind(value))
            keys[key] = None
            found[key] = float(value)
        cells.append(found)
    present = [cell is not None and len(cell) > 0 for cell in cells]
    if not any(present):
        raise InputTypeError(f"Line of {column!r}: there is no value to plot.")
    df = df.assign(**{column: cells})[present]

    number_keys = all(_inputs.value_kind(k) == NUMBER for k in keys)
    order = spec.inputs.get("order")
    key_order = None
    if number_keys:
        if order is not None:
            raise InputTypeError("Line: order= gives the order of labels, but the keys are numbers, which are placed "
                                 "at their value.")
    else:
        key_order = list(keys)
        if all(_inputs.value_kind(k) == BOOL for k in key_order):
            key_order.sort()
        if order is not None:
            wanted = [str(o) for o in order]
            key_order.sort(key=lambda k: wanted.index(str(k)) if str(k) in wanted else len(wanted))

    column_properties = dict(properties or {})
    if column in column_properties:
        column_properties[column] = _without_function(column_properties[column])
        column_properties[column].has_dict_values = True
    else:
        column_properties[column] = enb.tables.ColumnProperties(column, has_dict_values=True)
    label = column_properties[column].label
    attributes = dict(show_global=False, combine_groups=True, show_individual_samples=False, show_y_std=False,
                      show_legend=spec.group_by is not None, x_by_key_value=number_keys, key_order=key_order,
                      main_alpha=0.75)
    share = f"Share of true: {label}" if kinds == {BOOL} else label
    # Room around the lines, so that the markers at the ends are whole
    margins = {name: 0.05 for name in ("horizontal_margin", "vertical_margin") if name not in spec.options}
    return _Route("DictNumericAnalyzer", "line", column, df, column_properties, attributes=attributes,
                  render_kwargs=margins,
                  x_label="Position" if kind == LIST else "Key", y_label=share)


def _inputs_of(table: Table) -> object:
    """What tells the input data of a table apart from those of another, for the names of files. It must not change
    when files are added to the dataset, nor from one machine to another."""

    def relative(path: object) -> str:
        return _platform.slashes(_platform.relpath(str(path), options.project_root)
                                 if os.path.isabs(str(path)) else str(path))

    dataset = getattr(table, "_dataset_given", None) or getattr(table, "dataset", None)
    if dataset is not None and hasattr(dataset, "files"):
        cohort = dataset if hasattr(dataset, "dataset") else None  # a cohort, or a whole enb.Dataset
        if cohort is None:
            return relative(dataset.root)
        patterns = getattr(cohort, "_source", None)
        return (relative(cohort.dataset.root), cohort.name,
                [relative(p) for p in patterns] if isinstance(patterns, list) else None)
    paths = getattr(table, "target_file_paths", dataset)
    return sorted(map(relative, paths)) if isinstance(paths, (list, tuple)) else None


def _where_words(where: str | Callable) -> str:
    if isinstance(where, str):
        words = _naming.condition_slug(where)
        return f"where_{words}" if words else ""
    return _naming.function_name(where)


def _axis_keys(spec: PlotSpec, job) -> tuple[tuple | None, tuple | None]:
    """What the x and y axes of a cell of a grid show: cells with equal keys can share the axis."""
    limits = spec.options.get
    x_extra = (limits("x_min"), limits("x_max"))
    y_extra = (limits("y_min"), limits("y_max"), bool(limits("semilog_y")))
    columns, baseline = spec.columns, str(spec.baseline)
    ticks = tuple(map(str, job.x_tick_label_list or ()))
    if job.render_mode.startswith("values_"):
        return None, None
    if isinstance(spec, Line) and len(columns) == 1:
        return ("keys", columns[0], ticks, x_extra), ("values", columns[0], baseline, y_extra)
    if isinstance(spec, (Scatter, Line)):
        return ("column", columns[0], baseline if isinstance(spec, Scatter) else "None", x_extra), \
               ("column", columns[1], baseline, y_extra)
    if isinstance(spec, (Colormap, Contour)):
        return ("column", columns[0], ticks, x_extra), \
               ("column", columns[1], tuple(map(str, job.y_tick_label_list or ())), y_extra)
    if isinstance(spec, Surface):
        return None, None
    x_key = ("column", columns[0], baseline, x_extra)
    if isinstance(spec, (Boxplot, MeanBars)):
        # One row per group: the same rows in the same order
        return x_key, ("rows", tuple(map(str, job.y_tick_label_list or ())))
    return x_key, (type(spec).__name__, y_extra)
