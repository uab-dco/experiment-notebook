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

import enb
from enb import _stages
from enb.config import options
from enb.analysis import _naming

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
    """What to plot: the columns, how to group them and the options of the plot. Subclasses are the kinds of plot
    (:class:`Scatter`, :class:`Line`, :class:`Boxplot`, :class:`Histogram`, :class:`CDF`, :class:`Bars`, :class:`Colormap`,
    :class:`Surface`, :class:`Contour`, :class:`Table`, :class:`DictLine`). Any other keyword is an option of the
    analyzer or of the figure (e.g.
    `legend_column_count=3`). Two keywords add things to the figure: `extra=` is one or a list of the elements of
    :mod:`enb.analysis.draw` (e.g. `enb.analysis.draw.HorizontalLine(1.0)`, `enb.analysis.draw.ScatterData(x_values=[1], y_values=[2])`)
    that are drawn in every subplot, and `modify=` is a function that is called with every matplotlib axes of the
    figure when it is done, to do anything else (`lambda ax: ax.annotate(...)`). Several plots can be put in one figure
    with :class:`Grid`."""

    #: Name of the analyzer class (in enb.analysis) and render mode that draw this kind of plot
    analyzer_name = "ScalarNumericAnalyzer"
    render_mode = None
    #: Number of columns that the spec takes: 1 (each is plotted on its own), 2 (x, y) or 3 (x, y, color)
    column_count = 1
    #: Attributes of the analyzer that this kind of plot sets, unless given as options
    analyzer_defaults = {}
    #: Only Scatter draws linear fits (see its documentation)
    fit = False
    show_r = False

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
        self.name = _check_name(name)
        self.x_label, self.y_label = x_label, y_label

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
        found.extend(self.options_without_effect())
        return found

    def _unused_by_kind(self) -> set[str]:
        """The names of the options that this plot does not use because of its kind."""
        return set(_NO_EFFECT.get((self.analyzer_name, self.render_mode), ()))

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
        if kind == ("ScalarNumericJointAnalyzer", "table"):
            found.extend(f"{type(self).__name__}: {label!r} has no effect on {type(self).__name__} plots; remove it."
                         for label in ("x_label", "y_label") if getattr(self, label) is not None)
        return found

    @property
    def target_columns(self) -> list:
        return [tuple(self.columns)] if self.column_count > 1 else list(self.columns)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({', '.join(repr(c) for c in self.columns)})"


class Scatter(PlotSpec):
    """Two columns against each other, with a color per group. With `fit=True`, the linear fit of the samples (of each
    group) is drawn; `show_r=True` also writes its correlation coefficient r in the legend."""
    analyzer_name, render_mode, column_count = "TwoNumericAnalyzer", "scatter", 2

    def __init__(self, *columns: str, fit: bool = False, show_r: bool = False, **kwargs) -> None:
        super().__init__(*columns, **kwargs)
        self.fit = bool(fit)
        self.show_r = bool(show_r)
        if self.show_r and not self.fit:
            raise ValueError("Scatter: show_r=True is the r of the linear fit, so it needs fit=True.")


class Line(PlotSpec):
    """Two columns, joined by lines, one line per group.

    The rows of a group with the same x make one point, at the mean of their y, with a bar for their standard
    deviation (`average_identical_x=False` joins all the rows instead).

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

    def _unused_by_kind(self) -> set[str]:
        unused = super()._unused_by_kind()
        of_points = {"show_y_std", "show_individual_samples", "secondary_alpha", "secondary_marker_size",
                     "secondary_line_width"}
        if self._with_targets():
            return (unused - of_points - {"show_x_std"}) | {"average_identical_x"}
        if self.options.get("average_identical_x", True) and not (
                self.group_by is not None and not isinstance(self.group_by, str)
                and enb.analysis.is_family_grouping(self.group_by)):
            return unused - of_points
        return unused

    def unknown_options(self) -> list[str]:
        found = super().unknown_options()
        # pylint: disable=import-outside-toplevel
        from enb.analysis.analyzers import _points
        found.extend(f"{type(self).__name__}: {error}" for error in _points.option_errors(
            *(self.options.get(name) for name in ("targets", "tolerance", "target_param"))))
        if self._with_targets() and self.baseline is not None:
            found.append(f"{type(self).__name__}: baseline cannot be used with targets nor target_param.")
        return found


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


def _check_name(name: str | None) -> str | None:
    """The `name=` of a plot as the name of its files (without extension)."""
    if name is None:
        return None
    if isinstance(name, str) and name.lower().endswith((".pdf", ".png")):
        name = name[:-4]
    if not (isinstance(name, str) and name and os.sep not in name and name not in (".", "..")):
        raise ValueError(f"The name of a plot must be a non-empty file name (no path separators), not {name!r}.")
    return name


class Image(PlotSpec):
    """A picture of the table: the column holds the path of an image file, or a 2D or 3D array indexed as in enb,
    [x, y] or [x, y, z] (1, 3 or 4 components). The first row is shown, or the first one selected by `where`. Alone or
    as a cell of a :class:`Grid`."""
    analyzer_name, render_mode = None, "image"
    #: The options that a picture has, besides the common arguments
    valid_options = ("plot_title", "modify_axes", "extra_plds", "fig_width", "fig_height", "png_dpi", "style_list",
                     "output_formats", "output_plot_dir")

    def __init__(self, column: str, where: str | Callable[[pd.DataFrame], pd.DataFrame] | None = None,
                 name: str | None = None, x_label: str | None = None, y_label: str | None = None, **options) -> None:
        super().__init__(column, where=where, name=name, x_label=x_label, y_label=y_label, **options)

    def unknown_options(self) -> list[str]:
        found = []
        for option in [n for n, v in (("group_by", self.group_by), ("baseline", self.baseline),
                                      ("facet_by", self.facet_by)) if v is not None] + list(self.options):
            if option not in self.valid_options:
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
        self.columns, self.options = [], {}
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
            found.extend(where + problem for problem in problems)
            if not problems:
                found.extend(where + problem for problem in spec.unknown_options())
        return found

    @property
    def target_columns(self) -> list:
        return [None]

    def __repr__(self) -> str:
        return "Grid([" + ", ".join("[" + ", ".join(map(repr, row)) + "]" for row in self.rows) + "])"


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
        if columns is not None and not transform and isinstance(spec, Grid):
            for _, _, cell in spec.cells():
                found.extend(p for p in self.problems(cell) if "is not a column" in p and p not in found)
        elif columns is not None and not transform:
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
        if spec.name is not None:
            for other, other_transform in self.plots:
                if other.name == spec.name and [o.identity for o in self._outputs_of(other, other_transform)] \
                        != [o.identity for o in self._outputs_of(spec, transform)]:
                    raise ValueError(f"Two different plots have name={spec.name!r}, and they would write the same "
                                     f"files: give each its own name (or none).")
        self.plots.append((spec, transform))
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
            df = self._selected(spec, self.get_df(transform))
            for selection, output in zip(spec.target_columns, outputs):
                analyzer, request = self._plan(spec, selection, output.stem, df, properties)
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
        """An analyzer set up for one figure of a plot, and its request."""
        analyzer = getattr(enb.analysis, spec.analyzer_name)()
        analyzer._declared = enb.analysis._plotjob.Declared(  # pylint: disable=protected-access
            stem=stem, x_label=spec.x_label, y_label=spec.y_label, fit=spec.fit, show_r=spec.show_r)
        if in_grid:
            analyzer.show_count = False  # the legend is shared by plots with different counts
        render_kwargs = {}
        for key, value in spec.analyzer_defaults.items():
            setattr(analyzer, key, value)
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
        if in_grid:
            render_kwargs.update(combine_groups=True, group_layout="flat")
        return analyzer, analyzer.plan(
            full_df=df, target_columns=[selection], group_by=spec.group_by, reference_group=spec.baseline,
            selected_render_modes=[spec.render_mode], column_to_properties=properties, **render_kwargs)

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
            if isinstance(spec, Histogram) and spec.baseline is None and spec.columns[0] in df.columns:
                values = df[spec.columns[0]].replace([float("inf"), float("-inf")], float("nan")).dropna()
                if len(values):
                    low, high = bins.get(spec.columns[0], (values.min(), values.max()))
                    bins[spec.columns[0]] = (min(low, values.min()), max(high, values.max()))

        analysis_dir = options.analysis_dir
        grid_cells, style_list = [], None
        for (row, column, spec), df, stem in zip(cells, selected, stems):
            where = f"row {row + 1}, column {column + 1} ({spec!r}): " if isinstance(figure, Grid) else ""
            if len(df) == 0:
                raise ValueError(f"{where}where= selects no row.")
            if isinstance(spec, Image):
                if spec.columns[0] not in df.columns:
                    raise ValueError(f"{where}{spec.columns[0]!r} is not a column of the table.")
                grid_cells.append(_grid.GridCell(
                    row, column, image=_grid.read_image(df[spec.columns[0]].iloc[0]), x_label=spec.x_label,
                    y_label=spec.y_label, title=spec.options.get("plot_title"),
                    modify_axes=spec.options.get("modify_axes"), extra_plds=tuple(spec.options.get("extra_plds", ()))))
                continue
            analyzer, request = self._plan(spec, spec.target_columns[0], stem, df, properties, in_grid=True)
            analyzer._queue.remove(request)
            if spec.render_mode == "histogram" and spec.baseline is None and spec.columns[0] in bins:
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
            for key, value in sorted(spec.options.items()):
                features[key] = (_naming.fingerprint(value), _option_words(key, value))
            outputs.append(_naming.Output(
                folder="", base=_short_name(spec, spec.target_columns[0]), features=features,
                identity=_naming.fingerprint((type(spec).__name__, spec.columns, spec.group_by, spec.baseline,
                                              spec.where, spec.options, spec.x_label, spec.y_label, spec.fit, spec.show_r))))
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
        for key, value in sorted(spec.options.items()):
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
                         s.x_label, s.y_label, s.fit, s.show_r) for s in specs]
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
        `analyzer`, `columns` (a text), `group_by`, `folder`, its `figures` (one dict per figure, with its `title` and
        `pdf`) and its `tables` (dicts with their `title` and the `tex` of an analysis table)."""

        def column_text(column: object) -> str:
            return " vs ".join(map(str, column)) if isinstance(column, (tuple, list)) else str(column)

        plots = []
        for (spec, outputs), paths in zip(self._planned_files(), self.figure_paths()):
            title = spec.name or repr(spec)
            cells = [cell for _, _, cell in spec.cells()] if isinstance(spec, Grid) else [spec]
            columns = [column_text(c) for cell in cells for c in cell.target_columns]
            figures = [dict(title=title if len(paths) == 1 else f"{title}: {column}", pdf=pdf)
                       for column, pdf in zip(columns, paths)]
            tables = []
            analysis_dir = spec.options.get("output_analysis_dir") or options.analysis_dir
            if analysis_dir:
                if isinstance(spec, Grid):
                    stems = [(os.path.join(outputs[0].stem, stem), cell)
                             for stem, cell in zip(self._cell_stems(spec), cells)]
                else:
                    stems = [(output.stem, spec) for output in outputs]
                for stem, cell in stems:
                    # Pictures have no table; line plots only a csv; facets write one table per panel, in folders
                    if isinstance(cell, (Image, Line)) or cell.facet_by is not None:
                        continue
                    tables.append(dict(title=f"{title} (table)", tex=os.path.join(
                        os.path.abspath(analysis_dir), f"{stem}.tex")))
            group_by = spec.group_by if isinstance(spec.group_by, str) else ", ".join(spec.group_columns()) or None
            plots.append(dict(title=title, analyzer=spec.analyzer_name or type(spec).__name__,
                              columns=", ".join(columns), group_by=group_by, folder=None, figures=figures,
                              tables=tables))
        return plots


def _inputs_of(table: Table) -> object:
    """What tells the input data of a table apart from those of another, for the names of files. It must not change
    when files are added to the dataset, nor from one machine to another."""

    def relative(path: object) -> str:
        return os.path.relpath(str(path), options.project_root) if os.path.isabs(str(path)) else str(path)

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
    if isinstance(spec, (Scatter, Line)):
        return ("column", columns[0], baseline if isinstance(spec, Scatter) else "None", x_extra), \
               ("column", columns[1], baseline, y_extra)
    if isinstance(spec, DictLine):
        return ("keys", columns[0], ticks, x_extra), ("values", columns[0], baseline, y_extra)
    if isinstance(spec, (Colormap, Contour)):
        return ("column", columns[0], ticks, x_extra), \
               ("column", columns[1], tuple(map(str, job.y_tick_label_list or ())), y_extra)
    if isinstance(spec, Surface):
        return None, None
    x_key = ("column", columns[0], baseline, x_extra)
    if isinstance(spec, (Boxplot, Bars)):
        # One row per group: the same rows in the same order
        return x_key, ("rows", tuple(map(str, job.y_tick_label_list or ())))
    return x_key, (type(spec).__name__, y_extra)
