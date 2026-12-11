#!/usr/bin/env python3
"""Automatic analysis and report of pandas :class:`pandas.DataFrames` (e.g.,
produced by :class:`enb.experiments.Experiment` instances) using pyplot.

See https://miguelinux314.github.io/experiment-notebook/analyzing_data.html
for detailed help.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2020/01/01"

from typing import TYPE_CHECKING
import ast
import contextlib
import dataclasses
import difflib
import functools
import os
import math
import shutil
import tempfile
import collections
import collections.abc
import numbers
import re
import time
import traceback
import typing
import warnings
import natsort
import numpy as np
import scipy.stats
import pandas as pd
import enb.tables.table
from enb.tables.table import clean_column_name
from enb.analysis import draw
from enb.config import options
from enb.experiments import TaskFamily
from enb.analysis._plotjob import FACET_OPTIONS, FacetConfig, PlotConfig, PlotJob, PlotResult, PlotBatchError, PlotJobRunner

if TYPE_CHECKING:
    from typing import TypeAlias
    from collections.abc import Callable, Collection, Iterable, Mapping, MutableMapping, Sequence
    from typing import Any, Literal, TypeVar
    from enb._console.reporting import TableProgress
    _T = TypeVar("_T")
    _S = TypeVar("_S", bound="AnalyzerSummary")
    _Columns: TypeAlias = str | Sequence[str | tuple[str, ...]]
    _GroupBy: TypeAlias = str | Sequence[str] | Sequence[TaskFamily] | Callable
    _ColumnToProperties: TypeAlias = MutableMapping[str, enb.tables.table.ColumnProperties]


@dataclasses.dataclass(eq=False)
class PlotRequest:
    """One queued analysis, created by :meth:`Analyzer.plan`. The arguments are those of
    :meth:`Analyzer.get_df`. After the analysis, `summary_df`, `jobs` and `results` are filled
    (`error` instead if the request failed)."""
    full_df: typing.Any
    target_columns: typing.Any = None
    selected_render_modes: typing.Any = None
    output_plot_dir: str | None = None
    group_by: typing.Any = None
    reference_group: str | tuple | None = None
    column_to_properties: MutableMapping | None = None
    show_global: bool | None = None
    show_count: bool | None = None
    output_analysis_dir: str | None = None
    render_kwargs: dict = dataclasses.field(default_factory=dict)
    # Per-request attributes that the analyzer sets on itself while analyzing this request (see subclasses)
    analyzer_state: dict = dataclasses.field(default_factory=dict)
    # Filled by the analysis
    summary_df: typing.Any = None
    jobs: list = dataclasses.field(default_factory=list)
    results: list = dataclasses.field(default_factory=list)
    error: BaseException | None = None
    # Seconds spent in each stage of this request (keys depend on where it ran, see render_all)
    timings: dict = dataclasses.field(default_factory=dict)

    @property
    def output_paths(self) -> list[str]:
        """Paths of the (PDF) figures of this request, once rendered."""
        return [job.output_path for job in self.jobs] or [result.output_path for result in self.results]


#: With `serial_summary=None` (auto), the first request of an analysis is reduced in the main process and timed:
#: if that time multiplied by the number of requests is below this many seconds, everything is reduced in the
#: main process (no pool overhead for tiny work); otherwise the other requests are reduced and drawn by workers.
AUTO_MAIN_PROCESS_SECONDS = 0.5


@dataclasses.dataclass
class WorkerOutcome:
    """What a worker returns for one request: only the (small) summary frame and the figure results."""
    summary_df: typing.Any = None
    results: list = dataclasses.field(default_factory=list)
    error: str | None = None
    traceback: str | None = None
    timings: dict = dataclasses.field(default_factory=dict)
    # Analysis tables written by the worker in a private directory: relative path -> bytes. The main process
    # writes them in request order, so that when several requests write the same file the last one wins,
    # as when they are rendered one after the other.
    files: dict = dataclasses.field(default_factory=dict)


@enb.parallel.parallel()
def parallel_reduce_and_render(payload_bytes: bytes) -> WorkerOutcome:
    """Worker: read the needed columns of the shared dataframe, reduce one request (summary, statistics, tables)
    and draw its figures, returning only the summary dataframe (without the plottable data) and the figure results."""
    # pylint: disable=broad-except
    timings = {}
    private_analysis_dir = None
    try:
        payload = enb.analysis._plotjob.deserialize(payload_bytes)
        if enb.parallel._ray.is_remote_node():
            os.chdir(os.path.expanduser(enb.parallel._ray.remote_project_path()))
        else:
            os.chdir(options.project_root)
        # Setting an option validates it; only change what differs (the directories exist: see render_all)
        if options.plot_dir != payload["plot_dir"]:
            options.plot_dir = payload["plot_dir"]
        private_analysis_dir = tempfile.mkdtemp(prefix="enb_analysis_")
        options.analysis_dir = private_analysis_dir if payload["analysis_dir"] else ""
        analyzer = payload["analyzer"]
        started = time.perf_counter()
        full_df = payload["handle"].read(payload["columns"])
        timings["worker_read"] = time.perf_counter() - started
        request = PlotRequest(full_df=full_df, **payload["request"])
        started = time.perf_counter()
        summary_df, jobs = analyzer._reduce_request(request)
        timings["worker_reduce"] = time.perf_counter() - started
        started = time.perf_counter()
        results = [job.render() for job in jobs]
        timings["worker_render"] = time.perf_counter() - started
        summary_df = summary_df.drop(columns=[c for c in summary_df.columns if "_render-" in str(c)])
        files = {}
        for directory, _, names in os.walk(private_analysis_dir):
            for name in names:
                path = os.path.join(directory, name)
                with open(path, "rb") as table_file:
                    files[os.path.relpath(path, private_analysis_dir)] = table_file.read()
        return WorkerOutcome(summary_df=summary_df, results=results, timings=timings, files=files)
    except Exception as ex:
        return WorkerOutcome(error=repr(ex), traceback=traceback.format_exc(), timings=timings)
    finally:
        if private_analysis_dir:
            shutil.rmtree(private_analysis_dir, ignore_errors=True)


LATEX_TABLE_STATISTICS = ("mean", "median", "min", "max", "sum", "std", "range")


@dataclasses.dataclass
class LatexColumn:
    """One column of :func:`write_latex_table`. The same target column may appear in several table columns, each
    with its own statistic (e.g., one for its minimum and another for its maximum).

    :param column: name of the column of the dataframe to summarize over each group.
    :param statistic: one of :data:`LATEX_TABLE_STATISTICS`; "range" shows "min--max" in one cell
      (just the value if both are equal).
    :param format: how each value is shown: a format spec such as ".1f" or "d"; "sci" for scientific notation
      with one mantissa decimal, as $1.2\\times10^{5}$ ("sci:3" for 3 decimals); or a callable value -> str.
    :param header: column header (plain text, escaped for you). If None, the label of the column in
      `column_to_properties` is used when available, else the cleaned column name.
    """
    column: str
    statistic: str = "mean"
    format: typing.Any = ".1f"
    header: typing.Optional[str] = None


def _latex_value(value, fmt: str | Callable[[Any], object]) -> str:
    if callable(fmt):
        return str(fmt(value))
    if fmt == "sci" or str(fmt).startswith("sci:"):
        decimals = int(fmt[4:]) if ":" in fmt else 1
        mantissa, exponent = f"{float(value):.{decimals}e}".split("e")
        return f"${mantissa}\\times10^{{{int(exponent)}}}$"
    if str(fmt).endswith("d"):
        value = int(round(float(value)))
    return format(value, fmt)


def write_latex_table(full_df: pd.DataFrame, group_by: str, columns: Iterable[LatexColumn | tuple],
                      output_path: str, column_to_properties: Mapping[str, enb.tables.table.ColumnProperties] | None = None,
                      group_name_order: Iterable | None = None, group_header: str | None = None) -> str:
    """Write a standalone booktabs `tabular` (no float, no caption: wrap it and \\input it from your document)
    with one row per group of `full_df[group_by]` and one table column per element of `columns`.

    :param full_df: dataframe with the data, one row per sample (e.g., per file).
    :param group_by: name of the column that defines the rows (e.g., "dataset").
    :param columns: list of :class:`LatexColumn` (or `(column, statistic, format)` tuples). Table columns are shown
      in this order, right-aligned except "range" ones, which are centered.
    :param output_path: path of the .tex file to write; its folder is created if needed.
    :param column_to_properties: optional dict column name -> ColumnProperties, to use their labels as headers.
    :param group_name_order: optional list of group names defining the row order; groups not listed
      are omitted. By default, groups are sorted alphabetically ignoring case.
    :param group_header: header of the first column (default: label of `group_by`, or its cleaned name).
    :return: `output_path`
    """
    columns = [c if isinstance(c, LatexColumn) else LatexColumn(*c) for c in columns]
    for col in columns:
        if col.statistic not in LATEX_TABLE_STATISTICS:
            raise ValueError(f"Unknown statistic {col.statistic!r}: use one of {LATEX_TABLE_STATISTICS}.")
    column_to_properties = column_to_properties or {}

    def label_of(name: str) -> str:
        try:
            return column_to_properties[name].label
        except (KeyError, AttributeError):
            return clean_column_name(name)

    groups = dict(list(full_df.groupby(group_by, sort=False)))
    names = list(group_name_order) if group_name_order is not None \
        else sorted(groups, key=lambda n: str(n).lower())
    names = [n for n in names if n in groups]

    def cell(group: pd.DataFrame, col: LatexColumn) -> str:
        data = group[col.column]
        if col.statistic == "range":
            low, high = _latex_value(data.min(), col.format), _latex_value(data.max(), col.format)
            return low if low == high else f"{low}--{high}"
        return _latex_value(getattr(data, col.statistic)(), col.format)

    header = [group_header if group_header is not None else label_of(group_by)]
    header += [col.header if col.header is not None else label_of(col.column) for col in columns]
    lines = [r"\begin{tabular}{l" + "".join("c" if c.statistic == "range" else "r" for c in columns) + "}",
             r"\toprule",
             " & ".join(f"\\textbf{{{enb._misc.escape_latex(str(h))}}}" for h in header) + r" \\",
             r"\midrule"]
    for name in names:
        lines.append(" & ".join([enb._misc.escape_latex(str(name))] + [cell(groups[name], c) for c in columns])
                     + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w") as handle:
        handle.write("\n".join(lines) + "\n")
    return output_path


def render_all(analyzers: Iterable[Analyzer | tuple[Analyzer, list[PlotRequest]]],
               strict: bool = False) -> list[list[pd.DataFrame]]:
    """Render the queued requests of several analyzers at once: compute them and draw all their figures in a single
    parallel batch, with no global state: the queues live in the analyzer instances.

    Where the reduction of each request runs depends on `serial_summary` of its analyzer: True, in the
    main process (the figures are then drawn by workers, one task per figure); False, in a worker that reads only the
    columns it needs from a copy of the dataframe shared once (`enb.parallel.share`), reduces its request
    and draws its figures, returning only the summary frame (without the plottable data) and the figure paths;
    None (default, automatic), the first request is reduced in the main process and timed, and if the work is
    tiny (`AUTO_MAIN_PROCESS_SECONDS`) or there is a single request, everything stays in the main process,
    so that a one-figure call pays no pool overhead.

    :param analyzers: iterable of :class:`Analyzer` instances (each is rendered with its whole queue), or of
      `(analyzer, requests)` pairs to render only those requests of the analyzer.
    :param strict: if True, the first failing request raises its own exception right away, and a failing figure
      raises :class:`enb.analysis.analyzers.base.PlotBatchError` after the batch. If False (default), failures are
      collected and one :class:`PlotBatchError` is raised at the end, after everything else was produced.
    :return: a list with, for each analyzer, the list of summary dataframes of its requests (in the order planned;
      failed requests are omitted).
    """
    # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    work = []
    for item in analyzers:
        analyzer, requests = item if isinstance(item, tuple) else (item, None)
        if requests is None:
            requests, analyzer._queue = list(analyzer._queue), []
        work.append((analyzer, list(requests)))
    flat = [(analyzer, request) for analyzer, requests in work for request in requests]

    failures = []
    main_jobs = []
    all_results = []

    def fail(analyzer: Analyzer, request: PlotRequest, message: str, exception: BaseException | None = None) -> None:
        request.error = exception if exception is not None else RuntimeError(message)
        label = f"{analyzer.__class__.__name__} {request.target_columns}"
        failures.append((label, message))
        enb.logger.error(f"Error analyzing {label}: {message}")

    def reduce_in_main(analyzer: Analyzer, request: PlotRequest) -> float:
        started = time.perf_counter()
        try:
            # The tables of the request go to its own directory
            global_analysis_dir = options.analysis_dir
            if request.output_analysis_dir != global_analysis_dir:
                options.analysis_dir = request.output_analysis_dir
            try:
                request.summary_df, request.jobs = analyzer._reduce_request(request)
            finally:
                if options.analysis_dir != global_analysis_dir:
                    options.analysis_dir = global_analysis_dir
            main_jobs.extend(request.jobs)
        except Exception as ex:  # pylint: disable=broad-except
            if strict:
                raise
            fail(analyzer, request, repr(ex), ex)
            enb.logger.error(traceback.format_exc())
        request.timings["main_reduce"] = time.perf_counter() - started
        return request.timings["main_reduce"]

    futures, future_owners = [], []
    with contextlib.ExitStack() as shared_stack:
        try:
            for analyzer, _ in work:
                analyzer._stats_cache = {}
                analyzer._stats_cache_hits = 0
            for analyzer, request in flat:
                try:
                    analyzer._normalize_request(request)
                except Exception as ex:  # pylint: disable=broad-except
                    if strict:
                        raise
                    fail(analyzer, request, repr(ex), ex)
            live = [(a, r) for a, r in flat if r.error is None]
            forced_main = [(a, r) for a, r in live if a.serial_summary is True]
            forced_workers = [(a, r) for a, r in live if a.serial_summary is False]
            auto = [(a, r) for a, r in live if a.serial_summary is None]
            to_main, to_workers = list(forced_main), list(forced_workers)
            if auto:
                if len(live) == 1:
                    to_main.extend(auto)
                else:
                    first_seconds = reduce_in_main(*auto[0])
                    rest = auto[1:]
                    if first_seconds * len(auto) <= AUTO_MAIN_PROCESS_SECONDS:
                        to_main.extend(rest)
                    else:
                        to_workers.extend(rest)

            # Requests reduced by workers: each distinct dataframe is shared once, with the union of the
            # columns that its requests need
            if to_workers:
                # The directories are made before the workers set them as options and write in them
                for directory in (options.plot_dir, options.analysis_dir):
                    if directory:
                        os.makedirs(directory, exist_ok=True)
                started = time.perf_counter()
                needed = {}
                for analyzer, request in to_workers:
                    columns = analyzer._needed_columns(request)
                    entry = needed.setdefault(id(request.full_df), [request.full_df, set()])
                    if columns is None or entry[1] is None:
                        entry[1] = None
                    else:
                        entry[1].update(columns)
                handles = {}
                for key, (full_df, columns) in needed.items():
                    columns = list(full_df.columns) if columns is None else [c for c in full_df.columns if c in columns]
                    handles[key] = (shared_stack.enter_context(enb.parallel.share(full_df[columns])).handle(),
                                    columns)
                write_seconds = (time.perf_counter() - started) / len(to_workers)
                for analyzer, request in to_workers:
                    handle, columns = handles[id(request.full_df)]
                    payload = enb.analysis._plotjob.serialize(dict(
                        analyzer=analyzer, handle=handle, columns=columns,
                        plot_dir=options.plot_dir, analysis_dir=request.output_analysis_dir,
                        request={f.name: getattr(request, f.name) for f in dataclasses.fields(request)
                                 if f.name in _REQUEST_ARGUMENTS}))
                    request.timings["share_write"] = write_seconds
                    futures.append(parallel_reduce_and_render.start(payload))
                    future_owners.append((analyzer, request))
            for analyzer, request in to_main:
                reduce_in_main(analyzer, request)
        finally:
            for analyzer, _ in work:
                analyzer._stats_cache = None

        runner = PlotJobRunner(main_jobs, progress_owner=work[0][0] if work else None)
        main_results = runner.run(extra_futures=futures)
        outcomes = runner.extra_results

    by_path = {result.output_path: result for result in main_results}
    all_results.extend(main_results)
    for (analyzer, request), outcome in zip(future_owners, outcomes):
        request.timings.update(outcome.timings)
        if outcome.error is not None:
            fail(analyzer, request, outcome.error)
            enb.logger.error(outcome.traceback)
            continue
        request.summary_df, request.results = outcome.summary_df, outcome.results
        all_results.extend(outcome.results)
        for relative_path, content in outcome.files.items():
            table_path = os.path.join(request.output_analysis_dir, relative_path)
            os.makedirs(os.path.dirname(table_path), exist_ok=True)
            with open(table_path, "wb") as table_file:
                table_file.write(content)
    for _, requests in work:
        for request in requests:
            if not request.results:
                request.results = [by_path[path] for path in request.output_paths if path in by_path]
    seen_paths = set()
    for result in all_results:
        if result.output_path in seen_paths:
            enb.logger.warn(f"Several plots write {result.output_path}; which one remains is not defined.")
        seen_paths.add(result.output_path)
    failures.extend((r.output_path, r.error) for r in all_results if not r.ok)
    for result in all_results:
        if not result.ok:
            enb.logger.error(f"Error rendering {result.output_path}: {result.error}\n{result.traceback}")
    if failures:
        raise PlotBatchError(failures, all_results)
    return [[r.summary_df for r in requests if r.error is None] for _, requests in work]


_REQUEST_ARGUMENTS = ("target_columns", "selected_render_modes", "output_plot_dir", "group_by", "reference_group",
                      "column_to_properties", "show_global", "show_count", "output_analysis_dir", "render_kwargs",
                      "analyzer_state")


@enb.config.aini.managed_attributes
class Analyzer(enb.tables.table.ATable):
    """Base class for all enb analyzers.

    A |DataFrame| instance with analysis results can be obtained by calling
    get_df. In addition, if render_plots is used in that function, one or
    more figures will be produced. What plots are generated (if any) is based
    on the values of the self.selected_render_modes list, which must contain
    only elements in self.valid_render_modes.

    Data analysis is done through a surrogate
    :class:`enb.analysis.analyzers.base.AnalyzerSummary` subclass, which is used to obtain
    the returned analysis results. Subclasses of
    :class:`enb.analysis.analyzers.base.Analyzer` then perform any requested plotting.

    Rendering is performed for all modes contained
    self.selected_render_modes, which must be in self.valid_render_modes.

    The `@enb.config.aini.managed_attributes` decorator overwrites the class
    ("static") properties upon definition, with values taken from .ini
    configuration files. The decorator can be added to any Analyzer subclass,
    and parameters can be managed within the full-qualified name of the
    class, e.g., using a "[enb.analysis.Analyzer]" section header in any of
    the .ini files detected by enb.
    """
    _ini_section = "enb.analysis.Analyzer"
    # List of allowed rendering modes for the analyzer
    valid_render_modes = set()
    # Selected render modes (by default, all of them)
    selected_render_modes = set(valid_render_modes)
    # If more than one group is present, they are shown in the same subplot
    # instead of in different rows
    combine_groups = False

    # If not None, it must be a list of matplotlibrc styles (names or file paths)
    style_list = None
    # Default figure width
    fig_width = 5.0
    # Default figure height
    fig_height = 4.0
    # Relative horizontal margin added to plottable data in figures, e.g. 0.1 for a 10% margin
    horizontal_margin = 0
    # Relative vertical margin added to plottable data in figures, e.g. 0.1 for a 10% margin
    vertical_margin = 0
    # Margin between group rows (None to use matplotlib's default)
    group_row_margin = None

    # Show grid lines at the major ticks?
    show_grid = None  # None: no grid, unless the style has one (see enb.analysis.render.STYLES_WITH_GRID)
    # Show grid lines at the minor ticks?
    show_subgrid = None
    # Transparency (between 0 and 1) of the main grid, if shown
    grid_alpha = 0.6
    # Transparency (between 0 and 1) of the subgrid, if shown
    subgrid_alpha = 0.4
    # Tick mark direction ("in", "out" or "inout")
    tick_direction = "in"

    # If applicable, show a horizontal +/- 1 standard deviation bar centered on the average
    show_x_std = False
    # If applicable, show a vertical +/- 1 standard deviation bar centered on the average
    show_y_std = False
    # If True, display group legends when applicable
    show_legend = True
    # Default number of columns inside the legend
    legend_column_count = 2
    # Legend position (if configured to be shown). It can be "title" to show it above the plot,
    # or any matplotlib-recognized argument for the loc parameter of legend()
    legend_position = "title"
    # If more than one group is displayed, when applicable, adjust plots to use the same scale in every subplot?
    common_group_scale = True
    # Largest number of distinct values of a `facet_by` column (one panel each) that is accepted
    max_facet_count = 12
    # The groups of the request that is being reduced, if group_by has several columns (see _GroupLevels)
    _group_levels = None
    # Ranges that replace those of the data while the panels of a `facet_by` figure are analyzed (see _reduce_facets)
    _facet_ranges = None
    # Whether the `facet_by` option (a grid of panels) is available
    _supports_facets = True

    # Main title to be displayed
    plot_title = None
    # Y position of the main title, if not None. If None, an attempt is automatically made
    # to avoid overlapping with the axes and legend
    title_y = None
    # Show the number of elements in each group?
    show_count = True
    # Show a group containing all elements?
    show_global = False
    # Name of the global group
    global_group_name = "All"
    # If a reference group is used as baseline, should it be shown in the analysis itself?
    show_reference_group = True

    # Main marker size
    main_marker_size = 4
    # Secondary (e.g., individual data) marker size
    secondary_marker_size = 2
    # Thickness of secondary plot lines
    secondary_line_width = 1
    # Main plot element alpha
    main_alpha = 0.5
    # Thickness of the main plot lines
    main_line_width = 2
    # Secondary plot element alpha (often overlaps with data using main_alpha)
    secondary_alpha = 0.3
    # If a semilog y axis is used, y_min will be at least this large to avoid math domain errors
    semilog_y_min_bound = 1e-5

    # Number of decimals used when showing decimal values in latex
    latex_decimal_count = 3

    # Where the requests of render() are reduced (summary, statistics, tables): True, in the main process; False,
    # each in a worker that reads the columns it needs from a shared copy of the dataframe and also draws its
    # figures; None (default), automatic: in the main process if the work is tiny (see render_all).
    # The rows of one summary table are always computed in the process that reduces the request.
    serial_summary = None
    # If True, workers get all the columns of the dataframe, not only the target and grouping columns.
    # Set it in analyzers whose custom summaries read other columns.
    share_all_columns = False

    def __init__(self, csv_support_path: str | None = None, column_to_properties: _ColumnToProperties | None = None,
                 progress_report_period: float | None = None) -> None:
        # Analyzers compute their results from the dataframe they are given: they are not stored by default
        super().__init__(csv_support_path=csv_support_path,
                         column_to_properties=column_to_properties,
                         progress_report_period=progress_report_period, persist=False)
        # Requests planned with plan() and not rendered yet
        self._queue = []
        # Column statistics shared by the requests of one render() call (None outside of it)
        self._stats_cache = None
        self._stats_cache_hits = 0
        self._stats_scope_token = None
        self.valid_render_modes = set(self.valid_render_modes)
        self.selected_render_modes = set(self.selected_render_modes)
        for mode in self.selected_render_modes:
            if mode not in self.valid_render_modes:
                raise SyntaxError(
                    f"Selected mode {repr(mode)} not in the "
                    f"list of available modes ({repr(self.valid_render_modes)}. "
                    f"(self.selected_render_modes = {self.selected_render_modes})")

    def plan(self, full_df: pd.DataFrame, target_columns: _Columns | None = None,
             selected_render_modes: str | Collection[str] | None = None, output_plot_dir: str | None = None,
             group_by: _GroupBy | None = None, reference_group: str | tuple | None = None,
             column_to_properties: _ColumnToProperties | None = None, show_global: bool | None = None,
             show_count: bool | None = None, plot_config: PlotConfig | None = None,
             output_analysis_dir: str | None = None, **render_kwargs) -> PlotRequest:
        """Queue the analysis (and figures) of a dataframe, without computing anything yet.
        Call :meth:`render` (or :func:`enb.analysis.analyzers.base.render_all`, to include other analyzers)
        to compute all queued requests and draw their figures in parallel. The parameters are those of
        :meth:`get_df`, which is equivalent to ``plan`` followed by ``render`` for a single request.

        The request keeps a reference to `full_df` (not a copy) until it is rendered: do not modify the
        dataframe in between. Analyzer attributes (e.g., ``show_grid``) are read when the request is
        rendered, not when it is planned.

        :param plot_config: optional :class:`enb.analysis.analyzers.base.PlotConfig` with the drawing and output options of the
          figures of this request. Only the fields that differ from the PlotConfig defaults are used, and
          keyword arguments in render_kwargs take precedence over them.
        :param output_analysis_dir: path of the directory where the analysis tables (csv, tex) of this request are
          saved, as `output_plot_dir` does for the figures. If None, `enb.config.options.analysis_dir` is used;
          if it is an empty string, no tables are saved.
        :return: a :class:`enb.analysis.analyzers.base.PlotRequest`. After the analysis, its `summary_df` attribute holds the
          returned dataframe, and `jobs` and `results` the figures drawn.
        """
        # pylint: disable=too-many-arguments
        # ATable get_df is not called here, the flag is changed to avoid incorrect warning messages
        self._was_get_df_called = True
        if plot_config is not None:
            defaults = PlotConfig()
            render_kwargs = {**{f.name: getattr(plot_config, f.name) for f in dataclasses.fields(PlotConfig)
                                if getattr(plot_config, f.name) != getattr(defaults, f.name)},
                             **render_kwargs}
        request = PlotRequest(
            full_df=full_df, target_columns=target_columns, selected_render_modes=selected_render_modes,
            output_plot_dir=output_plot_dir, group_by=group_by, reference_group=reference_group,
            column_to_properties=column_to_properties, show_global=show_global, show_count=show_count,
            output_analysis_dir=output_analysis_dir, render_kwargs=dict(render_kwargs))
        self._queue.append(request)
        return request

    def render(self) -> list[pd.DataFrame]:
        """Compute the analysis of all queued requests, write their tables, draw all their figures in
        parallel (one task per figure, with one progress panel) and empty the queue. Column statistics shared by
        several requests (same dataframe object, grouping and columns) are computed once.

        A failing request or figure does not prevent the others from being produced; a
        :class:`enb.analysis.analyzers.base.PlotBatchError` summarizing the failures is raised at the end.

        :return: the list of summary dataframes, one per request, in the order in which they were planned.
          Failed requests are not included (see the error).
        """
        return render_all([self])[0]

    def get_df(self, full_df: pd.DataFrame, target_columns: _Columns | None,
               selected_render_modes: str | Collection[str] | None = None, output_plot_dir: str | None = None,
               group_by: _GroupBy | None = None, reference_group: str | tuple | None = None,
               column_to_properties: _ColumnToProperties | None = None, show_global: bool | None = None,
               show_count: bool | None = None, **render_kwargs) -> pd.DataFrame:
        """
        Analyze a :class:`pandas.DataFrame` instance, optionally producing
        plots, and returning the computed dataframe with the analysis results.
        This is a convenience wrapper: :meth:`plan` followed by the rendering of that single request
        (requests planned earlier stay queued); use :meth:`plan` and :meth:`render` (or
        :func:`enb.analysis.analyzers.base.render_all`) to draw several figures in parallel.

        Rendering is performed for all modes contained
        self.selected_render_modes, which must be in self.valid_render_modes.
        You can pass additional parameters for rendering in render_kwargs,
        which will in turn be sent to enb.analysis.render.render_plds_by_group.

        :param full_df: full DataFrame instance with data to be plotted
          and/or analyzed.
        :param target_columns: columns to be analyzed. Typically, a list of
          column names, although each subclass may redefine the accepted format
          (e.g., pairs of column names). If None, all scalar, non string
          columns are used.
        :param selected_render_modes: a potentially empty list of mode names,
          all of which must be in self.valid_render_modes. Each mode represents
          a type of analysis or plotting. A single string can also be passed.
        :param group_by: if not None, the name of the column to be used for
          grouping.
        :param reference_group: if not None, the reference group name against
          which data are to be analyzed.
        :param output_plot_dir: path of the directory where the plot/plots
          is/are to be saved. If None, the default output plots path given by
          `enb.config.options` is used.
        :param column_to_properties: dictionary with ColumnProperties
          entries. ATable instances provide it in the
          :attr:`column_to_properties` attribute, :class:`Experiment` instances
          can also use the :attr:`joined_column_to_properties` attribute to
          obtain both the dataset and experiment's columns.
        :param show_global: if True, a group containing all elements is also
          included in the analysis. If None, self.show_count is used.
        :param show_count: if True or False, it determines whether the number
          of elements in each group is shown next to its name. If None,
          self.show_count is used.
        :param render_kwargs: additional parameters for rendering in render_kwargs,
          which will in turn be sent to enb.analysis.render.render_plds_by_group

        :return: a |DataFrame| instance with analysis results
        """
        # pylint: disable=too-many-arguments
        return self._render_now(self.plan(
            full_df=full_df, target_columns=target_columns, selected_render_modes=selected_render_modes,
            output_plot_dir=output_plot_dir, group_by=group_by, reference_group=reference_group,
            column_to_properties=column_to_properties, show_global=show_global, show_count=show_count,
            **render_kwargs))

    def _render_now(self, request: PlotRequest) -> pd.DataFrame:
        """Take a just planned request out of the queue, render it alone (strictly: its own exception is raised
        if it fails) and return its summary dataframe. Used by :meth:`get_df` and its overrides."""
        self._queue.remove(request)
        try:
            return render_all([(self, [request])], strict=True)[0][0]
        finally:
            enb.logger.info("")

    def __del__(self) -> None:
        """Warn if the analyzer is destroyed with requests that were planned but never rendered."""
        try:
            pending = len(self.__dict__.get("_queue") or ())
            if pending:
                msg = f"\nWARNING: Instance {self.__class__.__name__} was destroyed with {pending} planned " \
                      f"request(s) that were never rendered (their figures were not drawn).\n" \
                      f"Please call its render() method, or enb.analysis.analyzers.base.render_all, after plan()."
                try:
                    enb.logger.warn(msg)
                except Exception:  # pylint: disable=broad-except
                    # The enb.logger subsystem is not available anymore
                    print(msg)
        except Exception:  # pylint: disable=broad-except
            pass
        super().__del__()

    def __getstate__(self) -> dict[str, Any]:
        """The queue and the statistics cache are not sent with the analyzer to the workers."""
        state = dict(self.__dict__)
        state["_queue"] = []
        state["_stats_cache"] = None
        return state

    def _normalize_request(self, request: PlotRequest) -> None:
        """Resolve, in the main process, the request arguments that depend on the dataframe or on global options
        (default target columns, a single column name, default output directory), and complete
        column_to_properties for every column of the dataframe (as the analysis always did)."""
        full_df = request.full_df
        if request.target_columns is None:
            request.target_columns = [c for c in full_df.columns if isinstance(full_df.iloc[0][c], numbers.Number)]
            if not request.target_columns:
                raise ValueError(f"Cannot find any numeric columns in {repr(full_df.columns)} "
                                 f"and no specific column was chosen")
        elif isinstance(request.target_columns, str):
            request.target_columns = [request.target_columns]
        if request.output_plot_dir is None:
            request.output_plot_dir = options.plot_dir
        if request.output_analysis_dir is None:
            request.output_analysis_dir = options.analysis_dir
        if request.column_to_properties is None:
            request.column_to_properties = collections.OrderedDict()
        for column in full_df.columns:
            if column not in request.column_to_properties:
                request.column_to_properties[column] = enb.tables.table.ColumnProperties(clean_column_name(column))
        self._group_levels_as_facets(request)
        self._check_facets(request)

    def _group_levels_as_facets(self, request: PlotRequest) -> None:
        """If the only render mode is the histogram and group_by has two columns, the second one defines the panels
        (facet_by) and the first one the groups of each panel, which is cleaner than one row per combination. Not done
        with a baseline, with group_layout="flat", with an explicit facet_by or with more than max_facet_count panels."""
        kwargs, group_by = request.render_kwargs, request.group_by
        modes = request.selected_render_modes
        modes = {modes} if isinstance(modes, str) else set(self.selected_render_modes if modes is None else modes)
        if (modes != {"histogram"} or kwargs.get("facet_by") is not None or kwargs.get("group_layout", "auto") != "auto"
                or request.reference_group is not None or not self._supports_facets
                or not isinstance(group_by, (list, tuple)) or len(group_by) != 2
                or not all(isinstance(g, str) and g in request.full_df.columns for g in group_by)
                or request.full_df[group_by[1]].nunique() > self.max_facet_count):
            return
        request.group_by = group_by[0]
        kwargs["facet_by"] = group_by[1]

    def _check_facets(self, request: PlotRequest) -> None:
        """Raise a ValueError if the `facet_by` option of the request does not name a column of the dataframe, or
        the column has no values or more distinct values than `max_facet_count`."""
        facet_by = request.render_kwargs.get("facet_by")
        if facet_by is None:
            return
        if not self._supports_facets:
            raise ValueError(f"{self.__class__.__name__} does not support facet_by (a grid of panels).")
        columns = list(request.full_df.columns)
        if not isinstance(facet_by, str) or facet_by not in columns:
            close = difflib.get_close_matches(str(facet_by), [str(c) for c in columns], n=3)
            raise ValueError(
                f"facet_by={facet_by!r} is not a column of the dataframe. Available columns: "
                f"{', '.join(repr(c) for c in columns)}." + (f" Did you mean {' or '.join(repr(c) for c in close)}?"
                                                              if close else ""))
        count = request.full_df[facet_by].nunique()
        if count == 0:
            raise ValueError(f"The facet_by column {facet_by!r} has no values (all are missing).")
        if count > self.max_facet_count:
            raise ValueError(
                f"The facet_by column {facet_by!r} has {count} distinct values, more than the {self.max_facet_count} "
                f"panels that are allowed (one per value): select a subset with where=, or use another column.")

    def _needed_columns(self, request: PlotRequest) -> set[str] | None:
        """Names of the dataframe columns a worker needs to reduce the request: the target and grouping columns
        (and the task and family columns, if present), or None for all columns (if share_all_columns is True or the
        grouping is a callable). Analyzers whose summaries read other columns must set share_all_columns."""
        if self.share_all_columns:
            return None
        columns = []
        for selection in request.target_columns:
            columns.extend([selection] if isinstance(selection, str) else list(selection))
        facet_by = request.render_kwargs.get("facet_by")
        if isinstance(facet_by, str):
            columns.append(facet_by)
        group_by = request.group_by
        if group_by is None:
            pass
        elif isinstance(group_by, str):
            columns.append(group_by)
        elif is_family_grouping(group_by):
            columns.extend(["family_label", "task_name"])
        elif isinstance(group_by, (list, tuple)) and all(isinstance(g, str) for g in group_by):
            columns.extend(group_by)
        else:
            return None
        columns.extend(c for c in ("task_name", "family_label") if c in request.full_df.columns)
        return set(columns)

    def _prepare_request(self, request: PlotRequest) -> pd.DataFrame:
        """Hook for subclasses: called before a request is reduced. Return the dataframe to analyze (by default,
        the one passed to plan). Subclasses may set per-request state in self (cleared in
        :meth:`_finish_request`)."""
        return request.full_df

    def _finish_request(self, request: PlotRequest) -> None:
        """Hook for subclasses: called after a request was reduced, also if it failed."""

    def _reduce_request(self, request: PlotRequest) -> tuple[pd.DataFrame, list[PlotJob]]:
        """Compute the summary dataframe of a request and write its analysis tables. Return
        (summary_df, list of PlotJob). Figures are not drawn here."""
        # pylint: disable=too-many-arguments
        full_df = self._prepare_request(request)
        self._stats_scope_token = id(request.full_df) if self._stats_cache is not None else None
        render_kwargs = dict(request.render_kwargs)
        facet_by = render_kwargs.pop("facet_by", None)
        facet_order = render_kwargs.pop("facet_order", None)
        try:
            if facet_by is not None:
                return self._reduce_facets(request, full_df, facet_by, facet_order, render_kwargs)
            return self._reduce_request_df(
                full_df, request.target_columns, request.selected_render_modes,
                request.output_plot_dir, request.group_by, request.reference_group,
                request.column_to_properties, request.show_global, request.show_count,
                **render_kwargs)
        finally:
            self._stats_scope_token = None
            self._finish_request(request)

    def _reduce_facets(self, request: PlotRequest, full_df: pd.DataFrame, facet_by: str, facet_order: Iterable | None,
                       render_kwargs: dict[str, Any]) -> tuple[pd.DataFrame, list[PlotJob]]:
        """Like the reduction of a normal request, for the `facet_by` option: the data of each value of that column
        is analyzed on its own (its groups all in one panel), and each figure is one job that holds all the panels.
        Return (summary dataframe of all panels, with their value in the column `facet_value`, list of PlotJob)."""
        # pylint: disable=too-many-locals
        values = _facet_values(full_df[facet_by], facet_order)
        facet_options = {name: render_kwargs[name] for name in FACET_OPTIONS if name in render_kwargs}
        render_kwargs = {k: v for k, v in render_kwargs.items() if k not in FACET_OPTIONS}
        render_kwargs.update(combine_groups=True, group_layout="flat")
        group_name_order = render_kwargs.pop("group_name_order", None)
        show_count = request.show_count if request.show_count is not None else False
        facet = FacetConfig(**facet_options)
        share_x, share_y = facet.share_x, facet.share_y
        self._facet_ranges = self._facet_column_ranges(request, full_df, share_x)
        scope = self._stats_scope_token
        analysis_dir = options.analysis_dir
        summaries, jobs_by_value = [], {}
        try:
            for value in values:
                self._stats_scope_token = None if scope is None else (scope, facet_by, value)
                if analysis_dir:
                    # The tables of each panel have their own subdirectory
                    options.analysis_dir = os.path.join(analysis_dir, f"facet__{facet_by}__{_file_safe(value)}")
                summary_df, jobs = self._reduce_request_df(
                    full_df[full_df[facet_by] == value], request.target_columns, request.selected_render_modes,
                    request.output_plot_dir, request.group_by, request.reference_group,
                    request.column_to_properties, request.show_global, show_count, **render_kwargs)
                summaries.append(summary_df.assign(facet_value=value))
                jobs_by_value[value] = jobs
        finally:
            options.analysis_dir = analysis_dir
            self._facet_ranges = None
        merged_jobs = []
        for panel_jobs in zip(*jobs_by_value.values()):
            merged_jobs.append(self._merge_facet_jobs(
                dict(zip(values, panel_jobs)), facet_by, facet, group_name_order, render_kwargs))
        return pd.concat(summaries), merged_jobs

    def _facet_column_ranges(self, request: PlotRequest, full_df: pd.DataFrame, share_x: bool) -> dict:
        """Dict column -> (minimum, maximum) that replaces the range of the data of each panel when the panels are
        analyzed, so that, e.g., all histograms have the same bins. By default, none."""
        # pylint: disable=unused-argument
        return {}

    def _merge_facet_jobs(self, jobs_by_value: dict[Any, PlotJob], facet_by: str, facet: FacetConfig,
                          group_name_order: Sequence | None, render_kwargs: dict[str, Any]) -> PlotJob:
        """Combine the jobs that draw the same figure for each value of the facet column into one job with all the
        panels, whose groups are in the same order in all of them, with the limits of the shared axes merged."""
        # pylint: disable=too-many-arguments,too-many-locals
        values, jobs = list(jobs_by_value), list(jobs_by_value.values())
        first = jobs[0]
        group_names = {}
        for job in jobs:
            group_names.update({name: None for name in job.pds_by_group_name})
        names = enb.analysis.render._get_sorted_group_names(  # pylint: disable=protected-access
            group_name_order=group_name_order, pds_by_group_name=group_names) if group_names else []
        labels = {}
        for job in reversed(jobs):
            labels.update(job.y_labels_by_group_name or {})
        limits = {value: {key: getattr(job.config, key) for key in ("x_min", "x_max", "y_min", "y_max")
                          if _is_finite_number(getattr(job.config, key))}
                  for value, job in jobs_by_value.items()}
        for shared, key, merge in ((facet.share_x, "x_min", min), (facet.share_x, "x_max", max),
                                   (facet.share_y, "y_min", min), (facet.share_y, "y_max", max)):
            found = [panel[key] for panel in limits.values() if key in panel]
            if shared and found:
                for panel in limits.values():
                    panel[key] = merge(found)
        config = dataclasses.replace(
            first.config, fig_width=render_kwargs.get("fig_width"), fig_height=render_kwargs.get("fig_height"))
        stem, extension = os.path.splitext(first.output_path)
        merged = dataclasses.replace(
            first, output_path=f"{stem}-facetby__{facet_by}{extension}", config=config,
            label=f"{first.label} facet {facet_by}", pds_by_group_name={},
            pds_by_panel={value: job.pds_by_group_name for value, job in jobs_by_value.items()},
            facet_column=facet_by, facet=facet, panel_limits=limits, group_name_order=names, y_labels_by_group_name=labels)
        return self._finish_merged_facet_job(merged)

    def _finish_merged_facet_job(self, job: PlotJob) -> PlotJob:
        """Hook for subclasses: adjust the job that combines the panels (see :meth:`_merge_facet_jobs`)."""
        return job

    def _apply_group_layout(self, job: PlotJob, levels: _GroupLevels,
                            column_to_properties: _ColumnToProperties | None) -> None:
        """Distribute the groups of a figure whose `group_by` has several columns (`group_layout="auto"`): in the
        plots with a row per group (boxplot, bars), the rows of a first level value make a cluster, separated from the
        others by a gap and named once, and the color is that of the other levels; in the plots that draw
        the groups together (scatter, line) the color is that of the first level and the marker that of the others, and
        the legend shows the two separately."""
        # pylint: disable=too-many-locals
        names = list(job.pds_by_group_name)
        if not names:
            return
        label_of = lambda columns: levels.separator.join(  # pylint: disable=unnecessary-lambda-assignment
            _column_label(column_to_properties, column) for column in columns)
        colors, markers = enb.analysis.render.color_cycle, enb.analysis.render.marker_cycle
        split = {name: levels.levels_of(name) for name in names}
        known = set(levels.display.values())
        firsts = natsort.natsorted({f for n, (f, _) in split.items() if n in known}, alg=natsort.IGNORECASE)
        rests = natsort.natsorted({r for n, (_, r) in split.items() if n in known}, alg=natsort.IGNORECASE)
        # Groups that are not a combination of values (the "All" group) are neutral
        neutral = "tab:gray"
        if job.render_mode in ("boxplot", "hbar"):
            by_rest = {rest: colors[i] for i, rest in enumerate(rests)}
            if job.color_by_group_name is None:
                job.color_by_group_name = {n: by_rest.get(split[n][1], neutral) if n in known else neutral
                                           for n in names}
            order = [n for n in (job.group_name_order or []) if n in job.pds_by_group_name]
            order += natsort.natsorted(
                (n for n in names if n not in order),
                key=lambda n: (n not in known, split[n][0], split[n][1]), alg=natsort.IGNORECASE)
            positions, clusters, previous = {}, [], None
            position = 0.0
            for name in reversed(order):
                first = split[name][0] if name in known else None
                if previous is not None and (first is None or first != previous[0]):
                    position += CLUSTER_GAP
                if previous is None or first is None or first != previous[0]:
                    clusters.append([first, []])
                positions[name] = position
                clusters[-1][1].append(position)
                previous = (first,)
                position += 1
            for name, plds in job.pds_by_group_name.items():
                for pld in plds:
                    if isinstance(pld, draw.VerticalLine):
                        continue
                    if job.render_mode == "boxplot":
                        pld.y_values = [positions[name]] * len(pld.y_values)
                    else:
                        pld.x_values = (positions[name],)
            ordered = sorted(order, key=positions.get)
            labels = job.y_labels_by_group_name or {}
            job.y_tick_list = [positions[n] for n in ordered]
            job.y_tick_label_list = [
                labels.get(n, n).replace(n, split[n][1], 1) if n in known and split[n][1] else labels.get(n, n)
                for n in ordered]
            job.config.y_min, job.config.y_max = -0.5, position - 1 + 0.5
            job.row_clusters = [(first, sum(rows) / len(rows)) for first, rows in clusters
                                if first is not None and any(split[n][1] for n in order if split[n][0] == first)]
            if rests and rests != [""]:
                job.grouped_legend = dict(colors={rest: by_rest[rest] for rest in rests if rest},
                                          color_title=label_of(levels.columns[1:]),
                                          color_style="patch")
                job.config.show_legend = True
            # Room for the gaps (the renderer has a height of its own if there is none)
            if job.render_mode == "hbar" and job.config.fig_height == 0.5 + 0.5 * len(names):
                job.config.fig_height = 0.5 + 0.5 * position
            elif job.config.fig_height is None:
                job.config.fig_height = max(3, 0.5 * position)
        elif job.render_mode in ("line", "scatter") and job.pds_by_panel is None:
            by_first = {first: colors[i] for i, first in enumerate(firsts)}
            by_rest = {rest: markers[i] for i, rest in enumerate(rests)}
            if job.color_by_group_name is None:
                job.color_by_group_name = {n: by_first.get(split[n][0], neutral) if n in known else neutral
                                           for n in names}
            job.marker_by_group_name = {n: by_rest.get(split[n][1], "o") for n in names}
            legend_colors = {first: by_first[first] for first in firsts}
            legend_colors.update({n: neutral for n in names if n not in known})
            job.grouped_legend = dict(
                colors=legend_colors, color_title=label_of(levels.columns[:1]),
                markers={rest: by_rest[rest] for rest in rests if rest}, marker_title=label_of(levels.columns[1:]))
            if not job.config.combine_groups:
                job.config.combine_groups = True
                job.config.show_legend = True

    def _reduce_request_df(self, full_df: pd.DataFrame, target_columns: _Columns,
                           selected_render_modes: str | Collection[str] | None, output_plot_dir: str | None,
                           group_by: _GroupBy | None, reference_group: str | tuple | None,
                           column_to_properties: _ColumnToProperties | None, show_global: bool | None,
                           show_count: bool | None, **render_kwargs) -> tuple[pd.DataFrame, list[PlotJob]]:
        # pylint: disable=arguments-differ,too-many-arguments
        group_layout = render_kwargs.pop("group_layout", "auto")
        if group_layout not in ("auto", "flat"):
            raise ValueError(f"group_layout must be 'auto' or 'flat', not {group_layout!r}.")
        group_levels = _GroupLevels.of(full_df, group_by, render_kwargs.pop("group_label_separator", ", "))
        if group_levels is not None:
            reference_group = group_levels.to_raw(reference_group)
        original_show_reference_group = self.show_reference_group
        show_count = show_count if show_count is not None else self.show_count
        show_global = show_global if show_global is not None else self.show_global

        if self.csv_support_path is not None and (
                os.path.exists(self.csv_support_path) or (
                self.persistence_folder is not None and os.path.exists(self.persistence_folder))):
            # Analyzer classes store their persistence, but they erase when
            # get_df is called, so that analysis is always performed (which
            # is as expected, since the experiment results being analyzed
            # cannot be assumed to be the same as the previous invocation of
            # this analyzer's get_df method).
            self.remove_persistence()
            enb.logger.debug(
                f"Removed {self.csv_support_path} to allow "
                f"re-analysis with {self.__class__.__name__}.")

        try:
            original_srm = self.selected_render_modes
            if isinstance(selected_render_modes, str):
                selected_render_modes = [selected_render_modes]
            if selected_render_modes is None:
                srm = set(self.selected_render_modes)
            else:
                srm = set(selected_render_modes)
            self.selected_render_modes = srm

            def normalized_wrapper(self, full_df, target_columns, output_plot_dir,
                                   selected_render_modes, group_by, reference_group,
                                   column_to_properties,
                                   **render_kwargs):
                # pylint: disable=too-many-arguments

                # Get the summary table with the requested data analysis
                enb.logger.info(
                    f"Analyzing {len(target_columns)} target{'s' if len(target_columns) != 1 else ''} "
                    f"with {self.__class__.__name__}...")
                summary_table = self.build_summary_atable(
                    full_df=full_df,
                    target_columns=target_columns,
                    group_by=group_by,
                    reference_group=reference_group,
                    include_all_group=show_global,
                    **render_kwargs)

                old_nnr = options.no_new_results
                try:
                    options.no_new_results = False
                    summary_df = summary_table.get_df()
                finally:
                    options.no_new_results = old_nnr

                selected_render_modes = selected_render_modes if srm is None else srm

                # Collect the figures to be drawn (not drawn here). If the groups are defined by several columns, the
                # figures name them with readable labels (the tables keep their names)
                render_df, render_reference, render_extra = summary_df, reference_group, render_kwargs
                if group_levels is not None:
                    render_df = group_levels.render_summary(summary_df)
                    render_reference = group_levels.to_display(reference_group)
                    render_extra = dict(render_kwargs)
                    if render_extra.get("group_name_order") is not None:
                        render_extra["group_name_order"] = [
                            group_levels.to_display(name) for name in render_extra["group_name_order"]]
                self._group_levels = group_levels
                try:
                    plot_jobs = self.render_all_modes(
                        summary_df=render_df,
                        target_columns=target_columns,
                        output_plot_dir=output_plot_dir,
                        reference_group=render_reference,
                        group_by=group_by,
                        column_to_properties=column_to_properties,
                        selected_render_modes=selected_render_modes,
                        **render_extra)
                finally:
                    self._group_levels = None
                if group_levels is not None and group_layout == "auto":
                    for job in plot_jobs:
                        self._apply_group_layout(job, group_levels, column_to_properties)

                self.save_analysis_tables(
                    group_by=group_by,
                    reference_group=reference_group,
                    selected_render_modes=selected_render_modes,
                    summary_df=summary_df,
                    summary_table=summary_table,
                    target_columns=target_columns,
                    column_to_properties=column_to_properties,
                    **render_kwargs)

                # Return the summary result dataframe and the figures to draw
                return summary_df, plot_jobs

            normalized_wrapper = self.__class__.normalize_parameters(
                fun=normalized_wrapper,
                group_by=group_by,
                column_to_properties=column_to_properties,
                target_columns=target_columns,
                reference_group=reference_group,
                output_plot_dir=output_plot_dir,
                selected_render_modes=selected_render_modes)

            return normalized_wrapper(self=self, full_df=full_df,
                                      show_count=show_count, **render_kwargs)
        finally:
            self.selected_render_modes = original_srm
            self.show_reference_group = original_show_reference_group


    def render_all_modes(
            self,
            # Dynamic arguments with every call
            summary_df: pd.DataFrame, target_columns: _Columns, output_plot_dir: str | None,
            reference_group: str | tuple | None, group_by: _GroupBy | None,
                         column_to_properties: _ColumnToProperties | None,
            # Arguments normalized by the
            # @enb.analysis.analyzers.base.Analyzer.normalize_parameters, in turn
            # manageable through .ini configuration files via the
            # @enb.config.aini.managed_attributes decorator.
            selected_render_modes: str | Collection[str] | None, show_global: bool | None, show_count: bool | None,
            # Rendering options, directly passed to
            # render.render_plds_by_group
            **render_kwargs) -> list[PlotJob]:
        """Build the :class:`enb.analysis.analyzers.base.PlotJob` of every target mode and column, to be drawn into
        output_plot_dir by :meth:`render`, with file names based on self's class name, the target column and the
        target render mode. Return the list of jobs.

        Subclasses may overwrite their update_render_kwargs_one_case method
        to customize the rendering parameters that are passed to the parallel
        rendering function from enb.analysis.draw. These overwriting methods are
        encouraged to call
        `enb.analysis.analyzers.base.Analyzer.update_render_kwargs_one_case` (directly or
        indirectly) so make sure all necessary parameters reach the rendering
        function.
        """
        # pylint: disable=too-many-arguments,too-many-locals
        plot_jobs = []
        for render_mode in selected_render_modes:
            for column_selection in target_columns:
                # The update_render_kwargs_one_case call should set all
                # rendering kwargs of interest. A call to Analyzer's or
                # super()'s update_render_kwargs_one_case is recommended to
                # guarantee consistency and minimize code duplicity. Also
                # note that column_selection may have different types (e.g.,
                # strings for column names, or tuples of column names, etc).
                column_kwargs = self.update_render_kwargs_one_case(
                    column_selection=column_selection, render_mode=render_mode,
                    reference_group=reference_group,
                    summary_df=summary_df,
                    output_plot_dir=output_plot_dir, group_by=group_by,
                    column_to_properties=column_to_properties,
                    show_global=show_global, show_count=show_count,
                    **(dict(render_kwargs or {})))

                if reference_group is not None:
                    self.update_render_kwargs_reference_group(column_kwargs,
                                                              reference_group)

                # All arguments of the rendering function are ready: they become a picklable job
                plot_jobs.append(PlotJob.from_render_kwargs(
                    column_kwargs,
                    label=f"{self.__class__.__name__} {column_selection} {render_mode}"
                          f"{' by ' + get_groupby_str(group_by) if group_by else ''}"))
                plot_jobs[-1].render_mode = render_mode

        # The figures are drawn by render(), all together
        return plot_jobs

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            # Dynamic arguments with every call
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            # Arguments normalized by the
            # @enb.analysis.analyzers.base.Analyzer.normalize_parameters, in turn manageable
            # through .ini configuration files via the
            # @enb.config.aini.managed_attributes decorator.
            show_global: bool | None, show_count: bool | None,
            # Rendering options, directly passed to draw.render_plds_by_group
            **column_kwargs) -> dict[str, Any]:
        """Update column_kwargs with the desired rendering arguments for this
        column and render mode. Return the updated dict.
        """
        # pylint: disable=too-many-arguments,unused-argument,too-many-branches
        if isinstance(column_selection, collections.abc.Iterable):
            all_columns = []
            for column in column_selection:
                if isinstance(column, str):
                    all_columns.append(column)
                elif isinstance(column, collections.abc.Iterable):
                    all_columns.extend(column)

            if not all(isinstance(column, str) for column in all_columns):
                raise ValueError(
                    f"Invalid column_selection={repr(column_selection)}. "
                    f"Computed all_columns={repr(all_columns)}, which is not "
                    f"a list of strings as expected.")

        # Get the output path. Plots are overwritten by default
        column_kwargs["output_plot_path"] = self.get_output_pdf_path(
            column_selection=column_selection,
            group_by=group_by, reference_group=reference_group,
            output_plot_dir=output_plot_dir,
            render_mode=render_mode)

        # Set the list of plottable data instances per group
        column_kwargs["pds_by_group_name"] = {
            group_label: group_plds for group_label, group_plds
            in sorted(summary_df[["group_label",
                                  f"{column_selection}_render-{render_mode}"]].values,
                      key=lambda tup: tup[0])
            if self.show_reference_group or group_label != reference_group}

        # General column properties
        if "column_properties" not in column_kwargs:
            column_kwargs["column_properties"] = _column_properties(column_to_properties, column_selection)

        # Generate some labels
        if "y_labels_by_group_name" not in column_kwargs or column_kwargs[
            "y_labels_by_group_name"] is None:
            column_kwargs["y_labels_by_group_name"] = {
                group: f"{group} ({count})" if show_count else f"{group}"
                for group, count in
                summary_df[["group_label", "group_size"]].values}
        if "plot_title" not in column_kwargs:
            column_kwargs["plot_title"] = self.plot_title
        if "title_y" not in column_kwargs:
            column_kwargs["title_y"] = self.title_y

        # Control group division and labeling
        if "combine_groups" not in column_kwargs:
            column_kwargs["combine_groups"] = self.combine_groups
        if "show_legend" not in column_kwargs:
            column_kwargs["show_legend"] = self.show_legend
        if "legend_position" not in column_kwargs:
            column_kwargs["legend_position"] = self.legend_position
        if self.style_list is not None:
            column_kwargs["style_list"] = self.style_list
        # Old code may still pass or define the removed global_y_label_margin: it is ignored
        if "global_y_label_margin" in column_kwargs:
            enb.analysis.render.ignore_removed_options({"global_y_label_margin": column_kwargs.pop("global_y_label_margin")})
        if "global_y_label_margin" in dir(self):
            enb.analysis.render.ignore_removed_options({"global_y_label_margin": None}, owner=f"{type(self).__name__} class")

        # Reference (baseline) group
        if "show_reference_group" in column_kwargs:
            self.show_reference_group = column_kwargs["show_reference_group"]
            del column_kwargs["show_reference_group"]

        # Grids, subgrids, tick formatting
        for attr in ("show_grid", "show_subgrid", "grid_alpha", "subgrid_alpha", "tick_direction"):
            if attr not in column_kwargs:
                column_kwargs[attr] = getattr(self, attr)

        return column_kwargs

    def update_render_kwargs_reference_group(
            self, column_kwargs: dict[str, Any], reference_group: str | tuple | None) -> None:
        """Update the default render kwargs dir when a reference group
        is selected.
        """
        assert reference_group is not None
        filtered_plds = column_kwargs["pds_by_group_name"]
        if not self.show_reference_group:
            filtered_plds = {k: v
                             for k, v in column_kwargs[
                                 "pds_by_group_name"].items()
                             if k != reference_group}

            if reference_group not in column_kwargs[
                "pds_by_group_name"]:
                enb.logger.debug(f"Requested reference_group "
                                 f"{repr(reference_group)} not found.")
            column_kwargs["pds_by_group_name"] = filtered_plds
            if "group_name_order" in column_kwargs and \
                    column_kwargs["group_name_order"]:
                column_kwargs["group_name_order"] = \
                    [n for n in column_kwargs["group_name_order"]
                     if n != reference_group]
        if "combine_groups" in column_kwargs and column_kwargs[
            "combine_groups"] is True \
                and "reference_group" in column_kwargs and \
                column_kwargs["reference_group"] is not None:
            for i, name in enumerate(filtered_plds.keys()):
                if i > 0:
                    column_kwargs["pds_by_group_name"][name] = [
                        pld for pld in
                        column_kwargs["pds_by_group_name"][name]
                        if not isinstance(pld, draw.VerticalLine)
                           or pld.x_position != 0]
        try:
            column_kwargs["group_name_order"] = [
                n for n in column_kwargs["group_name_order"]
                if n != reference_group]
        except KeyError:
            pass

    def get_output_pdf_path(self, column_selection: str | Sequence, group_by: _GroupBy | None,
                            reference_group: str | tuple | None, output_plot_dir: str | None, render_mode: str) -> str:
        """Get the path of the PDF file to be created for a single
        parameter selection.
        """
        # pylint: disable=too-many-arguments
        if self._group_levels is not None:
            reference_group = self._group_levels.to_raw(reference_group)
        if isinstance(column_selection, str):
            column_selection_str = f"{column_selection}"
        elif isinstance(column_selection, collections.abc.Iterable):
            if all(isinstance(s, str) for s in column_selection):
                column_selection_str = f"columns_{'__'.join(column_selection)}"
                if len(column_selection_str) > 150:
                    # Excessively long. Show an abbreviated form
                    column_selection_str = \
                        f"{len(column_selection)}column" \
                        f"{'s' if len(column_selection) > 1 else ''}"
            else:
                column_selection_str = \
                    "columns_" + \
                    f"{'__'.join('__vs__'.join(cs) for cs in column_selection)}"
                if len(column_selection_str) > 150:
                    # Excessively long. Show an abbreviated form
                    column_selection_str = f"{len(column_selection)}columns"
        else:
            raise ValueError(
                f"Column selection {column_selection} not supported")

        return os.path.join(
            output_plot_dir,
            f"{self.__class__.__name__}-"
            f"{column_selection_str}-{render_mode}" +
            (f"-groupby__{get_groupby_str(group_by=group_by)}" if group_by else "") +
            (f"-referencegroup__{reference_group}" if reference_group else "") +
            ".pdf")

    def save_analysis_tables(self, group_by: _GroupBy | None, reference_group: str | tuple | None,
                             selected_render_modes: str | Collection[str] | None, summary_df: pd.DataFrame,
                             summary_table: AnalyzerSummary, target_columns: _Columns,
                             column_to_properties: _ColumnToProperties | None, **render_kwargs) -> None:
        """Save csv and tex files into enb.config.options.analysis_dir that
        summarize the results of one target_columns element. If
        enb.config.options.analysis_dir is None or empty, no analysis is
        performed.

        By default, the CSV contains the min, max, avg, std, and median of each
        group. Subclasses may overwrite this behavior.
        """
        # pylint: disable=too-many-arguments
        if options.analysis_dir:
            # Generate full csv summary
            analysis_output_path = _analysis_csv_path(
                self, target_columns, group_by, reference_group, _render_mode_str(selected_render_modes))
            enb.logger.debug(
                f"Saving analysis results to {analysis_output_path}")
            os.makedirs(os.path.dirname(analysis_output_path), exist_ok=True)

            column_rename_dict = {"group_label": "Group"}
            for c in summary_df:
                if c.endswith("_avg"):
                    try:
                        column_rename_dict[c] = column_to_properties[c[:-len("_avg")]].label
                    except KeyError:
                        pass

            # Save CSV analysis
            summary_df[list(
                c for c in summary_df.columns
                if c not in summary_table.render_column_names
                and c not in ["row_created", "row_updated",
                              enb.tables.table.ATable.private_index_column])].copy().rename(
                columns=column_rename_dict).to_csv(analysis_output_path, index=False)

            # Generate tex summary
            show_count = "show_count" in render_kwargs and render_kwargs["show_count"] is True
            summary_df[list(
                c for c in summary_df.columns
                if c not in summary_table.render_column_names
                and c not in ["row_created", "row_updated",
                              enb.tables.table.ATable.private_index_column]
                and (c in ("group_label", "group_size" if show_count else "")
                     or c.endswith("_avg")))].copy().rename(
                columns=column_rename_dict).style.format(
                escape="latex",
                precision=self.latex_decimal_count).format_index(
                r"\textbf{{{}}}", escape="latex", axis=1).hide(
                axis="index").to_latex(
                analysis_output_path[:-4] + ".tex")

    @classmethod
    def normalize_parameters(cls, fun: Callable, group_by: _GroupBy | None,
                             column_to_properties: _ColumnToProperties | None, target_columns: _Columns,
                             reference_group: str | tuple | None, output_plot_dir: str | None,
                             selected_render_modes: str | Collection[str] | None) -> Callable:
        """Optional decorator methods compatible with the Analyzer.get_df
        signature, so that managed attributes are used when

        This way, users may overwrite most adjustable arguments
        programmatically, or via .ini configuration files.
        """
        # pylint: disable=too-many-arguments
        column_to_properties = column_to_properties if column_to_properties is not None \
            else collections.OrderedDict()

        @functools.wraps(fun)
        def wrapper(self,
                    # Dynamic arguments with every call (full_df and group_by
                    # are not normalized)
                    full_df, target_columns=target_columns,
                    reference_group=reference_group,
                    output_plot_dir=output_plot_dir,
                    # Arguments normalized by the
                    # @enb.analysis.analyzers.base.Analyzer.normalize_parameters, in turn
                    # manageable through .ini configuration files via the
                    # @enb.config.aini.managed_attributes decorator.
                    selected_render_modes=selected_render_modes,
                    show_global=None, show_count=None, plot_title=None,
                    # Rendering options, directly passed to
                    # render_plds_by_group
                    **render_kwargs):
            # pylint: disable=too-many-arguments
            selected_render_modes = selected_render_modes if selected_render_modes is not None \
                else cls.selected_render_modes

            if target_columns is None:
                target_columns = [c for c in full_df.columns if
                                  isinstance(full_df.iloc[0][c],
                                             numbers.Number)]
                if not target_columns:
                    raise ValueError(
                        f"Cannot find any numeric columns in "
                        f"{repr(full_df.columns)} and no specific "
                        f"column was chosen")
            elif isinstance(target_columns, str):
                target_columns = [target_columns]

            output_plot_dir = output_plot_dir if output_plot_dir is not None \
                else enb.config.options.plot_dir
            show_global = show_global if show_global is not None else self.show_global
            show_count = show_count if show_count is not None else self.show_count
            plot_title = plot_title if plot_title is not None else self.plot_title

            for column in full_df.columns:
                if column not in column_to_properties:
                    column_to_properties[column] = enb.tables.table.ColumnProperties(
                        clean_column_name(column))

            return fun(self=self, full_df=full_df,
                       reference_group=reference_group,
                       selected_render_modes=selected_render_modes,
                       target_columns=target_columns,
                       output_plot_dir=output_plot_dir,
                       show_global=show_global, show_count=show_count,
                       group_by=group_by,
                       column_to_properties=column_to_properties,
                       plot_title=plot_title,
                       **render_kwargs)

        return wrapper

    @classmethod
    def adjust_common_row_axes(cls, column_kwargs: dict[str, Any], column_selection: str | Sequence,
                               render_mode: str, summary_df: pd.DataFrame) -> None:
        """When self.common_group_scale is True, this method is called to
        make all groups (rows) use the same scale.
        """
        global_x_min = float("inf")
        global_x_max = float("-inf")
        global_y_min = float("inf")
        global_y_max = float("-inf")
        for pld_list in summary_df[f"{column_selection}_render-{render_mode}"]:
            for pld in pld_list:
                try:
                    global_x_min = min(global_x_min, min(pld.x_values) if len(
                        pld.x_values) > 0 else global_x_min)
                    global_x_max = max(global_x_max, max(pld.x_values) if len(
                        pld.x_values) > 0 else global_x_max)
                except TypeError:
                    global_x_min = 0
                    global_x_max = max(global_x_max, len(pld.x_values))
                except AttributeError:
                    assert not isinstance(pld, draw.PlottableData2D)
                try:
                    global_y_min = min(global_y_min, min(pld.y_values) if len(
                        pld.y_values) > 0 else global_y_min)
                    global_y_max = max(global_y_max, max(pld.y_values) if len(
                        pld.y_values) > 0 else global_y_max)
                except AttributeError:
                    assert not isinstance(pld, draw.PlottableData2D)
        if "y_min" not in column_kwargs:
            column_kwargs["y_min"] = global_y_min
        if "y_max" not in column_kwargs:
            column_kwargs["y_max"] = global_y_max

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> AnalyzerSummary:
        """Build a :class:`enb.analysis.analyzers.base.AnalyzerSummary` instance with the
        appropriate columns to perform the intended analysis. See
        :class:`enb.analysis.analyzers.base.AnalyzerSummary` for documentation on the
        meaning of each argument.

        :param full_df: dataframe instance being analyzed
        :param target_columns: list of columns specified for analysis
        :param reference_group: if not None, the column or group to be used as
          baseline in the analysis
        :param include_all_group: force inclusion of an "All" group with all
          samples
        :param render_kwargs: additional keyword arguments passed to get_df for adjusting
          the rendering process. They can be used, but are not typically needed,
          for implementing the summary table's methods.
          See :class:`enb.analysis.analyzers.base.get_df` for details.

        :return: the built summary table, without having called its get_df method.
        """
        # pylint: disable=too-many-arguments
        raise SyntaxError(
            f"Subclasses must implement this method. {self.__class__} did not. "
            f"Typically, the associated AnalyzerSummary needs to be "
            f"instantiated and returned. See enb.analysis.analyzers.base.Analyzer's documentation.")

    def get_render_column_name(self, column_selection: str | Sequence, selected_render_mode: str) -> str:
        """Return the canonical name for columns containing plottable data instances.
        """
        # pylint: disable=no-self-use
        return f"{column_selection}_render-{selected_render_mode}"


class AnalyzerSummary(enb.tables.table.SummaryTable):
    """Base class for the surrogate, dynamic summary tables employed by
    :class:`enb.analysis.analyzers.base.Analyzer` subclasses to gather analysis results and
    plottable data (when configured to do so).
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None, include_all_group: bool | None,
                 **render_kwargs) -> None:
        """Dynamically generate the needed analysis columns and any other
        needed attributes for the analysis.

        Columns that generate plottable data are automatically defined defined
        using self.render_target, based on the analyzer's selected render modes.

        Plot rendering columns are added automatically via this call,
        with associated function self.render_target with partialed parameters
        column_selection and render_mode.

        Subclasses are encouraged to call `self.move_render_columns_back()` to
        make sure rendering columns are processed after any other intermediate
        column defined by the subclass.

        :param analyzer: :class:`enb.analysis.analyzers.base.Analyzer` subclass instance
          corresponding to this summary table.
        :param full_df: full dataframe specified for analysis.
        :param target_columns: columns for which an analysis is being requested.
        :param reference_group: if not None, it must be the name of one group,
          which is used as baseline. Different subclasses may implement this in
          different ways.
        :param group_by: grouping configuration for this summary. See the specific
          subclass help for more inforamtion.
        :param include_all_group: if True, an "All" group with all input samples
          is included in the analysis.
        """
        # pylint: disable=too-many-arguments
        # Note that csv_support_path is set to None to force computation of the
        # analysis every call, instead of relying on persistence (it would make no
        # sense to load the summary for a different input dataset).
        super().__init__(full_df=full_df,
                         column_to_properties=analyzer.column_to_properties,
                         copy_df=False,
                         csv_support_path=analyzer.csv_support_path,
                         group_by=group_by,
                         include_all_group=(
                             include_all_group if include_all_group is not None
                             else analyzer.show_global))
        self.analyzer = analyzer
        self.reference_group = reference_group
        self.group_by = group_by
        self.include_all_group = include_all_group
        self.target_columns = target_columns
        self.column_to_properties = dict(self.column_to_properties)
        self.render_column_names = self.add_render_columns()

        self.apply_reference_bias()

    def add_render_columns(self) -> list[str]:
        """Add to column_to_properties the list of columns used to compute
        instances from the plotdata module. :return the list of column names
        added in this call:
        """
        render_column_names = []
        for selected_render_mode in self.analyzer.selected_render_modes:
            for column_selection in self.target_columns:
                render_column_name = self.analyzer.get_render_column_name(
                    column_selection, selected_render_mode)
                self.add_column_function(
                    self,
                    fun=functools.partial(
                        self.compute_plottable_data_one_case,
                        column_selection=column_selection,
                        render_mode=selected_render_mode,
                        reference_group=self.reference_group),
                    column_properties=enb.tables.table.ColumnProperties(
                        name=render_column_name,
                        persistent=False))
                render_column_names.append(render_column_name)
        return render_column_names

    def compute_target_rows(self, loaded_df: pd.DataFrame, target_df: pd.DataFrame, target_indices: list,
                            target_columns: list[str], overwrite: bool | int | None,
                            progress_tracker: TableProgress | Literal[False] | None = None) -> pd.DataFrame:
        """Summary rows are cheap and few (one per group): they are computed here, in order, in the process
        that reduces the request, instead of in the pool (where each row would get a serialized copy of the
        table, including the dataframe being analyzed, and workers cannot start their own pool anyway)."""
        # pylint: disable=too-many-arguments
        column_fun_tuples = [(c, self.column_to_properties[c].fun) for c in target_columns
                             if self.column_to_properties[c].fun is not None]
        computed_series = [
            self.compute_one_row(
                filtered_df=target_df, index=index,
                loc=self._loc_of(index),
                column_fun_tuples=column_fun_tuples, overwrite=overwrite)
            for index in target_indices]
        found_exceptions = [e for e in computed_series if isinstance(e, Exception)]
        if found_exceptions:
            raise enb.tables.table.ColumnFailedError(
                atable=self,
                msg=f"Error setting {len(found_exceptions)}/{len(target_indices)} indices"
                    f" with {self.__class__.__name__}",
                exception_list=found_exceptions)
        if progress_tracker:
            progress_tracker.update_chunk_completed_rows(len(computed_series))
        result_df = pd.DataFrame(
            computed_series, columns=[self.private_index_column] + list(loaded_df.columns))
        result_df.set_index(self.private_index_column, inplace=True)
        return result_df

    def split_groups(self, reference_df: pd.DataFrame | None = None,
                     include_all_group: bool | None = None) -> Iterable[tuple[Any, pd.DataFrame]]:
        try:
            original_group_by = self.group_by
            self.group_by = self.group_by if not is_family_grouping(
                self.group_by) else "family_label"
            return super().split_groups(reference_df=reference_df,
                                        include_all_group=include_all_group)
        finally:
            self.group_by = original_group_by

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Column-setting function (after "partialing"-out "column_selection"
        and "render_mode"), that computes the list of
        draw.PlottableData instances that represent one group,
        one target column and one render mode.

        Subclasses must implement this method.

        :param args: render configuration arguments is expected to contain
          values for the signature (self, group_label, row)
        :param kwargs: dict with at least the "column_selection" and
          "render_mode" parameters.
        """
        # The following snippet can be used in overwriting implementations of
        # render_target.
        _self, group_label, row = args  # pylint: disable=unused-variable
        column_selection = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        _check_render_mode(self.analyzer, render_mode)

        raise SyntaxError(
            f"Subclasses must implement this method, "
            f"which should set row[_column_name] "
            f"to a list of enb.analysis.draw.PlottableData instances. "
            f"{self.__class__.__name__} did not "
            f"(group_label={group_label}, "
            f"column_selection={repr(column_selection)}, "
            f"render_mode={repr(render_mode)}).")

    def move_render_columns_back(self) -> None:
        """Reorder the column definitions so that rendering columns are
        attempted after any column the subclass may have defined.
        """
        column_to_properties = collections.OrderedDict()
        for k, v in ((k, v) for k, v in self.column_to_properties.items() if
                     k not in self.render_column_names):
            column_to_properties[k] = v
        for k in self.render_column_names:
            column_to_properties[k] = self.column_to_properties[k]
        self.column_to_properties = column_to_properties

    def cached_statistics(self, kind: str, group_label: object, columns: object, compute: Callable[[], _T]) -> _T:
        """Return `compute()`, reusing the value computed earlier in the same `Analyzer.render` call by another
        request on the same dataframe object, with the same grouping, reference group and render modes (which
        determine the data that is analyzed). `kind` and `columns` identify the statistic. Without a shared
        scope (e.g., in a worker process) `compute()` is simply called."""
        cache = self.analyzer._stats_cache
        token = self.analyzer._stats_scope_token
        if cache is None or token is None:
            return compute()
        group_by = self.group_by
        if is_family_grouping(group_by):
            group_key = tuple((f.label, tuple(f.task_names)) for f in group_by)
        else:
            group_key = repr(group_by)
        key = (token, group_key, bool(self.include_all_group), self.reference_group,
               tuple(sorted(self.analyzer.selected_render_modes)), kind, group_label, tuple(columns))
        try:
            value = cache[key]
            self.analyzer._stats_cache_hits += 1
        except KeyError:
            value = cache[key] = compute()
        return value

    def apply_reference_bias(self) -> None:
        """By default, no action is performed relative to the presence of a
        reference group, and not bias is introduced in the dataframe.
        Subclasses may overwrite this.
        """
        if self.reference_group:
            enb.logger.warn(
                f"A reference group {repr(self.reference_group)} is selected "
                f"but {self.__class__} does not implement "
                f"its apply_reference_bias method.")

    def remove_nans(self, column_series: pd.Series) -> pd.Series:
        """Remove the infinite and NaN values from a pd.Series instance.
        """
        # pylint: disable=no-self-use
        return column_series.replace([np.inf, -np.inf], np.nan, inplace=False).infer_objects(copy=False).dropna()

    def remove_nans_and_report(self, column_series: pd.Series, column_name: str,
                               group_label: object = None) -> pd.Series:
        """Same as remove_nans, but warns (once for each column and group) with the number and the percentage
        of NaN and infinite samples that are discarded. The analysis then continues with the remaining samples.
        """
        finite_only_series = self.remove_nans(column_series)
        discarded = len(column_series) - len(finite_only_series)
        reported = self.__dict__.setdefault("_reported_discarded_samples", set())
        if discarded > 0 and (column_name, group_label) not in reported:
            reported.add((column_name, group_label))
            enb.logger.warn(
                f"{self.__class__.__name__}: {discarded} of the {len(column_series)} samples "
                f"({100 * discarded / len(column_series):.2f}%) of column {repr(column_name)}"
                f"{' for ' + repr(group_label) if group_label else ''} are NaN or infinite and are discarded. "
                f"The analysis uses the remaining {len(finite_only_series)} samples.")
        return finite_only_series


def is_family_grouping(group_by: object) -> bool:
    """Return True if and only if group_by is an iterable of one or more
    enb.experiments.TaskFamily instances.
    """
    try:
        return all(isinstance(e, TaskFamily) for e in group_by)
    except TypeError:
        return False


class _GroupLevels:
    """The groups of a `group_by` with several columns: the name of each group (the text of the tuple of its values,
    which is what the summary tables use) and its readable label ("BZIP2 level 5, u16le"), with the value of each
    level."""

    def __init__(self, full_df: pd.DataFrame, columns: Iterable[str], separator: str) -> None:
        self.columns = list(columns)
        self.separator = separator
        self.levels, self.keys = {}, {}
        for key in full_df.groupby(self.columns, sort=False).size().index:
            key = tuple(key)
            self.keys[str(key)] = key
            self.levels[str(key)] = tuple(str(value) for value in key)
        self.display = {raw: separator.join(levels) for raw, levels in self.levels.items()}
        self.key_of_label = {label: self.keys[raw] for raw, label in self.display.items()}

    @classmethod
    def of(cls, full_df: pd.DataFrame, group_by: _GroupBy | None, separator: str) -> _GroupLevels | None:
        """The levels of group_by, or None if it is not a list of two or more column names."""
        if isinstance(group_by, (list, tuple)) and len(group_by) >= 2 and all(isinstance(g, str) for g in group_by) \
                and all(g in full_df.columns for g in group_by):
            return cls(full_df, group_by, separator)
        return None

    def to_raw(self, name):
        """The group as the analysis names it (the tuple of its values), for a group given in any of these forms: that
        tuple (or a list), its text, or its readable label. Unknown names are returned as they are."""
        if name is None:
            return None
        if isinstance(name, (tuple, list)):
            return tuple(name)
        if name in self.key_of_label:
            return self.key_of_label[name]
        return self.keys.get(name, name)

    def to_display(self, name):
        """The readable label of the group (see :meth:`to_raw` for the accepted forms)."""
        if name is None:
            return None
        key = self.to_raw(name)
        if isinstance(key, tuple):
            return self.display.get(str(key), self.separator.join(str(value) for value in key))
        return key

    def render_summary(self, summary_df: pd.DataFrame) -> pd.DataFrame:
        """A copy of the summary dataframe whose groups are named with their readable labels."""
        labels = [self.display.get(label, label) for label in summary_df["group_label"]]
        summary_df = summary_df.copy()
        summary_df["group_label"] = labels
        summary_df.index = labels
        return summary_df

    def levels_of(self, label: str) -> tuple[str, str]:
        """(first level, the other levels joined by the separator) of a group by its readable label."""
        values = next((v for raw, v in self.levels.items() if self.display[raw] == label), None)
        if values is None:
            return label, ""
        return values[0], self.separator.join(values[1:])


#: Distance, in rows, between the clusters of rows of the plots of groups with several columns
CLUSTER_GAP = 0.6


def _is_finite_number(value) -> bool:
    """True if value is a real number that is not NaN or infinite."""
    try:
        return math.isfinite(value)
    except TypeError:
        return False


def _file_safe(value: object) -> str:
    """A short version of str(value) that is safe to use in a file name."""
    return re.sub(r"[^\w.=+-]+", "_", str(value))[:60]


def _facet_values(series: pd.Series, facet_order: Iterable | None = None) -> list:
    """The values of the facet column, one per panel, in panel order: `facet_order` first (the values that it names
    and the column does not have are ignored with a warning), then the other values in their natural order."""
    present = list(pd.unique(series.dropna()))
    try:
        natural = sorted(present)
    except TypeError:
        natural = natsort.natsorted(present, key=str, alg=natsort.IGNORECASE)
    if not all(isinstance(v, numbers.Number) for v in natural):
        natural = natsort.natsorted(present, key=str, alg=natsort.IGNORECASE)
    if facet_order is None:
        return natural
    ordered = []
    for value in facet_order:
        if value in present:
            if value not in ordered:
                ordered.append(value)
        else:
            enb.logger.warn(f"facet_order has {value!r}, which is not a value of the facet column ({natural}). "
                            "Ignoring it.")
    return ordered + [v for v in natural if v not in ordered]


def get_groupby_str(group_by: _GroupBy | None) -> str:
    """Return a string identifying the group_by method.
    If None, 'None' is returned.
    If a string is passed, it is returned.
    If a list of strings is passed, it is formatted adding two underscores as
    separation.
    If grouping by family was requested, 'family_label' is returned.
    """
    if not group_by:
        return "None"
    if is_family_grouping(group_by=group_by):
        return "family_label"
    if isinstance(group_by, str):
        return group_by
    if isinstance(group_by, collections.abc.Iterable) \
            and all(isinstance(s, str) for s in group_by):
        return "__".join(group_by)

    raise ValueError(group_by)


def _column_properties(column_to_properties: Mapping[str, enb.tables.table.ColumnProperties] | None,
                       column_name: str) -> enb.tables.table.ColumnProperties:
    """The ColumnProperties of column_name in column_to_properties, or default ones if there are none."""
    try:
        return column_to_properties[column_name]
    except (KeyError, TypeError):
        return enb.tables.table.ColumnProperties(name=column_name)


def _column_label(column_to_properties: Mapping[str, enb.tables.table.ColumnProperties] | None, column_name: str,
                  fallback: Callable[[str], str] = clean_column_name,
                  errors: type[BaseException] | tuple[type[BaseException], ...] = (TypeError, KeyError)) -> str | None:
    """The label of column_name in column_to_properties, or fallback(column_name) if looking it up raises one of
    `errors`. By default, the missing label is the cleaned column name."""
    try:
        return column_to_properties[column_name].label
    except errors:
        return fallback(column_name)


def _set_default_bar_labels(column_kwargs: dict[str, Any], column_to_properties: _ColumnToProperties | None,
                            column_selection: str | Sequence, reference_group: str | tuple | None) -> None:
    """Unless already in column_kwargs, set the global x label (that of the column, plus the reference group if any)
    and the empty global y label used by the hbar and boxplot modes."""
    if "global_x_label" not in column_kwargs:
        column_kwargs["global_x_label"] = column_to_properties[column_selection].label
        if reference_group is not None:
            column_kwargs["global_x_label"] += f" difference vs. {reference_group}"

    if "global_y_label" not in column_kwargs:
        column_kwargs["global_y_label"] = ""


def _new_summary(summary_class: type[_S], analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None, include_all_group: bool | None) -> _S:
    """Instantiate the summary table of an analyzer, as done by the build_summary_atable of most analyzers."""
    return summary_class(analyzer=analyzer, full_df=full_df, target_columns=target_columns,
                         reference_group=reference_group, group_by=group_by, include_all_group=include_all_group)


def _check_target_column(column_name: str, full_df: pd.DataFrame, target_columns: _Columns) -> None:
    """Raise a ValueError if column_name, one of target_columns, is not a column of full_df."""
    if column_name not in full_df.columns:
        raise ValueError(
            f"Invalid column name selection {repr(column_name)}. "
            f"Full selection: {repr(target_columns)}")


def _check_render_mode(analyzer: Analyzer, render_mode: str) -> None:
    """Raise a ValueError if render_mode is not one of the valid render modes of the analyzer."""
    if render_mode not in analyzer.valid_render_modes:
        raise ValueError(f"Invalid requested render mode {repr(render_mode)}")


def _group_avg_tuples(plds_by_group: Mapping[str, list],
                      first_value: Callable[[list], float]) -> list[tuple[str, float]]:
    """List of (group, first_value(plottable data of the group)), with 0 for the empty groups, where first_value
    raises an IndexError."""
    group_avg_tuples = []
    for group, plds in plds_by_group.items():
        try:
            group_avg_tuples.append((group, first_value(plds)))
        except IndexError:
            # Empty group
            group_avg_tuples.append((group, 0))
    return group_avg_tuples


def _render_mode_str(selected_render_modes: str | Collection[str] | None) -> str:
    """Name of a set of render modes, as used in the analysis table file names."""
    try:
        render_mode_str = "__".join(sorted(selected_render_modes))
    except TypeError:
        render_mode_str = str(render_mode_str).replace(os.sep, "__")
    return render_mode_str


def _analysis_csv_path(analyzer: Analyzer, column_selection: str | Sequence, group_by: _GroupBy | None,
                       reference_group: str | tuple | None, render_mode: str) -> str:
    """Path of the csv file with the analysis table of a column selection and render mode (the tex file of the
    same table only differs in the extension), in options.analysis_dir."""
    return analyzer.get_output_pdf_path(
        column_selection=column_selection, group_by=group_by, reference_group=reference_group,
        output_plot_dir=options.analysis_dir, render_mode=render_mode)[:-4] + ".csv"


def _set_group_row_axis(column_kwargs: dict[str, Any]) -> None:
    """Set the ticks, labels and limits of the y axis of the hbar and boxplot modes, which show one row per group."""
    column_kwargs["y_tick_list"] = list(
        range(len(column_kwargs["pds_by_group_name"])))
    column_kwargs["y_tick_label_list"] = list(
        column_kwargs["y_labels_by_group_name"][name]
        if "y_labels_by_group_name" in column_kwargs and name in
           column_kwargs["y_labels_by_group_name"]
        else name for name in column_kwargs["pds_by_group_name"].keys())

    column_kwargs["y_min"] = -0.5
    column_kwargs["y_max"] = len(
        column_kwargs["pds_by_group_name"]) - 1 + 0.5
    column_kwargs["show_legend"] = False


def _set_default_axis_limits(column_kwargs: dict[str, Any], summary_df: pd.DataFrame,
                             column_to_properties: _ColumnToProperties | None, column_name: str, axis: str,
                             is_difference: bool = False) -> None:
    """Unless they are already in column_kwargs, set its `<axis>_min` and `<axis>_max` entries to the plot_min and
    plot_max of the column in column_to_properties, or else to the minimum and maximum found in summary_df.
    With `is_difference` (the axis shows differences to a baseline) the limits of the column do not apply."""
    if f"{axis}_min" not in column_kwargs:
        plot_min = None if is_difference else column_to_properties[column_name].plot_min
        column_kwargs[f"{axis}_min"] = float(summary_df[f"{column_name}_min"].min()) if plot_min is None else plot_min
    if f"{axis}_max" not in column_kwargs:
        plot_max = None if is_difference else column_to_properties[column_name].plot_max
        column_kwargs[f"{axis}_max"] = float(summary_df[f"{column_name}_max"].max()) if plot_max is None else plot_max


@enb.config.aini.managed_attributes
class ScalarNumericAnalyzer(Analyzer):
    """Analyzer subclass for scalar columns with numeric values.
    """
    _ini_section = "enb.analysis.ScalarNumericAnalyzer"
    # The following attributes are directly used for analysis/plotting,
    # and can be modified before any call to get_df. These values may be
    # updated based on .ini files, see the documentation of the
    # enb.config.aini.managed_attributes decorator for more information.
    # Common analyzer attributes:
    # "cdf" (empirical cumulative distribution, one curve per group) is only drawn when selected explicitly
    valid_render_modes = {"histogram", "hbar", "boxplot", "cdf"}
    selected_render_modes = {"histogram", "hbar", "boxplot"}
    plot_title = None
    title_y = None
    show_count = True
    show_global = True
    show_x_std = True
    show_y_std = False
    main_marker_size = None
    secondary_marker_size = None
    main_alpha = 0.5
    secondary_alpha = 0.5
    semilog_y_min_bound = 1e-5
    main_line_width = 2
    secondary_line_width = 2
    common_group_scale = True
    combine_groups = False
    show_legend = False

    # Specific analyzer attributes:
    # Number of vertical bars in the displayed histograms.
    histogram_bin_count = 50
    # Fraction between 0 and 1 of the bar width for histogram.
    # Adjust for thinner or thicker vertical bars. Set to 0 to disable.
    bar_width_fraction = 1
    # If True, groups are sorted based on the average value of the column of interest.
    sort_by_average = False
    # If True, modes that allow it show the individual samples
    show_individual_samples = False

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        """Update column_kwargs with the desired rendering arguments for this column
        and render mode. Return the updated dict.
        """
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        # A legend shown or hidden on purpose (as an option of the call or of the analyzer) is kept
        legend_given = "show_legend" in column_kwargs or "show_legend" in self.__dict__
        # Update common rendering kwargs
        column_kwargs = super().update_render_kwargs_one_case(
            column_selection=column_selection, reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df, output_plot_dir=output_plot_dir,
            group_by=group_by, column_to_properties=column_to_properties,
            show_global=show_global, show_count=show_count,
            **column_kwargs)

        # Obtain the group averages for sorting and displaying purposes
        plds_by_group = summary_df[
            self.get_render_column_name(column_selection=column_selection,
                                        selected_render_mode=render_mode)]

        # The average of each group is found differently in each mode, and each mode has its own method
        if render_mode == "histogram":
            group_avg_tuples = _group_avg_tuples(
                plds_by_group,
                lambda plds: [p.x_values[0] for p in plds if isinstance(p, draw.ScatterData)][0])
            fun = self.update_render_kwargs_one_case_histogram
        elif render_mode == "hbar":
            group_avg_tuples = _group_avg_tuples(plds_by_group, lambda plds: plds[0].y_values[0])
            fun = self.update_render_kwargs_one_case_hbar
        elif render_mode == "boxplot":
            group_avg_tuples = _group_avg_tuples(
                plds_by_group,
                lambda plds: [p.x_values[0] for p in plds if isinstance(p, draw.ErrorLines)][0])
            fun = self.update_render_kwargs_one_case_boxplot
        elif render_mode == "cdf":
            group_avg_tuples = _group_avg_tuples(
                plds_by_group, lambda plds: float(np.mean(plds[0].x_values[1:])) if plds else 0)
            fun = self.update_render_kwargs_one_case_cdf
            if not legend_given:
                column_kwargs["show_legend"] = True
        else:
            raise ValueError(f"Unsupported render mode {render_mode}")

        if self.sort_by_average:
            column_kwargs["group_name_order"] = []
            for tup in sorted(group_avg_tuples, key=lambda tup: tup[1]):
                group_name = tup[0]
                try:
                    group_name = ast.literal_eval(group_name)
                except (ValueError, SyntaxError):
                    pass
                try:
                    if not isinstance(group_name, str) and len(group_name) == 1:
                        group_name = group_name[0]
                except TypeError:
                    pass
                column_kwargs["group_name_order"].append(group_name)

        return fun(
            column_selection=column_selection,
            reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df,
            output_plot_dir=output_plot_dir,
            group_by=group_by, column_to_properties=column_to_properties,
            show_global=show_global, show_count=show_count, **column_kwargs)

    def update_render_kwargs_one_case_histogram(
            self, column_selection: str | Sequence,
            reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        """Update rendering kwargs (e.g., labels) specifically for the
        histogram mode.
        """
        # pylint: disable=unused-argument
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        # Update specific rendering kwargs for this analyzer:
        if "global_x_label" not in column_kwargs:
            if self.main_alpha <= 0 or self.bar_width_fraction <= 0:
                column_kwargs[
                    "global_x_label"] = \
                    f"Average {column_to_properties[column_selection].label}"
            else:
                column_kwargs["global_x_label"] = column_to_properties[
                    column_selection].label

            if reference_group is not None:
                column_kwargs["global_x_label"] += f" difference vs. {reference_group}"

        if "global_y_label" not in column_kwargs:
            if self.main_alpha > 0 and self.bar_width_fraction > 0:
                column_kwargs["global_y_label"] = "Histogram"
                if self.secondary_alpha != 0:
                    column_kwargs["global_y_label"] += ", average" \
                        if self.show_x_std else " and average"
            elif self.secondary_alpha != 0:
                column_kwargs["global_y_label"] = "Average"
            else:
                enb.logger.warn(f"Plotting with {self.__class__.__name__} "
                                "and both bar_alpha and secondary_alpha "
                                "set to zero. Expect an empty-looking plot.")
            if self.show_x_std:
                column_kwargs["global_y_label"] += r" and $\pm 1\sigma$"

            if self.main_alpha <= 0 or self.bar_width_fraction <= 0:
                column_kwargs["global_y_label"] = ""

        if self.main_alpha <= 0 or self.bar_width_fraction <= 0:
            column_kwargs["y_tick_list"] = []
            column_kwargs["y_tick_label_list"] = []

        # Calculate axis limits
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, column_selection, "x")

        # Adjust a common scale for all subplots
        if self.common_group_scale and (
                "y_min" not in column_kwargs or "y_max" not in column_kwargs):
            with enb.logger.debug_context(
                    f"Adjusting common group scale for {repr(column_selection)}"):
                self.adjust_common_row_axes(column_kwargs=column_kwargs,
                                            column_selection=column_selection,
                                            render_mode=render_mode,
                                            summary_df=summary_df)

        # Fix the patterns used in the bars in the combined case
        if ("combine_groups" in column_kwargs and column_kwargs["combine_groups"]) \
                or ("combine_groups" not in column_kwargs and self.combine_groups):

            # Combined histograms do not allow showing means.
            column_kwargs["pds_by_group_name"] = {
                k: [pld for pld in v
                    if not isinstance(pld, draw.ScatterData)
                    and not isinstance(pld, draw.ErrorLines)]
                for k, v in column_kwargs["pds_by_group_name"].items()
            }

            # Fix pattern
            # pylint: disable=unused-variable
            for (group_name, group_pds), pattern in zip(
                    sorted(column_kwargs["pds_by_group_name"].items()),
                    enb.analysis.render.pattern_cycle):
                for pld in group_pds:
                    if isinstance(pld, draw.BarData):
                        pld.pattern = pattern

            column_kwargs["global_y_label"] = "Relative frequency"

        # Add the reference vertical line at x=0 if needed
        if reference_group:
            for name, pds in column_kwargs["pds_by_group_name"].items():
                if self.show_reference_group or name != reference_group:
                    pds.append(draw.VerticalLine(x_position=0, alpha=0.3,
                                                     color="black"))

        return column_kwargs

    def update_render_kwargs_one_case_hbar(
            self, column_selection: str | Sequence,
            reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        """Update rendering kwargs (e.g., labels) specifically for the hbarmode.
        """
        # pylint: disable=too-many-arguments,unused-argument,too-many-locals
        _set_default_bar_labels(column_kwargs, column_to_properties, column_selection, reference_group)

        # Calculate axis limits
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, column_selection, "x")

        column_kwargs["combine_groups"] = True

        group_names = sorted(column_kwargs["pds_by_group_name"].keys())
        try:
            if column_kwargs["group_name_order"]:
                group_names = column_kwargs["group_name_order"]
        except KeyError:
            pass
        group_names = [n for n in reversed(group_names)
                       if not reference_group or n != reference_group]

        pds_by_group_name = column_kwargs["pds_by_group_name"]
        column_kwargs["pds_by_group_name"] = {}
        for i, name in enumerate(group_names):
            column_kwargs["pds_by_group_name"][name] = pds_by_group_name[name]
            for pld in pds_by_group_name[name]:
                pld.x_values = (i,)
            if reference_group and \
                    (self.show_reference_group or name != reference_group):
                column_kwargs["pds_by_group_name"][name].append(
                    draw.VerticalLine(x_position=0, alpha=0.3,
                                          color="black"))

        _set_group_row_axis(column_kwargs)

        # The height that fits the bars, unless the plot gives its own
        if column_kwargs.get("fig_height") is None:
            column_kwargs["fig_height"] = 0.5 + 0.5 * len(
                column_kwargs["pds_by_group_name"])

        return column_kwargs

    def update_render_kwargs_one_case_boxplot(
            self, column_selection: str | Sequence,
            reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        """Update rendering kwargs (e.g., labels) specifically for the
        boxplot mode.
        """
        # pylint: disable=unused-argument
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        _set_default_bar_labels(column_kwargs, column_to_properties, column_selection, reference_group)

        # Calculate axis limits
        forced_xmin = "x_min" in column_kwargs \
                      and column_kwargs["x_min"] is not None
        forced_xmax = "x_max" in column_kwargs \
                      and column_kwargs["x_max"] is not None
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, column_selection, "x")

        margin = 0.05 * (column_kwargs["x_max"] - column_kwargs["x_min"])
        if not forced_xmin:
            column_kwargs["x_min"] -= margin
        if not forced_xmax:
            column_kwargs["x_max"] += margin

        column_kwargs["combine_groups"] = True
        try:
            group_names = column_kwargs["group_name_order"]
        except KeyError:
            group_names = sorted(column_kwargs["pds_by_group_name"].keys())
        group_names = [n for n in reversed(group_names)
                       if self.show_reference_group or n != reference_group]

        pds_by_group_name = column_kwargs["pds_by_group_name"]
        column_kwargs["pds_by_group_name"] = {}
        for i, name in enumerate(group_names):
            column_kwargs["pds_by_group_name"][name] = pds_by_group_name[name]
            for pld in column_kwargs["pds_by_group_name"][name]:
                # All elements of a group are aligned along the same
                # horizontal position
                pld.y_values = [i] * len(pld.y_values)
            if reference_group and \
                    (self.show_reference_group or name != reference_group):
                column_kwargs["pds_by_group_name"][name].append(
                    draw.VerticalLine(
                        x_position=0, alpha=0.3, color="black"))

        _set_group_row_axis(column_kwargs)

        return column_kwargs

    def _facet_column_ranges(self, request: PlotRequest, full_df: pd.DataFrame, share_x: bool) -> dict:
        """With shared x axes, the histograms of all the panels use the same bins: those of the range of the whole
        column."""
        modes = request.selected_render_modes
        modes = {modes} if isinstance(modes, str) else set(self.selected_render_modes if modes is None else modes)
        ranges = {}
        if share_x and "histogram" in modes:
            for column in request.target_columns:
                finite = full_df[column].replace([np.inf, -np.inf], np.nan).dropna() \
                    if isinstance(column, str) else []
                if len(finite) > 0:
                    ranges[column] = (finite.min(), finite.max())
        return ranges

    def _finish_merged_facet_job(self, job: PlotJob) -> PlotJob:
        """Boxplots and horizontal bars show one row per group: the position of each group is the same in all the
        panels, and their axis shows all the groups."""
        if job.render_mode not in ("boxplot", "hbar"):
            return job
        names = list(job.group_name_order)
        position = {name: len(names) - 1 - rank for rank, name in enumerate(names)}
        for panel in job.pds_by_panel.values():
            for name, plds in panel.items():
                for pld in plds:
                    if isinstance(pld, draw.VerticalLine):
                        continue
                    if job.render_mode == "boxplot":
                        pld.y_values = [position[name]] * len(pld.y_values)
                    else:
                        pld.x_values = (position[name],)
        job.y_tick_list = list(range(len(names)))
        job.y_tick_label_list = [(job.y_labels_by_group_name or {}).get(name, name) for name in reversed(names)]
        for limits in job.panel_limits.values():
            limits.update(y_min=-0.5, y_max=len(names) - 0.5)
        return job

    def update_render_kwargs_one_case_cdf(
            self, column_selection: str | Sequence,
            reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        """Update rendering kwargs specifically for the cdf mode: all groups in one subplot, one empirical
        cumulative distribution curve (fraction of samples <= x) per group, y between 0 and 1.
        """
        # pylint: disable=unused-argument,too-many-arguments
        _set_default_bar_labels(column_kwargs, column_to_properties, column_selection, reference_group)
        if not column_kwargs["global_y_label"]:
            column_kwargs["global_y_label"] = "Fraction of samples"
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, column_selection, "x")
        # A small margin so that the curves are not hidden by the axes at 0 and 1
        column_kwargs.setdefault("y_min", -0.02)
        column_kwargs.setdefault("y_max", 1.02)
        column_kwargs.setdefault("y_tick_list", [0, 0.25, 0.5, 0.75, 1])
        column_kwargs["combine_groups"] = True
        if reference_group:
            for name, pds in column_kwargs["pds_by_group_name"].items():
                if self.show_reference_group or name != reference_group:
                    pds.append(draw.VerticalLine(x_position=0, alpha=0.3, color="black"))
        return column_kwargs

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> ScalarNumericSummary:
        """Dynamically build a SummaryTable instance for scalar value analysis.
        """
        # pylint: disable=too-many-arguments
        return _new_summary(ScalarNumericSummary, self, full_df, target_columns, reference_group, group_by,
                            include_all_group)


class ScalarNumericSummary(AnalyzerSummary):
    """Summary table used in ScalarValueAnalyzer, defined dynamically with
    each call to maintain independent column definitions.

    Note that dynamically in this context implies that modifying the returned
    instance's class columns does not affect the definition of other
    instances of this class.

    Note that in most cases, the columns returned by default should suffice.

    If a reference_group is provided, its average is computed and subtracted
    from all values when generating the plot.
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None,
                 include_all_group: bool | None) -> None:
        # pylint: disable=too-many-arguments
        AnalyzerSummary.__init__(
            self=self,
            analyzer=analyzer, full_df=full_df, target_columns=target_columns,
            reference_group=reference_group, group_by=group_by,
            include_all_group=include_all_group)
        self.column_to_xmin_xmax = {}

        for column_name in target_columns:
            _check_target_column(column_name, full_df, target_columns)

            # Get the finite-only data from each column
            finite_series = full_df[column_name].replace([np.inf, -np.inf],
                                                         np.nan,
                                                         inplace=False).dropna()

            if len(finite_series.values) == 0:
                enb.logger.warn(
                    f"Column {column_name} did not contain any finite value. "
                    f"Analysis tables and plots will be meaningless.")

            # Compute the global dynamic range of all input samples (before
            # grouping)
            self.column_to_xmin_xmax[column_name] = (
                min(finite_series.values), max(finite_series.values)) \
                if len(finite_series.values) > 0 else (0, 0)
            # Add columns that compute the summary information
            self.add_scalar_description_columns(column_name=column_name)

        self.move_render_columns_back()

    def apply_reference_bias(self) -> None:
        """Compute the average value of the reference group for each target
        column and subtract it from the dataframe being analyzed. If not
        reference group is present, no action is performed.
        """
        if self.reference_group is not None:
            if self.group_by is None:
                raise ValueError(
                    f"Cannot use a not-None reference_group if group_by is None "
                    f"(here is {repr(self.reference_group)})")

            for group_label, group_df in self.split_groups():
                if group_label == self.reference_group:
                    self.reference_avg_by_column = {
                        c: self.remove_nans_and_report(group_df[c], c, group_label).mean()
                        for c in self.target_columns
                    }

                    self.reference_df = self.reference_df.copy()
                    for column, avg in self.reference_avg_by_column.items():
                        self.reference_df[column] -= avg
                    break
            else:
                found_groups_str = ','.join(
                    repr(label) for label, _ in self.split_groups(
                        reference_df=self.reference_df,
                        include_all_group=self.include_all_group))
                raise ValueError(f"Cannot find {self.reference_group} "
                                 f"among defined groups ({found_groups_str})")
        else:
            self.reference_avg_by_column = None

    def add_scalar_description_columns(self, column_name: str) -> None:
        """Add the scalar description columns for a given column_name in the
        |DataFrame| instance being analyzed.
        """
        for descriptor in ["min", "max", "avg", "std", "median", "count"]:
            self.add_column_function(
                self,
                fun=functools.partial(self.set_scalar_description,
                                      column_selection=column_name),
                column_properties=enb.tables.table.ColumnProperties(
                    name=f"{column_name}_{descriptor}",
                    label=f"{column_name}: {descriptor}"))

    def set_scalar_description(self, *args, **kwargs):
        """Set basic descriptive statistics for the target column
        """
        _self, group_label, row = args
        column_name = kwargs["column_selection"]
        full_series = _self.label_to_df[group_label][column_name]
        stat_dict = _self.cached_statistics(
            "scalar", group_label, [column_name],
            lambda: _self.numeric_series_to_stat_dict(full_series, group_label=group_label))
        for stat, value in stat_dict.items():
            row[f"{column_name}_{stat}"] = value

    def numeric_series_to_stat_dict(self, series: pd.Series, group_label: str | None = None) -> dict[str, Any]:
        """Convert a series of numeric data into a dictionary of
        stats ('avg', 'min', 'max', 'std', 'count').

        :param series: series of numeric scalar data to be analyzed.
          Infinite and nan values are removed before processing.
        :return: a dictionary of stats for `series`.
        """
        finite_series = self.remove_nans(series)

        if len(series) != len(finite_series):
            if len(finite_series) > 0:
                enb.logger.warn(
                    f"{self.__class__.__name__}: "
                    f"set_scalar_description is ignoring infinite or NaN values "
                    f"({100 * (1 - len(finite_series) / len(series)):.2f}%"
                    f" of the total)"
                    f"{' for ' + repr(group_label) if group_label else ''}.")
            else:
                enb.logger.warn(
                    f"{self.__class__.__name__}: "
                    f"set_scalar_description found only infinite or NaN values"
                    f"{' for ' + repr(group_label) if group_label else ''}. "
                    f"Several statistics will be 0 for this case.")

        stat_dict = dict()

        stat_dict["count"] = len(finite_series)

        if len(np.unique(finite_series.values)) > 2:
            description_df = finite_series.describe()
            stat_dict["min"] = description_df["min"]
            stat_dict["max"] = description_df["max"]
            stat_dict["avg"] = description_df["mean"]
            stat_dict["std"] = description_df["std"]
            stat_dict["median"] = description_df["50%"]
        elif len(finite_series.values) > 0:
            stat_dict["min"] = finite_series.values[0]
            stat_dict["max"] = finite_series.values[0]
            stat_dict["avg"] = finite_series.values[0]
            stat_dict["std"] = 0
            stat_dict["median"] = finite_series.values[0]
        else:
            stat_dict["min"] = 0
            stat_dict["max"] = 0
            stat_dict["avg"] = 0
            stat_dict["std"] = 0
            stat_dict["median"] = 0

        return stat_dict

    def _warn_no_finite_data(self, render_mode: str, column_name: str, group_label: object) -> None:
        """Warn that a group has no finite data in a column: no plottable data is produced for it."""
        enb.logger.warn(
            f"{self.__class__.__name__}, {render_mode}: "
            f"No finite data found for column {repr(column_name)}"
            f"{' for ' + repr(group_label) if group_label else ''}. "
            f"No plottable data is produced for this case.")

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Column-setting function that computes a list of
        `enb.analysis.draw.PlottableData elements` for this case
        (group, column, render_mode).

        See `enb.analysis.analyzers.base.AnalyzerSummary.compute_plottable_data_one_case`
        for additional information.
        """
        if kwargs["render_mode"] == "histogram":
            return self.compute_histogram_plottable_one_case(*args, **kwargs)
        if kwargs["render_mode"] == "hbar":
            return self.compute_hbar_plottable_one_case(*args, **kwargs)
        if kwargs["render_mode"] == "boxplot":
            return self.compute_boxplot_plottable_one_case(*args, **kwargs)
        if kwargs["render_mode"] == "cdf":
            return self.compute_cdf_plottable_one_case(*args, **kwargs)

        raise ValueError(f"Invalid render mode {kwargs['render_mode']}")

    def compute_histogram_plottable_one_case(self, *args, **kwargs):
        """Compute the list of `enb.analysis.draw.PlottableData elements` for
        a single render mode.
        """
        # pylint: disable=unused-argument,too-many-locals,too-many-branches
        # pylint: disable=too-many-statements
        _self, group_label, row = args
        group_df = _self.label_to_df[group_label]
        column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        column_series = group_df[column_name].copy()

        _check_render_mode(_self.analyzer, render_mode)
        assert render_mode == "histogram"

        # Set the analysis range based on column properties if provided,
        # or the data's dynamic range.
        try:
            analysis_range = [
                _self.analyzer.column_to_properties[column_name].plot_min,
                _self.analyzer.column_to_properties[column_name].plot_max]
        except KeyError:
            analysis_range = [None, None]
        xmin_xmax = (_self.analyzer._facet_ranges or {}).get(column_name, self.column_to_xmin_xmax[column_name])
        analysis_range[0] = analysis_range[0] if analysis_range[0] is not None else xmin_xmax[0]
        analysis_range[1] = analysis_range[1] if analysis_range[1] is not None else xmin_xmax[1]
        if analysis_range[0] == analysis_range[1]:
            # Avoid unnecessary warnings from matplotlib
            analysis_range = [analysis_range[0], analysis_range[0] + 1]

        finite_only_series = self.remove_nans_and_report(column_series, column_name, group_label)
        if len(finite_only_series) == 0:
            _self._warn_no_finite_data(render_mode, column_name, group_label)
            row[_column_name] = []

        if math.isinf(analysis_range[0]):
            analysis_range[0] = finite_only_series.min()
        if math.isinf(analysis_range[1]):
            analysis_range[1] = finite_only_series.max()

        # Use numpy to obtain the absolute mass distribution of the data.
        # density=False is used so that we can detect the case where some
        # data is not used.
        if self.reference_group is not None:
            finite_reference = self.remove_nans(self.reference_df[column_name])
            analysis_range = (finite_reference.min(), finite_reference.max())

        hist_y_values, bin_edges = np.histogram(
            finite_only_series,
            bins=_self.analyzer.histogram_bin_count,
            range=analysis_range,
            density=False)

        # Verify that the histogram uses all data
        if sum(hist_y_values) != len(finite_only_series):
            justified_difference = False
            error_msg = f"Not all samples are included in the scalar " \
                        f"value histogram for {column_name} " \
                        f"({sum(hist_y_values)} used out of {len(column_series)}). " \
                        f"The used range was [{analysis_range[0]}, {analysis_range[0]}]."
            if math.isinf(row[f"{column_name}_min"]) or math.isinf(
                    row[f"{column_name}_max"]):
                error_msg += " Note that infinite values have been found " \
                             "in the column, which are not included " \
                             "in the analysis."
                justified_difference = True
            if analysis_range[0] > row[f"{column_name}_min"] or analysis_range[
                1] < row[
                f"{column_name}_max"]:
                error_msg += " This is likely explained by the " \
                             "plot_min/plot_max or y_min/y_max " \
                             "values set for this analysis."
                justified_difference = True
            if justified_difference:
                enb._console.log.info(error_msg)
            else:
                raise ValueError(error_msg)

        row[_column_name] = []

        marker_y_position = 0.5
        if _self.analyzer.bar_width_fraction > 0 \
                and _self.analyzer.main_alpha > 0:
            # The relative distribution is computed based
            # on the selected analysis range only, which
            # may differ from the full column dynamic range
            # (hence the warning(s) above)
            histogram_sum = hist_y_values.sum()
            hist_x_values = 0.5 * (bin_edges[:-1] + bin_edges[1:])
            hist_y_values = hist_y_values / histogram_sum \
                if histogram_sum != 0 else hist_y_values

            marker_y_position = 0.5 * (
                    hist_y_values.max() + hist_y_values.min())

            # Add bars to plot
            row[_column_name].append(draw.BarData(
                x_values=hist_x_values,
                y_values=hist_y_values,
                x_label=_self.analyzer.column_to_properties[column_name].label \
                    if column_name in _self.analyzer.column_to_properties \
                    else clean_column_name(column_name),
                alpha=_self.analyzer.main_alpha,
                extra_kwargs=dict(
                    width=_self.analyzer.bar_width_fraction * (
                            bin_edges[1] - bin_edges[0]))))

        # Add markers at the average points
        row[_column_name].append(draw.ScatterData(
            x_values=[row[f"{column_name}_avg"]],
            y_values=[marker_y_position],
            marker_size=4 * _self.analyzer.main_marker_size,
            alpha=_self.analyzer.main_alpha))

        # Add standard deviation error lines
        if _self.analyzer.show_x_std:
            row[_column_name].append(draw.ErrorLines(
                x_values=[row[f"{column_name}_avg"]],
                y_values=[marker_y_position],
                marker_size=0,
                alpha=_self.analyzer.main_alpha,
                err_neg_values=[row[f"{column_name}_std"]],
                err_pos_values=[row[f"{column_name}_std"]],
                line_width=_self.analyzer.main_line_width,
                vertical=False))

    def compute_hbar_plottable_one_case(self, *args, **kwargs):
        """Compute the list of `enb.analysis.draw.PlottableData elements` for
        a single render mode.
        """
        _self, group_label, row = args
        group_df = _self.label_to_df[group_label]
        column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        column_series = group_df[column_name]

        _check_render_mode(_self.analyzer, render_mode)
        assert render_mode == "hbar"

        finite_only_series = self.remove_nans_and_report(column_series, column_name, group_label)
        if len(finite_only_series) == 0:
            _self._warn_no_finite_data(render_mode, column_name, group_label)
            row[_column_name] = []
            return
        row[_column_name] = [draw.BarData(
            x_values=(0,),
            y_values=(finite_only_series.mean(),),
            vertical=False,
            alpha=_self.analyzer.main_alpha), ]

    def compute_cdf_plottable_one_case(self, *args, **kwargs):
        """Compute the plottable data of the cdf mode for one group: a StepData with the empirical cumulative
        distribution of the finite values, starting at 0 just at the smallest value and reaching 1 at the largest.
        """
        _self, group_label, row = args
        column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        _check_render_mode(_self.analyzer, render_mode)
        assert render_mode == "cdf"
        finite_only_series = self.remove_nans_and_report(
            _self.label_to_df[group_label][column_name], column_name, group_label)
        if len(finite_only_series) == 0:
            _self._warn_no_finite_data(render_mode, column_name, group_label)
            row[_column_name] = []
            return
        values = np.sort(finite_only_series.values.astype(float))
        fractions = np.arange(1, len(values) + 1) / len(values)
        row[_column_name] = [draw.StepData(
            x_values=[float(values[0])] + [float(v) for v in values],
            y_values=[0.0] + [float(f) for f in fractions],
            alpha=1 if _self.analyzer.main_alpha > 0 else 0,
            extra_kwargs=dict(linewidth=_self.analyzer.main_line_width / 2))]

    def compute_boxplot_plottable_one_case(self, *args, **kwargs):
        """Compute the list of `enb.analysis.draw.PlottableData elements` for
        a single render mode.
        """
        _self, group_label, row = args
        group_df = _self.label_to_df[group_label]
        column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        column_series = group_df[column_name]

        _check_render_mode(_self.analyzer, render_mode)
        assert render_mode == "boxplot"

        finite_only_series = self.remove_nans_and_report(column_series, column_name, group_label)
        if len(finite_only_series) == 0:
            _self._warn_no_finite_data(render_mode, column_name, group_label)
            row[_column_name] = []
            return
        with warnings.catch_warnings():
            warnings.filterwarnings("error")
            np.seterr(all="raise")
            try:
                description = scipy.stats.describe(finite_only_series)
                quartiles = scipy.stats.mstats.mquantiles(finite_only_series)
            except (RuntimeWarning, FloatingPointError):
                class Description:
                    """Mimic the description object produced by scipy.stats
                    for cases where automatic description cannot be obtained.
                    """
                    # pylint: disable=too-few-public-methods
                    try:
                        minmax = [finite_only_series.values[0]] * 2
                        mean = finite_only_series.values[0]
                    except IndexError:
                        minmax = 0, 0
                        mean = 0

                description = Description()
                try:
                    quartiles = [finite_only_series.values[0]] * 3
                except IndexError:
                    quartiles = 0, 0, 0
            np.seterr(all="warn")

        q1_q3_box_width = quartiles[2] - quartiles[0]
        if q1_q3_box_width < 0:
            if abs(q1_q3_box_width) > 1e7:
                enb.logger.error(
                    f"Error plotting boxplot with {self.__class__}: "
                    f"invalid negative box width ({q1_q3_box_width}). "
                    f"Setting to 0 instead.")
            q1_q3_box_width = 0

        row[_column_name] = [
            # Box for 1st and 3rd quartiles, main
            draw.Rectangle(
                x_values=(0.5 * (quartiles[0] + quartiles[2]),), y_values=(0,),
                width=q1_q3_box_width,
                line_width=_self.analyzer.main_line_width,
                alpha=_self.analyzer.main_alpha,
                height=0.8),
            # Line for 2nd quartile (median), main
            draw.LineSegment(
                x_values=(quartiles[1],), y_values=(0,),
                line_width=_self.analyzer.main_line_width,
                alpha=_self.analyzer.main_alpha,
                length=0.8,
                vertical=True),
            # Min-max span lines (centered around mean), secondary
            draw.ErrorLines(
                x_values=(description.mean,),
                y_values=(0,),
                err_neg_values=(description.mean - description.minmax[0],),
                err_pos_values=(description.minmax[1] - description.mean,),
                vertical=False,
                line_width=_self.analyzer.secondary_line_width,
                marker_size=_self.analyzer.secondary_marker_size,
                cap_size=2 * _self.analyzer.secondary_line_width,
                alpha=_self.analyzer.secondary_alpha),
        ]

        if _self.analyzer.show_individual_samples:
            row[_column_name].append(draw.ScatterData(
                y_values=[0] * len(finite_only_series.values),
                x_values=list(finite_only_series),
                alpha=_self.analyzer.secondary_alpha,
                marker_size=_self.analyzer.secondary_marker_size,
                marker="o",
            ))


@enb.config.aini.managed_attributes
class TwoNumericAnalyzer(Analyzer):
    """Analyze pairs of columns containing scalar, numeric values. Compute
    basic statistics and produce a scatter plot based on the obtained data.

    As opposed to ScalarNumericAnalyzer, target_columns should be an iterable
    of tuples with 2 column names (other elements are ignored). When
    applicable, the first column in each tuple is considered the x column,
    and the second the y column.
    """
    _ini_section = "enb.analysis.TwoNumericAnalyzer"
    # Common analyzer attributes:
    valid_render_modes = {"scatter", "line"}
    selected_render_modes = set(valid_render_modes)
    plot_title = None
    title_y = None
    show_count = True
    show_global = False
    main_marker_size = 5
    show_x_std = True
    show_y_std = True
    main_alpha = 0.5
    secondary_alpha = 0.5
    semilog_y_min_bound = 1e-5
    main_line_width = 2
    secondary_line_width = 1
    common_group_scale = True
    combine_groups = True
    show_legend = True

    # Specific analyzer attributes:
    # If True, individual data points are shown
    show_individual_samples = True
    # If True, markers of the same group in the exact same x position are
    # grouped into a single one with the average y value. Applies only in the
    # 'line' render mode.
    average_identical_x = False
    # If True, a line displaying linear regression is shown in the 'scatter'
    # render mode
    show_linear_regression = False

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        # Update common rendering kwargs, including the 'pds_by_group_name'
        # entry with the data to be plotted
        column_kwargs = super().update_render_kwargs_one_case(
            column_selection=column_selection, reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df, output_plot_dir=output_plot_dir,
            group_by=group_by, column_to_properties=column_to_properties,
            show_global=show_global, show_count=show_count,
            **column_kwargs)

        # Combine samples in the same x position
        if self.average_identical_x and render_mode == "line":
            # pylint: disable=unused-variable
            for group_name, group_pds in column_kwargs[
                "pds_by_group_name"].items():
                for plottable_data in group_pds:
                    x_to_ylist = collections.defaultdict(list)
                    for x_value, y_value in zip(
                            plottable_data.x_values, plottable_data.y_values):
                        x_to_ylist[x_value].append(y_value)

                    plottable_data.x_values = sorted(x_to_ylist.keys())
                    plottable_data.y_values = [
                        sum(x_to_ylist[x]) / len(x_to_ylist[x])
                        for x in plottable_data.x_values]

        # Update global x and y labels
        try:
            x_column_name, y_column_name = column_selection
        except TypeError as ex:
            raise SyntaxError(
                f"Passed invalid column selection to {self.__class__.__name__}: "
                f"{repr(column_selection)}") from ex
        x_column_properties = _column_properties(column_to_properties, x_column_name)
        y_column_properties = _column_properties(column_to_properties, y_column_name)

        if "global_x_label" not in column_kwargs:
            column_kwargs["global_x_label"] = \
                x_column_properties.label + \
                (f" difference vs. {reference_group}"
                 if reference_group and "scatter" in self.selected_render_modes else "")
        if "global_y_label" not in column_kwargs:
            column_kwargs["global_y_label"] = \
                y_column_properties.label + \
                (f" difference vs. {reference_group}"
                 if reference_group else "")

        # Calculate axis limits
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, x_column_name, "x",
                                 is_difference=bool(reference_group) and "scatter" in self.selected_render_modes)
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, y_column_name, "y",
                                 is_difference=bool(reference_group))

        if len(summary_df) >= 5 and "group_row_margin" not in column_kwargs:
            column_kwargs["group_row_margin"] = 0.2 * len(summary_df)

        return column_kwargs

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> TwoNumericSummary:
        # pylint: disable=too-many-arguments
        return _new_summary(TwoNumericSummary, self, full_df, target_columns, reference_group, group_by,
                            include_all_group)

    def save_analysis_tables(self, group_by: _GroupBy | None, reference_group: str | tuple | None,
                             selected_render_modes: str | Collection[str] | None, summary_df: pd.DataFrame,
                             summary_table: AnalyzerSummary, target_columns: _Columns,
                             column_to_properties: _ColumnToProperties | None, **render_kwargs) -> None:
        """Save csv and tex files into enb.config.options.analysis_dir that
        summarize the results of one target_columns element. If
        enb.config.options.analysis_dir is None or empty, no analysis is
        performed.

        By default, the CSV contains the min, max, avg, std, and median of
        each group. Subclasses may overwrite this behavior.
        """
        # pylint: disable=too-many-arguments,too-many-locals
        for render_mode in selected_render_modes:
            if render_mode == "scatter":
                super().save_analysis_tables(
                    group_by=group_by,
                    reference_group=reference_group,
                    selected_render_modes={render_mode},
                    summary_df=summary_df,
                    summary_table=summary_table,
                    target_columns=target_columns,
                    column_to_properties=column_to_properties,
                    **render_kwargs)
            elif options.analysis_dir:
                for column_pair in target_columns:
                    analysis_output_path = _analysis_csv_path(
                        self, [column_pair], group_by, reference_group, render_mode)
                    os.makedirs(os.path.dirname(analysis_output_path),
                                exist_ok=True)
                    with open(analysis_output_path, "w", encoding="utf-8") \
                            as analysis_file:
                        for _, row in summary_df.iterrows():
                            group_name = row["group_label"]
                            x_values = row[f"{repr(column_pair)}" \
                                           f"_render-{render_mode}"][0].x_values
                            y_values = row[f"{repr(column_pair)}" \
                                           f"_render-{render_mode}"][0].y_values
                            analysis_file.write(
                                ",".join([group_name, column_pair[0]]
                                         + [str(x) for x in x_values])
                                + "\n")
                            analysis_file.write(
                                ",".join(["", column_pair[1]]
                                         + [str(y) for y in y_values])
                                + "\n")


class TwoNumericSummary(ScalarNumericSummary):
    """Summary table used in TwoNumericAnalyzer.

    For this class, target_columns must be a list of tuples, each tuple
    containing two column name, corresponding to x and y, respectively.
    Scalar analysis is provided on each column individually, as well as basic
    correlation metrics for each pair of columns.
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None,
                 include_all_group: bool | None) -> None:
        # pylint: disable=too-many-arguments,non-parent-init-called
        # pylint: disable=super-init-not-called
        AnalyzerSummary.__init__(
            self=self, analyzer=analyzer, full_df=full_df,
            target_columns=target_columns, reference_group=reference_group,
            group_by=group_by, include_all_group=include_all_group)
        self.apply_reference_bias()

        # Add columns that compute the summary information
        self.column_to_stat_description = {}
        self.column_to_xmin_xmax = {}
        for x_y_names in target_columns:
            for column_name in x_y_names:
                _check_target_column(column_name, full_df, target_columns)
                if column_name in self.column_to_xmin_xmax:
                    continue
                self.add_scalar_description_columns(column_name=column_name)

                if len(full_df) == 1 or len(full_df[column_name].unique()) == 1:
                    self.column_to_xmin_xmax[column_name] = (
                        full_df[column_name].iloc[0], full_df[column_name].iloc[0])
                else:
                    try:
                        finite_series = full_df[column_name].replace(
                            [np.inf, -np.inf], np.nan, inplace=False).dropna()
                        self.column_to_xmin_xmax[
                            column_name] = scipy.stats.describe(
                            finite_series.values).minmax
                    except FloatingPointError as ex:
                        enb.logger.error(f"column_name={column_name}")
                        enb.logger.error(
                            f"full_df[column_name].values={full_df[column_name].values}")
                        raise ex

            self.add_twoscalar_description_columns(column_names=x_y_names)

        self.move_render_columns_back()

    def apply_reference_bias(self) -> None:
        """If a reference group is selected, subtract the reference_group's
        average values from all groups, so that reference_group becomes the baseline.

        The scatter and line render modes cannot be simultaneously selected
        if a reference group is selected, since the bias is applied differently
        for each mode.
        """
        if self.reference_group is not None:
            if self.group_by is None:
                raise ValueError(
                    f"Cannot use a not None reference_group if group_by is None "
                    f"(here is {repr(self.reference_group)})")
            if all(mode in self.analyzer.selected_render_modes for mode in ("line", "scatter")):
                raise ValueError(f"{self.analyzer.__class__.__name__} does not support using a "
                                 f"reference group (here {self.reference_group}) "
                                 f"simultaneously for the 'line' and 'scatter' render modes. "
                                 f"Please run this analyzer twice, "
                                 f"once for 'line' and another for 'scatter', "
                                 f"if both are needed.")

            if "scatter" in self.analyzer.selected_render_modes:
                self.apply_reference_bias_scatter()
            elif "line" in self.analyzer.selected_render_modes:
                self.apply_reference_bias_line()
            else:
                raise ValueError(
                    f"Unsupported render mode(s) {self.analyzer.selected_render_modes} "
                    f"in {self.analyzer.__class__.__name__}.")
        else:
            self.reference_avg_by_column = None

    def apply_reference_bias_line(self) -> None:
        """Make the reference group the baseline (if one is selected).
        For each x value, subtract the reference group's average value of each y column.

        All groups must share their x values, i.e., must be x-aligned, or a ValueError
        is raised.

        Each y-column can only be used with one x-column, or a ValueError is raised.
        """
        if self.reference_group is None:
            return
        if "line" not in self.analyzer.selected_render_modes:
            raise ValueError("This method is meant to be called for the scatter render mode,"
                             f"but {self.analyzer.selected_render_modes=}")
        self.reference_df = self.reference_df.copy()

        for group_label, group_df in self.split_groups():
            if group_label == self.reference_group:
                # Keys are the y-column names that have been processed. Values
                # are the corresponding x-columns for each y-column
                # (each y-column can only be used with one x-column)
                processed_y_to_x_columns = dict()
                reference_count_by_xvalue = dict()
                for x_column, y_column in self.target_columns:
                    if y_column in processed_y_to_x_columns:
                        if processed_y_to_x_columns[y_column] != x_column:
                            raise ValueError(
                                "Each y-column can only be used with one x-column."
                                f"However, {repr(y_column)} was used for "
                                f"{repr(x_column)} and {repr(processed_y_to_x_columns[y_column])}")
                        continue
                    processed_y_to_x_columns[y_column] = x_column

                    for x_value in group_df[x_column].unique():
                        reference_filtered_df = group_df.loc[group_df[x_column] == x_value]
                        reference_filtered_df = reference_filtered_df.loc[
                            reference_filtered_df[y_column].notna()]
                        reference_count_by_xvalue[(x_column, x_value)] = len(reference_filtered_df)
                        self.reference_df.loc[self.reference_df[x_column] == x_value, y_column] \
                            -= reference_filtered_df[y_column].mean()

                warning_shown = False
                for target_group_label, target_group_df in self.split_groups():
                    for y_column, x_column in processed_y_to_x_columns.items():
                        for x_value in target_group_df[x_column].unique():
                            target_filtered_df = target_group_df[
                                target_group_df[x_column] == x_value].notna()
                            target_count = len(target_filtered_df)
                            if not warning_shown and target_count != reference_count_by_xvalue[
                                (x_column, x_value)]:
                                enb.logger.warn(
                                    "Warning: when applying group reference bias, it was found that "
                                    f"group {repr(target_group_label)} contained {target_count} elements "
                                    f"for {x_column}={x_value} but the reference group ({self.reference_group}) "
                                    f"contained {reference_count_by_xvalue[(x_column, x_value)]}. This message is shown "
                                    f"only once per call: other columns and/or x values might have the same "
                                    f"problem.")

                break
        else:
            found_groups_str = ','.join(
                repr(label) for label, _ in self.split_groups(
                    reference_df=self.reference_df,
                    include_all_group=self.include_all_group))
            raise ValueError(f"Cannot find {self.reference_group} "
                             f"among defined groups ({found_groups_str})")

    def apply_reference_bias_scatter(self) -> None:
        """Subtract the reference group's average value of all requested x and y columns.
        """
        if self.reference_group is None:
            return
        if "scatter" not in self.analyzer.selected_render_modes:
            raise ValueError("This method is meant to be called for the scatter render mode,"
                             f"but {self.analyzer.selected_render_modes=}")

        for group_label, group_df in self.split_groups():
            if group_label == self.reference_group:
                target_columns = set()
                for column1, column2 in self.target_columns:
                    target_columns.add(column1)
                    target_columns.add(column2)

                self.reference_avg_by_column = {
                    column:
                        group_df[group_df[column].notna()][column].mean()
                    for column in target_columns
                }

                self.reference_df = self.reference_df.copy()
                for column, avg in self.reference_avg_by_column.items():
                    self.reference_df[column] -= avg
                break
        else:
            found_groups_str = ','.join(
                repr(label) for label, _ in self.split_groups(
                    reference_df=self.reference_df,
                    include_all_group=self.include_all_group))
            raise ValueError(f"Cannot find {self.reference_group} "
                             f"among defined groups ({found_groups_str})")

    def add_twoscalar_description_columns(self, column_names: Sequence[str]) -> None:
        """Add columns that compute several statistics considering two
        columns jointly, e.g., their correlation.
        """
        for descriptor in ["pearson_correlation", "pearson_correlation_pvalue",
                           "spearman_correlation",
                           "spearman_correlation_pvalue",
                           "linear_lse_slope", "linear_lse_intercept"]:
            column_properties = enb.tables.table.ColumnProperties(
                name=f"{column_names[0]}_{column_names[1]}_{descriptor}",
                label=f"{descriptor[:1].upper() + descriptor[1:]} "
                      f"for {column_names[0]}, {column_names[1]}".replace(
                    "_", " "))
            self.add_column_function(
                self,
                fun=functools.partial(self.set_twoscalar_description,
                                      column_selection=column_names),
                column_properties=column_properties)

    def set_twoscalar_description(self, *args, **kwargs):
        """Set basic descriptive statistics for the target column
        """
        _self, group_label, row = args
        x_column_name, y_column_name = kwargs["column_selection"]

        def compute() -> dict[str, float]:
            full_series_x = _self.label_to_df[group_label][x_column_name]
            finite_series_x = self.remove_nans(full_series_x)
            full_series_y = _self.label_to_df[group_label][y_column_name]
            finite_series_y = self.remove_nans(full_series_y)
            with warnings.catch_warnings():
                warnings.filterwarnings("error")
                try:
                    pearson = scipy.stats.pearsonr(finite_series_x, finite_series_y)
                    spearman = scipy.stats.spearmanr(finite_series_x, finite_series_y)
                    lr_results = scipy.stats.linregress(finite_series_x, finite_series_y)
                    return dict(
                        pearson_correlation=pearson[0], pearson_correlation_pvalue=pearson[1],
                        spearman_correlation=spearman[0], spearman_correlation_pvalue=spearman[1],
                        linear_lse_slope=lr_results.slope, linear_lse_intercept=lr_results.intercept)
                except (RuntimeWarning, FloatingPointError, ValueError) as ex:
                    enb.logger.debug(
                        f"{self.__class__.__name__}: "
                        f"Cannot set correlation metrics for "
                        f"({x_column_name=}, {y_column_name=}, {group_label=}): "
                        f"{repr(ex)}")
                    return dict.fromkeys(
                        ("pearson_correlation", "pearson_correlation_pvalue", "spearman_correlation",
                         "spearman_correlation_pvalue", "linear_lse_slope", "linear_lse_intercept"),
                        float("inf"))

        stats = _self.cached_statistics("two", group_label, [x_column_name, y_column_name], compute)
        for name, value in stats.items():
            row[f"{x_column_name}_{y_column_name}_{name}"] = value

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Column-setting function that computes a list of
        `enb.analysis.draw.PlottableData elements` for this case (group, column,
        render_mode).

        See `enb.analysis.analyzers.base.AnalyzerSummary.compute_plottable_data_one_case`
        for additional information.
        """
        # pylint: disable=too-many-locals,too-many-locals,too-many-branches
        _self, group_label, row = args
        group_df = self.label_to_df[group_label]
        x_column_name, y_column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        reference_group = kwargs["reference_group"]
        x_column_series = group_df[x_column_name]
        y_column_series = group_df[y_column_name]
        _check_render_mode(_self.analyzer, render_mode)

        plds_this_case = []
        if render_mode == "scatter":
            plds_this_case.append(draw.ScatterData(
                x_values=[row[f"{x_column_name}_avg"]],
                y_values=[row[f"{y_column_name}_avg"]],
                alpha=_self.analyzer.main_alpha,
                marker_size=5 * _self.analyzer.main_marker_size))
            if self.analyzer.show_individual_samples:
                plds_this_case.append(draw.ScatterData(
                    x_values=x_column_series.values,
                    y_values=y_column_series.values,
                    alpha=_self.analyzer.main_alpha,
                    marker_size=5 * _self.analyzer.secondary_marker_size,
                    extra_kwargs=dict(linewidths=0)))
            if self.analyzer.show_x_std:
                plds_this_case.append(draw.ErrorLines(
                    x_values=[row[f"{x_column_name}_avg"]],
                    y_values=[row[f"{y_column_name}_avg"]],
                    marker_size=0,
                    alpha=_self.analyzer.secondary_alpha,
                    err_neg_values=[row[f"{x_column_name}_std"]],
                    err_pos_values=[row[f"{x_column_name}_std"]],
                    line_width=_self.analyzer.secondary_line_width,
                    vertical=False))
            if self.analyzer.show_y_std:
                plds_this_case.append(draw.ErrorLines(
                    x_values=[row[f"{x_column_name}_avg"]],
                    y_values=[row[f"{y_column_name}_avg"]],
                    marker_size=0,
                    alpha=_self.analyzer.secondary_alpha,
                    err_neg_values=[row[f"{y_column_name}_std"]],
                    err_pos_values=[row[f"{y_column_name}_std"]],
                    line_width=_self.analyzer.secondary_line_width,
                    vertical=True))
            if self.analyzer.show_linear_regression:
                x_min, x_max = row[f"{x_column_name}_min"], row[
                    f"{x_column_name}_max"]
                slope = row[f"{x_column_name}_{y_column_name}_linear_lse_slope"]
                intercept = row[
                    f"{x_column_name}_{y_column_name}_linear_lse_intercept"]

                if any(not math.isfinite(x) for x in (
                        slope, intercept, x_min, x_max)):
                    x_values = []
                    y_values = []
                else:
                    x_values = [x_min, x_max]
                    y_values = [intercept + slope * x for x in (x_min, x_max)]
                plds_this_case.append(draw.LineData(
                    x_values=x_values, y_values=y_values,
                    marker_size=0, alpha=_self.analyzer.secondary_alpha,
                    line_width=_self.analyzer.secondary_line_width))
        elif render_mode == "line":
            if self.group_by == "family_label":
                # If available, the task families given in kwargs are used
                try:
                    group_by = kwargs["task_families"]
                except KeyError:
                    group_by = self.group_by
            else:
                group_by = self.group_by

            if is_family_grouping(group_by=group_by):
                # Family line plots look into the task names and produce
                # one marker per task, linking same-family tasks with a line.
                x_values = []
                y_values = []

                current_family = \
                    [f for f in group_by if f.label == group_label][0]
                for task_name in current_family.task_names:
                    task_df = group_df[group_df["task_name"] == task_name]
                    x_values.append(task_df[x_column_name].mean())
                    y_values.append(task_df[y_column_name].mean())
            else:
                # Regular line plots are sorted by x values
                x_values, y_values = zip(*sorted(zip(
                    x_column_series.values, y_column_series.values)))
            plds_this_case.append(draw.LineData(
                x_values=x_values,
                y_values=y_values,
                alpha=_self.analyzer.main_alpha,
                # Only a width set on purpose is used: the default of lines is thinner than main_line_width
                line_width=(_self.analyzer.main_line_width if "main_line_width" in vars(_self.analyzer) else 1.5),
                marker_size=_self.analyzer.main_marker_size - 1))
        else:
            raise SyntaxError(
                f"Invalid render mode {repr(render_mode)} not within the "
                f"supported ones for {_self.analyzer.__class__.__name__} "
                f"({repr(_self.analyzer.valid_render_modes)}")

        # Plot the reference lines only once per plot to maintain the desired alpha
        if reference_group is not None and \
                ((group_label == sorted(self.label_to_df.keys())[
                    0] and group_label != reference_group)
                 or (sorted(self.label_to_df.keys())[0] == reference_group
                     and sorted(self.label_to_df.keys())[0] == group_label)):
            if "scatter" in self.analyzer.selected_render_modes:
                plds_this_case.append(draw.VerticalLine(
                    x_position=self.reference_avg_by_column[x_column_name],
                    color="black",
                    alpha=0.3,
                    line_width=1))
                plds_this_case.append(draw.HorizontalLine(
                    y_position=self.reference_avg_by_column[y_column_name],
                    color="black",
                    alpha=0.3,
                    line_width=1))

        return plds_this_case


@enb.config.aini.managed_attributes
class DictNumericAnalyzer(Analyzer):
    """Analyzer for columns with associated ColumnProperties having
    has_dict=True. Dictionaries are expected to have numeric entries.
    """
    _ini_section = "enb.analysis.DictNumericAnalyzer"
    # Common analyzer attributes:
    valid_render_modes = {"line"}
    selected_render_modes = set(valid_render_modes)
    plot_title = None
    title_y = None
    show_count = True
    show_global = True
    show_x_std = True
    show_y_std = True
    main_marker_size = None
    secondary_marker_size = None
    # Marker of the main lines: any matplotlib marker, or "None" for lines without markers. When groups are combined
    # in one subplot (combine_groups=True), the markers of the groups are replaced by a cycle of markers, except "None".
    main_marker = "o"
    main_alpha = 0.5
    secondary_alpha = 0.5
    semilog_y_min_bound = 1e-5
    main_line_width = 2
    secondary_line_width = 2
    common_group_scale = True
    combine_groups = False
    show_legend = False

    # Specific analyzer attributes:
    show_individual_samples = True
    # False: the keys are plotted next to each other, in order, whatever their values. True: numeric keys are placed
    # at their value, so that the distances between them are to scale (ignored if a key_to_x mapping is given).
    x_by_key_value = False
    # Columns of dictionaries are not stored in the shared Arrow data (they would be turned into structs):
    # requests are always reduced in the main process.
    serial_summary = True

    def __init__(self, csv_support_path: str | None = None,
                 column_to_properties: _ColumnToProperties | None = None,
                 progress_report_period: float | None = None,
                 combine_keys_callable: Callable | None = None) -> None:
        """
        :param csv_support_path: support path where results are to be stored.
          If None, results are not automatically made persistent.
        :param column_to_properties: dictionary mapping column names to
          ther properties
        :param progress_report_period: period with which progress reports
          are emitted by the parallel computation of the analysis table.
        :param combine_keys_callable: if not None, it must be a callable that
          takes dictionary with numeric values and return another one with
          possibly different keys (e.g., merging several dict keys into one).
        """
        super().__init__(csv_support_path=csv_support_path,
                         column_to_properties=column_to_properties,
                         progress_report_period=progress_report_period)
        self.combine_keys_callable = combine_keys_callable
        # Overwritten with every analyzed request (see _prepare_request)
        self.column_name_to_keys = {}

    def plan(self, full_df: pd.DataFrame, target_columns: _Columns,
             selected_render_modes: str | Collection[str] | None = None, output_plot_dir: str | None = None,
             group_by: _GroupBy | None = None, reference_group: str | tuple | None = None,
             column_to_properties: _ColumnToProperties | None = None, show_global: bool | None = None,
             show_count: bool | None = None, key_to_x: Mapping | None = None, **render_kwargs) -> PlotRequest:
        """Queue the analysis of columns containing dictionaries with numeric data
        (see :meth:`enb.analysis.analyzers.base.Analyzer.plan`; `get_df` accepts the same parameters).

        :param full_df: full DataFrame instance with data to be plotted
          and/or analyzed.
        :param target_columns: columns to be analyzed, each with dictionary values.
        :param selected_render_modes: a potentially empty list of mode names,
          all of which must be in self.valid_render_modes. Each mode represents
          a type of analysis or plotting.
        :param group_by: if not None, the name of the column to be used for
          grouping.
        :param reference_group: if not None, the reference group name against
          which data are to be analyzed.
        :param output_plot_dir: path of the directory where the plot/plots
          is/are to be saved. If None, the default output plots path given by
          `enb.config.options` is used.
        :param column_to_properties: dictionary with ColumnProperties
          entries.
        :param show_global: if True, a group containing all elements is also
          included in the analysis
        :param key_to_x: if provided, it can be a mapping between the keys
          found in the column data dictionaries, and the x value in which they
          should be plotted.
        :return: the queued :class:`enb.analysis.analyzers.base.PlotRequest`
        """
        # pylint: disable=too-many-arguments,arguments-differ
        request = super().plan(
            full_df=full_df, target_columns=target_columns, selected_render_modes=selected_render_modes,
            output_plot_dir=output_plot_dir, group_by=group_by, reference_group=reference_group,
            column_to_properties=column_to_properties, show_global=show_global, show_count=show_count,
            **render_kwargs)
        request.analyzer_state["key_to_x"] = dict(key_to_x) if key_to_x is not None else None
        return request

    def get_df(self, full_df: pd.DataFrame, target_columns: _Columns,
               selected_render_modes: str | Collection[str] | None = None, output_plot_dir: str | None = None,
               group_by: _GroupBy | None = None, reference_group: str | tuple | None = None,
               column_to_properties: _ColumnToProperties | None = None, show_global: bool | None = None,
               show_count: bool | None = None, key_to_x: Mapping | None = None, **render_kwargs) -> pd.DataFrame:
        """Analyze and plot columns containing dictionaries with numeric data
        (:meth:`plan` followed by the rendering of that single request; the parameters are those of :meth:`plan`).

        :return: a |DataFrame| instance with analysis results
        """
        # pylint: disable=too-many-arguments,arguments-differ
        return self._render_now(self.plan(
            full_df=full_df, target_columns=target_columns, selected_render_modes=selected_render_modes,
            output_plot_dir=output_plot_dir, group_by=group_by, reference_group=reference_group,
            column_to_properties=column_to_properties, show_global=show_global, show_count=show_count,
            key_to_x=key_to_x, **render_kwargs))

    def _prepare_request(self, request: PlotRequest) -> pd.DataFrame:
        """Combine the keys of the dictionaries (once, so that the key_to_x mapping is shared across all
        groups) and set the per-request state used while analyzing and rendering."""
        # pylint: disable=attribute-defined-outside-init
        self.key_to_x = request.analyzer_state.get("key_to_x")
        target_columns = request.target_columns
        if isinstance(target_columns, str):
            target_columns = [target_columns]
        combined_df = request.full_df.copy()
        self.column_name_to_keys = {}
        for column_name in target_columns:
            if self.combine_keys_callable:
                combined_df[f"__{column_name}_combined"] = combined_df[column_name].apply(
                    self.combine_keys_callable)
            else:
                combined_df[f"__{column_name}_combined"] = combined_df[column_name]
            self.column_name_to_keys[column_name] = set()
            for key_set in combined_df[f"__{column_name}_combined"].apply(
                    lambda d: tuple(d.keys())).unique():
                for k in key_set:
                    self.column_name_to_keys[column_name].add(k)
            self.column_name_to_keys[column_name] = sorted(self.column_name_to_keys[column_name])
        return combined_df

    def _finish_request(self, request: PlotRequest) -> None:
        # pylint: disable=attribute-defined-outside-init
        self.key_to_x = None

    def key_positions(self, column_name: str, keys: Iterable) -> list:
        """The x values where the given keys of the column are plotted (see key_to_x and x_by_key_value)."""
        if self.key_to_x:
            return [self.key_to_x[k] for k in keys]
        all_keys = self.column_name_to_keys[column_name]
        if self.x_by_key_value and not any(isinstance(k, str) for k in all_keys):
            return list(keys)
        position = {k: i for i, k in enumerate(all_keys)}
        return [position[k] for k in keys]

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        # pylint: disable=too-many-arguments
        # Update common rendering kwargs
        column_kwargs = super().update_render_kwargs_one_case(
            column_selection=column_selection, reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df, output_plot_dir=output_plot_dir,
            group_by=group_by, column_to_properties=column_to_properties,
            show_global=show_global, show_count=show_count,
            **column_kwargs)

        # Update global x and y labels
        column_name = column_selection
        column_properties = column_to_properties[column_name]

        if "global_x_label" not in column_kwargs:
            column_kwargs["global_x_label"] = f"{column_properties.label}"
        if "global_y_label" not in column_kwargs:
            column_kwargs["global_y_label"] = ""

        # Adjust a common scale for all subplots
        if self.common_group_scale and (
                "y_min" not in column_kwargs and "y_max" not in column_kwargs):
            self.adjust_common_row_axes(column_kwargs=column_kwargs,
                                        column_selection=column_selection,
                                        render_mode=render_mode,
                                        summary_df=summary_df)

        # Set the x ticks and labels: the first, middle and last keys, where they are plotted (with x_by_key_value,
        # the axis is a numeric one and matplotlib chooses the ticks)
        keys = self.column_name_to_keys[column_name]
        numeric_axis = self.x_by_key_value and not self.key_to_x and not any(isinstance(k, str) for k in keys)
        if not numeric_axis:
            tick_keys = [keys[0], keys[len(keys) // 2], keys[-1]]
            if self.key_to_x:
                tick_keys = [k for k in tick_keys if k in self.key_to_x]
            if "x_tick_list" not in column_kwargs:
                column_kwargs["x_tick_list"] = self.key_positions(column_name, tick_keys)
                column_kwargs.setdefault("x_tick_label_list", [
                    f"{k:g}" if isinstance(k, float) else str(k) for k in tick_keys])
            else:
                column_kwargs.setdefault("x_tick_label_list", [str(x) for x in column_kwargs["x_tick_list"]])

        return column_kwargs

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> DictNumericSummary:
        # pylint: disable=too-many-arguments
        return _new_summary(DictNumericSummary, self, full_df, target_columns, reference_group, group_by,
                            include_all_group)


class DictNumericSummary(AnalyzerSummary):
    """Summary table for the DictNumericAnalyzer.
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None,
                 include_all_group: bool | None) -> None:
        # pylint: disable=too-many-arguments
        AnalyzerSummary.__init__(
            self=self, analyzer=analyzer, full_df=full_df,
            target_columns=target_columns, reference_group=reference_group,
            group_by=group_by, include_all_group=include_all_group)

        for column_name in target_columns:
            # The original dicts are combined based on the analyzer's
            # combine_keys_callable
            try:
                if not self.analyzer.column_to_properties[
                    column_name].has_dict_values:
                    raise ValueError(
                        f"Attempting to use {self.__class__.__name__} on "
                        f"column {repr(column_name)}, which is does not have "
                        f"has_dict_values=True in its column properties.")
            except KeyError:
                pass

        self.add_group_description_columns()
        self.move_render_columns_back()

    def add_group_description_columns(self) -> None:
        """Add several columns that compute basic (scalar) numerical stats
        including min, max, avg, standard deviation and median.
        """
        for column_name in self.target_columns:
            for descriptor in ["min", "max", "avg", "std", "median"]:
                self.add_column_function(
                    self,
                    fun=functools.partial(self.set_group_description,
                                          column_selection=column_name),
                    column_properties=enb.tables.table.ColumnProperties(
                        name=f"{column_name}_{descriptor}",
                        label=f"{column_name}: {descriptor}",
                        has_dict_values=True))

    def set_group_description(self, *args, **kwargs):
        """Set the columns that compute basic (scalar) numerical stats
        including min, max, avg, standard deviation and median.
        """
        # pylint: disable=too-many-locals
        _self, group_label, row = args
        column_name = kwargs["column_selection"]
        group_df = _self.label_to_df[group_label]
        full_series = group_df[column_name]
        finite_series = self.remove_nans(full_series)

        if len(full_series) != len(finite_series):
            if len(finite_series) > 0:
                enb.logger.warn(
                    f"{_self.__class__.__name__}: "
                    f"set_scalar_description for group {repr(group_label)}, "
                    f"column {repr(column_name)} "
                    f"is ignoring infinite values "
                    f"({100 * (1 - len(finite_series) / len(full_series)):.2f}%"
                    f" of the total).")
            else:
                enb.logger.warn(
                    f"{_self.__class__.__name__}: "
                    f"set_scalar_description for group {repr(group_label)}, "
                    f"column {repr(column_name)} "
                    f"found only infinite values. "
                    f"Several statistics will be nan for this case.")

        x_values = []
        min_values = []
        max_values = []
        avg_values = []
        std_values = []
        median_values = []
        key_values = []
        for i, k in enumerate(_self.analyzer.column_name_to_keys[column_name]):
            # pylint: disable=cell-var-from-loop
            values = group_df[f"__{column_name}_combined"].apply(
                lambda d: d[k] if k in d else None).dropna()
            if len(values) > 0:
                if _self.analyzer.key_to_x:
                    try:
                        x_values.append(_self.analyzer.key_to_x[k])
                    except KeyError:
                        enb.logger.debug(
                            f"{self.__class__.__name__}: "
                            f"Key {k} not present in "
                            f"{self.analyzer.__class__.__name__}'s key_to_x. "
                            f"Ignoring.")
                        continue
                else:
                    x_values.append(i)
                key_values.append(k)

                with warnings.catch_warnings():
                    try:
                        warnings.filterwarnings("error")
                        description = scipy.stats.describe(values)
                        min_values.append(description.minmax[0])
                        max_values.append(description.minmax[1])
                        avg_values.append(description.mean)
                        std_values.append(math.sqrt(description.variance))
                        median_values.append(values.median())
                    except (FloatingPointError, RuntimeWarning):
                        min_values.append(values.min())
                        max_values.append(values.max())
                        avg_values.append(values.mean())
                        std_values.append(
                            values.std() if len(np.unique(values)) > 1 else 0)
                        median_values.append(values.median())

        for label, data_list in (("min", min_values),
                                 ("max", max_values),
                                 ("avg", avg_values),
                                 ("std", std_values),
                                 ("median", median_values)):
            row[f"{column_name}_{label}"] = dict(zip(key_values, data_list))

    def combine_keys(self, *args, **kwargs):
        """Combine the keys of a column
        """
        _self, group_label, row = args  # pylint: disable=unused-variable
        column_name = kwargs["column_selection"]
        try:
            row[_column_name] = self.analyzer.combine_keys_callable(
                row[column_name])
        except TypeError:
            row[_column_name] = row[column_name]

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Column-setting function that computes a list of
        `enb.analysis.draw.PlottableData elements` for this case (group, column,
        render_mode).

        See `enb.analysis.analyzers.base.AnalyzerSummary.compute_plottable_data_one_case`
        for additional information.
        """
        _self, group_label, row = args  # pylint: disable=unused-variable
        column_name = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        _check_render_mode(_self.analyzer, render_mode)

        # Only one mode is supported in this version of enb
        assert render_mode == "line"

        row[_column_name] = []
        if not row[f"{column_name}_avg"]:
            return

        key_values, avg_values = zip(*sorted(row[f"{column_name}_avg"].items()))

        x_values = _self.analyzer.key_positions(column_name, key_values)

        if _self.analyzer.show_individual_samples and \
                (self.analyzer.secondary_alpha is None
                 or self.analyzer.secondary_alpha > 0):
            row[_column_name].append(draw.ScatterData(
                x_values=x_values,
                y_values=avg_values,
                alpha=self.analyzer.secondary_alpha))
        if render_mode == "line":
            row[_column_name].append(draw.LineData(
                x_values=x_values, y_values=avg_values,
                alpha=self.analyzer.main_alpha,
                line_width=_self.analyzer.main_line_width,
                marker=_self.analyzer.main_marker,
                marker_size=_self.analyzer.main_marker_size, ))
            if _self.analyzer.show_y_std:
                _, std_values = zip(*sorted(row[f"{column_name}_std"].items()))
                assert len(_) == len(x_values)
                row[_column_name].append(draw.ErrorLines(
                    x_values=x_values, y_values=avg_values,
                    err_neg_values=std_values, err_pos_values=std_values,
                    alpha=_self.analyzer.secondary_alpha,
                    vertical=True))
        else:
            raise ValueError(
                f"Unexpected render mode {render_mode} "
                f"for {self.__class__.__name__}")


@enb.config.aini.managed_attributes
class ScalarNumeric2DAnalyzer(ScalarNumericAnalyzer):
    """Analyzer able to process scalar numeric values located on an (x, y) plane.
    The target_columns parameter must be an iterable of tuples with
    3 elements, containing the columns with the x, y and data coordinates,
    e.g., ("column_x", "column_y", "column_data").

    Each of the three columns must contain scalar numerical data and are treated as such.

    In order to do something similar but with categorical (string) x and y axis
    (e.g., to display a table of numerical means indexed by corpus and task label)
    please see the ScalarTwoGroupAnalyzer class.
    """
    _ini_section = "enb.analysis.ScalarNumeric2DAnalyzer"

    bin_count = 50
    valid_render_modes = {"colormap"}
    _supports_facets = False
    selected_render_modes = {"colormap"}
    x_tick_format_str = "{:.2f}"
    y_tick_format_str = "{:.2f}"
    color_map = "inferno"
    no_data_color = (1, 1, 1, 0)
    bad_data_color = "magenta"

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        # pylint: disable=too-many-statements
        column_kwargs = Analyzer.update_render_kwargs_one_case(
            self, column_selection=column_selection,
            reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df,
            output_plot_dir=output_plot_dir,
            group_by=group_by,
            column_to_properties=column_to_properties,
            show_global=show_global,
            show_count=show_count,
            **column_kwargs)

        if "global_x_label" not in column_kwargs:
            column_kwargs["global_x_label"] = _column_label(column_to_properties, column_selection[0])

        if "global_y_label" not in column_kwargs:
            column_kwargs["global_y_label"] = None

        if render_mode == "colormap":
            for group_name, plds in column_kwargs["pds_by_group_name"].items():
                # p and pd are PlottableData instances
                for plottable_data in (pld for pld in plds if
                                       isinstance(pld, draw.Histogram2D)):
                    plottable_data.colormap_label = _column_label(column_to_properties, column_selection[2])

            histogram_pds = list(
                p for group_name, plds in
                column_kwargs["pds_by_group_name"].items()
                for p in plds if isinstance(p, draw.Histogram2D))
            assert histogram_pds

            h2d = histogram_pds[0]

            if "x_tick_list" not in column_kwargs:
                column_kwargs["x_tick_list"] = list(h2d.x_values)
                column_kwargs["x_tick_label_list"] = [
                    self.x_tick_format_str.format(e) for e in h2d.x_edges]
                if len(column_kwargs["x_tick_label_list"]) > 5:
                    column_kwargs["x_tick_list"] = [
                        h2d.x_values[0],
                        0.5 * (h2d.x_values[0] + h2d.x_values[-1]),
                        h2d.x_values[-1],
                    ]
                    column_kwargs["x_tick_label_list"] = [
                        self.x_tick_format_str.format(e) for e in (
                            h2d.x_edges[0],
                            0.5 * (h2d.x_edges[0] + h2d.x_edges[-1]),
                            h2d.x_edges[-1])]

            if "y_tick_list" not in column_kwargs:
                column_kwargs["y_tick_list"] = list(h2d.y_values)
                column_kwargs["y_tick_label_list"] = [
                    self.y_tick_format_str.format(e) for e in h2d.y_edges]
                if len(column_kwargs["y_tick_label_list"]) > 5:
                    column_kwargs["y_tick_list"] = [
                        h2d.y_values[0],
                        0.5 * (h2d.y_values[0] + h2d.y_values[-1]),
                        h2d.y_values[-1],
                    ]
                    column_kwargs["y_tick_label_list"] = [
                        self.y_tick_format_str.format(e) for e in (
                            h2d.y_edges[0],
                            0.5 * (h2d.y_edges[0] + h2d.y_edges[-1]),
                            h2d.y_edges[-1])]

            if "x_min" not in column_kwargs:
                column_kwargs["x_min"] = -0.5
            if "x_max" not in column_kwargs:
                column_kwargs["x_max"] = h2d.x_values[-1]
            if "y_min" not in column_kwargs:
                column_kwargs["y_min"] = -0.5
            if "y_max" not in column_kwargs:
                column_kwargs["y_max"] = h2d.y_values[-1]
            column_kwargs["x_tick_label_angle"] = 90

            column_kwargs["left_y_label"] = True

            y_column_label = _column_label(column_to_properties, column_selection[1])

            if not column_kwargs["combine_groups"] and len(
                    column_kwargs["pds_by_group_name"]) > 1:
                for group_name, pds in column_kwargs[
                    "pds_by_group_name"].items():
                    for plottable_data in (p for p in pds
                                           if isinstance(p,
                                                         draw.Histogram2D)):
                        plottable_data.colormap_label = \
                            f"{plottable_data.colormap_label}" \
                            + (
                                f" vs {column_kwargs['y_labels_by_group_name'][reference_group]}"
                                if reference_group and plottable_data.colormap_label else "") \
                            + ("\n" if plottable_data.colormap_label else "") \
                            + f"{column_kwargs['y_labels_by_group_name'][group_name]}"

            # The y_labels_by_group_name key is set to the y label name; the
            # group name is shown to the right of the colorbar.
            column_kwargs["y_labels_by_group_name"] = {
                group_name: y_column_label
                for group_name in column_kwargs["pds_by_group_name"].keys()}

        return column_kwargs

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> ScalarNumeric2DSummary:
        """Dynamically build a SummaryTable instance for scalar value analysis.
        """
        # pylint: disable=too-many-arguments
        return _new_summary(ScalarNumeric2DSummary, self, full_df, target_columns, reference_group, group_by,
                            include_all_group)


class ScalarNumeric2DSummary(ScalarNumericSummary):
    """Compute the numerical summaries for a :class:`ScalarNumeric2DAnalyzer`.
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None,
                 include_all_group: bool | None) -> None:
        # pylint: disable=too-many-arguments,
        # pylint: disable=non-parent-init-called,super-init-not-called
        AnalyzerSummary.__init__(
            self=self,
            analyzer=analyzer, full_df=full_df, target_columns=target_columns,
            reference_group=reference_group, group_by=group_by,
            include_all_group=include_all_group)
        self.column_to_min_max = {}

        for column_tuple in target_columns:
            for column_name in column_tuple:
                _check_target_column(column_name, full_df, target_columns)

                if column_name in self.column_to_min_max:
                    continue

                # Add columns that compute the summary information
                self.add_scalar_description_columns(column_name=column_name)

                # Compute the global dynamic range of all input samples (before grouping)
                finite_series = full_df[column_name].replace([np.inf, -np.inf],
                                                             np.nan,
                                                             inplace=False).dropna()
                if len(finite_series) > 1:
                    try:
                        self.column_to_min_max[
                            column_name] = scipy.stats.describe(
                            finite_series.values).minmax
                    except FloatingPointError as ex:
                        raise FloatingPointError(
                            f"Invalid finite_series.values="
                            f"{finite_series.values}") from ex
                elif len(finite_series) == 1:
                    self.column_to_min_max[column_name] = [
                        finite_series.values[0], finite_series.values[0]]
                else:
                    self.column_to_min_max[column_name] = [None, None]

        self.move_render_columns_back()

    def apply_reference_bias(self) -> None:
        """Compute the average value of the reference group for each target
        column and subtract it from the dataframe being analyzed. If not
        reference group is present, no action is performed.
        """
        if self.reference_group is not None:
            if self.group_by is None:
                raise ValueError(
                    f"Cannot use a not-None reference_group if group_by is None "
                    f"(here is {repr(self.reference_group)})")

            for group_label, group_df in self.split_groups():
                if group_label == self.reference_group:
                    self.reference_avg_by_column = {
                        colum: group_df[group_df[colum].notna()][colum].mean()
                        for colum in (t[2] for t in self.target_columns)
                    }

                    self.reference_df = self.reference_df.copy()
                    for column, avg in self.reference_avg_by_column.items():
                        self.reference_df[column] -= avg
                    break
        else:
            self.reference_avg_by_column = None

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Column-setting function that computes a list of
        `enb.analysis.draw.PlottableData elements` for this case (group, column,
        render_mode).

        See `enb.analysis.analyzers.base.AnalyzerSummary.compute_plottable_data_one_case`
        for additional information.
        """
        if kwargs["render_mode"] == "colormap":
            return self.compute_colormap_plottable_one_case(*args, **kwargs)

        raise ValueError(f"Invalid render mode {kwargs['render_mode']}")

    def compute_colormap_plottable_one_case(self, *args, **kwargs):
        """Compute the list of `enb.analysis.draw.PlottableData elements` for
        a single render mode.
        """
        # pylint: disable=too-many-locals
        _self, group_label, row = args
        group_df = _self.label_to_df[group_label]
        x_column_name, y_column_name, data_column_name = \
            kwargs["column_selection"]
        data_column_label = _column_label(kwargs.get("column_to_properties"), data_column_name)

        render_mode = kwargs["render_mode"]
        x_column_series = group_df[x_column_name].apply(float)
        y_column_series = group_df[y_column_name].apply(float)
        data_column_series = group_df[data_column_name].apply(float)

        _check_render_mode(_self.analyzer, render_mode)

        common_range = np.array(
            [list(self.column_to_min_max[x_column_name]),
             list(self.column_to_min_max[y_column_name])])

        histogram, x_edges, y_edges = np.histogram2d(
            x=x_column_series, y=y_column_series, density=False,
            range=common_range,
            weights=data_column_series, bins=self.analyzer.bin_count)

        counts, _, _ = np.histogram2d(
            x=x_column_series, y=y_column_series, density=False,
            range=common_range,
            bins=self.analyzer.bin_count)
        histogram /= np.clip(counts, 1, None)
        histogram[counts == 0] = np.nan  # bins without data are not shown (they are not a value of zero)

        try:
            vmin = kwargs["column_to_properties"][data_column_name].plot_min
        except (TypeError, KeyError):
            vmin = None
        try:
            vmax = kwargs["column_to_properties"][data_column_name].plot_max
        except (TypeError, KeyError):
            vmax = None

        row[_column_name] = [draw.Histogram2D(
            x_edges=x_edges, y_edges=y_edges, matrix_values=histogram,
            colormap_label=data_column_label,
            vmin=vmin,
            vmax=vmax,
            no_data_color=self.analyzer.no_data_color,
            bad_data_color=self.analyzer.bad_data_color,
            color_map=self.analyzer.color_map)]


@enb.config.aini.managed_attributes
class ScalarNumeric3DAnalyzer(Analyzer):
    """Analyzer of a numeric column z that depends on two continuous numeric columns x and y (e.g., an efficiency
    profile). `target_columns` is a list of tuples with 3 column names, ``("column_x", "column_y", "column_z")``.

    The render modes are "surface" (a 3D axes, see `kind`) and "contour" (iso-lines in a 2D axes, see `levels` and
    `filled`). The (x, y) samples can lie on a grid or be scattered (they are triangulated); the samples with the
    same (x, y) are replaced by their mean z. With `group_by`, the groups share the axes (surfaces with transparency,
    iso-lines of one color per group) when `combine_groups` is True, except for filled contours, and otherwise
    each group has its own panel.

    The attributes below can be set on the analyzer, in the declarative specs (`enb.Surface("x", "y", "z", kind="wireframe")`)
    and in the `.ini` files.
    """
    _ini_section = "enb.analysis.ScalarNumeric3DAnalyzer"
    valid_render_modes = {"surface", "contour"}
    selected_render_modes = {"surface", "contour"}
    _supports_facets = False
    combine_groups = True
    show_count = False
    fig_width = 6.0
    fig_height = 5.0
    # Matplotlib colormap of z (color of the surface, filled contours, color bar)
    color_map = "viridis"
    # "surface" mode: "surface" (filled mesh), "wireframe" (mesh lines only) or "scatter" (one 3D point per sample)
    kind = "surface"
    # "surface" mode: elevation and azimuth of the point of view in degrees (None: matplotlib's, 30 and -60)
    elev = None
    azim = None
    # Limits of the z axis and of the colormap (None: the plot_min and plot_max of the z column, or else the range of z)
    z_min = None
    z_max = None
    # "surface" mode: transparency of the surface (None: 0.9 for one group, 0.55 for several groups)
    alpha = None
    # "contour" mode: number of levels, or list of the z values of the levels
    levels = 8
    # "contour" mode: fill the regions between levels with colors (and show a color bar)
    filled = False
    # "contour" mode: write the value of each level on its lines, with this format ("{:g}", "{:.2f}" or "%.2f")
    label_levels = True
    label_format = "{:g}"
    # "contour" mode: mark the position of the samples with small dots
    show_points = False

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        # pylint: disable=too-many-arguments
        column_kwargs = super().update_render_kwargs_one_case(
            column_selection=column_selection, reference_group=reference_group, render_mode=render_mode,
            summary_df=summary_df, output_plot_dir=output_plot_dir, group_by=group_by,
            column_to_properties=column_to_properties, show_global=show_global, show_count=show_count,
            **column_kwargs)
        x_column, y_column, _ = column_selection
        if "global_x_label" not in column_kwargs:
            column_kwargs["global_x_label"] = _column_label(column_to_properties, x_column)
        if "global_y_label" not in column_kwargs:
            column_kwargs["global_y_label"] = _column_label(column_to_properties, y_column)
        # Groups without enough samples to draw have no plottable data
        column_kwargs["pds_by_group_name"] = {name: plds for name, plds in column_kwargs["pds_by_group_name"].items()
                                              if plds}
        if not column_kwargs["pds_by_group_name"]:
            raise ValueError(f"{self.__class__.__name__}: there is nothing to draw for {column_selection} "
                             f"({render_mode} mode): no group has enough finite samples with different (x, y) positions.")
        # The label and limits of the z column (the summary does not see the column properties)
        z_column = column_selection[2]
        z_properties = _column_properties(column_to_properties, z_column)
        z_min = self.z_min if self.z_min is not None else z_properties.plot_min
        z_max = self.z_max if self.z_max is not None else z_properties.plot_max
        for plds in column_kwargs["pds_by_group_name"].values():
            for pld in plds:
                pld.z_label = z_properties.label
                pld.vmin = z_min if z_min is not None else pld.vmin
                pld.vmax = z_max if z_max is not None else pld.vmax
                if isinstance(pld, draw.SurfaceData):
                    pld.z_min, pld.z_max = z_min, z_max
        for size in ("fig_width", "fig_height"):
            if size not in column_kwargs:
                column_kwargs[size] = getattr(self, size)
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, x_column, "x")
        _set_default_axis_limits(column_kwargs, summary_df, column_to_properties, y_column, "y")
        return column_kwargs

    def check_options(self) -> None:
        """Raise a ValueError if an option of the analyzer has an invalid value."""
        if self.kind not in draw.SurfaceData.valid_kinds:
            close = difflib.get_close_matches(str(self.kind), draw.SurfaceData.valid_kinds, n=1)
            raise ValueError(f"Invalid kind={self.kind!r}: it must be one of "
                             f"{', '.join(repr(k) for k in draw.SurfaceData.valid_kinds)}."
                             + (f" Did you mean {close[0]!r}?" if close else ""))
        levels = self.levels
        if isinstance(levels, numbers.Integral):
            valid = levels >= 1
        else:
            try:
                valid = len(levels) >= 1 and all(math.isfinite(float(level)) for level in levels)
            except (TypeError, ValueError):
                valid = False
        if not valid:
            raise ValueError(f"Invalid levels={levels!r}: it must be a positive number of levels or a non-empty "
                             f"list of z values.")

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> ScalarNumeric3DSummary:
        self.check_options()
        for column_selection in target_columns:
            if isinstance(column_selection, str) or len(column_selection) != 3:
                raise ValueError(f"{self.__class__.__name__} needs three columns (x, y, z) per plot, "
                                 f"got {column_selection!r}.")
            for column in column_selection:
                _check_target_column(column, full_df, target_columns)
                if not pd.api.types.is_numeric_dtype(full_df[column]):
                    raise ValueError(f"The column {column!r} is not numeric: {self.__class__.__name__} needs "
                                     f"numeric x, y and z columns.")
        return _new_summary(ScalarNumeric3DSummary, self, full_df, target_columns, reference_group, group_by,
                            include_all_group)


class ScalarNumeric3DSummary(ScalarNumeric2DSummary):
    """Compute the numerical summaries and the surfaces and contours of a :class:`ScalarNumeric3DAnalyzer`."""

    def compute_plottable_data_one_case(self, *args, **kwargs):
        """Set the plottable data of one group: a :class:`enb.analysis.draw.SurfaceData` ("surface" mode) or a
        :class:`enb.analysis.draw.ContourData` ("contour" mode). A group with too few samples to triangulate has none
        (and a warning says so)."""
        # pylint: disable=too-many-locals
        _self, group_label, row = args
        group_df = _self.label_to_df[group_label]
        x_column, y_column, z_column = kwargs["column_selection"]
        render_mode = kwargs["render_mode"]
        _check_render_mode(_self.analyzer, render_mode)
        analyzer = _self.analyzer
        # The label and the limits of the z column are completed by the analyzer, which knows its properties
        z_min, z_max = analyzer.z_min, analyzer.z_max
        data_min, data_max = _self.column_to_min_max[z_column]
        common = dict(
            x_values=group_df[x_column].values, y_values=group_df[y_column].values, z_values=group_df[z_column].values,
            z_label=clean_column_name(z_column), color_map=analyzer.color_map,
            vmin=z_min if z_min is not None else data_min, vmax=z_max if z_max is not None else data_max)
        if render_mode == "surface":
            alpha = analyzer.alpha if analyzer.alpha is not None else (0.9 if len(_self.label_to_df) == 1 else 0.55)
            pld = draw.SurfaceData(kind=analyzer.kind, elev=analyzer.elev, azim=analyzer.azim,
                                       z_min=z_min, z_max=z_max, alpha=alpha, **common)
        else:
            pld = draw.ContourData(levels=analyzer.levels, filled=analyzer.filled,
                                       label_levels=analyzer.label_levels, label_format=analyzer.label_format,
                                       show_points=analyzer.show_points, **common)
        needed = 1 if render_mode == "surface" and analyzer.kind == "scatter" else 3
        try:
            if len(pld.finite_points()[0]) < needed:
                raise ValueError(f"only {len(pld.finite_points()[0])} finite sample(s)")
            if needed == 3 and pld.grid() is None:
                pld.triangulation()
        except ValueError as ex:
            enb.logger.warn(f"{_self.analyzer.__class__.__name__}: nothing is drawn for the group {group_label!r} "
                            f"({render_mode} of {z_column!r} over {x_column!r} and {y_column!r}): {ex}")
            row[_column_name] = []
            return
        row[_column_name] = [pld]


@enb.config.aini.managed_attributes
class ScalarNumericJointAnalyzer(Analyzer):
    """Analyze scalar numeric data, providing joint (simultaneous)
    grouping by two categories. This is useful to produce tables
    of averages, e.g., for each corpus/task combination.
    """
    _ini_section = "enb.analysis.ScalarNumericJointAnalyzer"
    valid_render_modes = {"table"}
    _supports_facets = False
    selected_render_modes = set(valid_render_modes)
    # Show the global "All" row
    show_global_row = False
    # Show the global "All" column
    show_global_column = False
    # Show the reference group when one is selected?
    show_reference_group = False
    # Optionally highlight the best results in each row. Must be one of "low", "high" or None
    highlight_best_column = None
    # Optionally highlight the best results in each column. Must be one of "low", "high" or None
    highlight_best_row = None
    # Number format used for displaying cell data. Note that latex_decimal_count is not used in this class
    number_format = "{:.3f}"
    # Alignment ("left", "center", "right") of the data cells
    cell_alignment = "center"
    # Alignment ("left", "center", "right") of the column headers
    col_header_alignment = "center"
    # Alignment ("left", "center", "right") of the row headers
    row_header_alignment = "left"
    # Table width
    fig_width = None
    # Table height
    fig_height = None
    # "edges" parameter passed to plt.table
    # (substring of 'BRTL' or {'open', 'closed', 'horizontal', 'vertical'})
    edges = "closed"

    def plan(self, full_df: pd.DataFrame, target_columns: _Columns | None = None,
             selected_render_modes: str | Collection[str] | None = None, output_plot_dir: str | None = None,
             group_by: _GroupBy | None = None, reference_group: str | tuple | None = None,
             column_to_properties: _ColumnToProperties | None = None, show_global_row: bool | None = None,
             show_global_column: bool | None = None, show_count: bool | None = None,
             x_header_list: Sequence | None = None, y_header_list: Sequence | None = None,
             highlight_best_column: str | None = None, highlight_best_row: str | None = None,
             **render_kwargs) -> PlotRequest:
        """Wrapper for enb.analysis.analyzers.base.Analyzer.plan (get_df accepts the same parameters), adding support for the
        x_header_list and y_header_list parameters to control the row and column order.

        :param x_header_list: non-empty list of strings corresponding to the x categories (column headers).
          All strings in this list must exist as a category. However, not all categories need to
          be present in this list. If None, all headers are used in alphabetical order.
          Note that this applies to all elements of target_columns - please
          invoke this function multiple times if different headers (or ordering) are needed for
          different elements in target_columns.
        :param y_header_list: non-empty list of strings corresponding to the y categories (row headers).
          All strings in this list must exist as a category. However, not all categories need to
          be present in this list. If None, all headers are used in alphabetical order.
          Note that this applies to all elements of target_columns - please
          invoke this function multiple times if different headers (or ordering) are needed for
          different elements in target_columns.
        :param highlight_best_column: Optionally highlight the best results in each row.
          Must be one of "low", "high" or None.
        :param highlight_best_row:  Optionally highlight the best results in each column.
          Must be one of "low", "high" or None
        :param show_global_row: if True, or if None and self.show_global is True, an extra row is
          added to the analysis, corresponding to not splitting the data into the y categories
          (i.e., considering the average for all possible y categories). Note that if y_header_list is selected,
          averages are considered only for those categories.
        :param show_global_column: like show_global_row, but adds a new column corresponding to not splitting
          into x categories. Note that if x_header_list is selected, averages are considered only for those categories.
        """
        show_global_row = self.show_global_row if show_global_row is None else show_global_row
        show_global_column = self.show_global_column if show_global_column is None \
            else show_global_column
        highlight_best_column = self.highlight_best_column if highlight_best_column is None \
            else highlight_best_column
        highlight_best_row = self.highlight_best_row if highlight_best_row is None \
            else highlight_best_row
        if highlight_best_column is not None and str(highlight_best_column).lower() not in (
                "low", "high"):
            raise ValueError(
                f"Invalid {highlight_best_column=}. Must be one of {('low', 'high', None)}")
        if highlight_best_row is not None and str(highlight_best_row).lower() not in (
                "low", "high"):
            raise ValueError(
                f"Invalid {highlight_best_row=}. Must be one of {('low', 'high', None)}")

        if "show_global" in render_kwargs:
            enb.logger.warn(f"Warning: `show_global` is ignored in {self.__class__.__name__}; "
                            f"use `show_global_row` and/or `show_global_column` instead.")

        render_kwargs = dict(render_kwargs)
        render_kwargs["x_header_list"] = x_header_list
        render_kwargs["y_header_list"] = y_header_list
        render_kwargs["highlight_best_column"] = highlight_best_column
        render_kwargs["highlight_best_row"] = highlight_best_row
        render_kwargs["show_global_row"] = show_global_row
        render_kwargs["show_global_column"] = show_global_column
        return super().plan(full_df=full_df, target_columns=target_columns,
                            selected_render_modes=selected_render_modes,
                            output_plot_dir=output_plot_dir,
                            group_by=group_by,
                            reference_group=reference_group,
                            column_to_properties=column_to_properties,
                            show_count=show_count,
                            **render_kwargs)

    def get_df(self, full_df: pd.DataFrame, target_columns: _Columns,
               selected_render_modes: str | Collection[str] | None = None, output_plot_dir: str | None = None,
               group_by: _GroupBy | None = None, reference_group: str | tuple | None = None,
               column_to_properties: _ColumnToProperties | None = None, show_global_row: bool | None = None,
               show_global_column: bool | None = None, show_count: bool | None = None,
               x_header_list: Sequence | None = None, y_header_list: Sequence | None = None,
               highlight_best_column: str | None = None, highlight_best_row: str | None = None,
               **render_kwargs) -> pd.DataFrame:
        """Analyze and render a table (:meth:`plan` followed by the rendering of that single request; the
        parameters are those of :meth:`plan`).

        :return: a |DataFrame| instance with analysis results
        """
        # pylint: disable=too-many-arguments,arguments-differ
        return self._render_now(self.plan(
            full_df=full_df, target_columns=target_columns, selected_render_modes=selected_render_modes,
            output_plot_dir=output_plot_dir, group_by=group_by, reference_group=reference_group,
            column_to_properties=column_to_properties,
            show_global_row=show_global_row, show_global_column=show_global_column, show_count=show_count,
            x_header_list=x_header_list, y_header_list=y_header_list,
            highlight_best_column=highlight_best_column, highlight_best_row=highlight_best_row,
            **render_kwargs))

    def update_render_kwargs_one_case(
            self, column_selection: str | Sequence, reference_group: str | tuple | None, render_mode: str,
            summary_df: pd.DataFrame, output_plot_dir: str | None,
            group_by: _GroupBy | None, column_to_properties: _ColumnToProperties | None,
            show_global: bool | None, show_count: bool | None,
            **column_kwargs) -> dict[str, Any]:
        # Update common rendering kwargs
        column_kwargs = super().update_render_kwargs_one_case(
            column_selection=column_selection, reference_group=reference_group,
            render_mode=render_mode,
            summary_df=summary_df, output_plot_dir=output_plot_dir,
            group_by=group_by, column_to_properties=column_to_properties,
            show_global=None, show_count=show_count,
            **column_kwargs)

        if "global_x_label" not in column_kwargs:
            column_kwargs["global_x_label"] = None
        if "global_y_label" not in column_kwargs:
            column_kwargs["global_y_label"] = None

        for size in ("fig_width", "fig_height"):
            if column_kwargs.get(size) is None:
                column_kwargs[size] = getattr(self, size)

        for group_name, pds in column_kwargs["pds_by_group_name"].items():
            table = [pd for pd in pds if isinstance(pd, enb.analysis.draw.Table)]
            assert len(table) == 1
            table = table[0]

        if column_kwargs["fig_height"] is None:
            column_kwargs["fig_height"] = 0
            column_kwargs["fig_height"] += \
                0.3 * len(table.y_values) * len(column_kwargs["pds_by_group_name"]) \
                + 0.15 * len(column_kwargs["pds_by_group_name"])
        if column_kwargs["fig_width"] is None:
            column_kwargs["fig_width"] = 0.2 * (len(table.x_values) + 1)
            column_kwargs["fig_width"] += 0.25 * max(
                sum(len(cell) for cell in row) for row in table.cell_text)

        # These parameters should not be passed to enb.analysis.render
        del column_kwargs["x_header_list"]
        del column_kwargs["y_header_list"]
        del column_kwargs["highlight_best_row"]
        del column_kwargs["highlight_best_column"]
        del column_kwargs["show_global_column"]
        del column_kwargs["show_global_row"]

        return column_kwargs

    def build_summary_atable(self, full_df: pd.DataFrame, target_columns: _Columns, reference_group: str | tuple | None,
                             group_by: _GroupBy | None, include_all_group: bool | None,
                             **render_kwargs) -> ScalarNumericJointSummary:

        return ScalarNumericJointSummary(analyzer=self, full_df=full_df,
                                         target_columns=target_columns,
                                         reference_group=reference_group,
                                         group_by=group_by,
                                         show_global_row=render_kwargs["show_global_row"],
                                         show_global_column=render_kwargs["show_global_column"],
                                         x_header_list=render_kwargs["x_header_list"],
                                         y_header_list=render_kwargs["y_header_list"],
                                         highlight_best_row=render_kwargs["highlight_best_row"],
                                         highlight_best_column=render_kwargs[
                                             "highlight_best_column"])

    def save_analysis_tables(self, group_by: _GroupBy | None, reference_group: str | tuple | None,
                             selected_render_modes: str | Collection[str] | None, summary_df: pd.DataFrame,
                             summary_table: AnalyzerSummary, target_columns: _Columns,
                             column_to_properties: _ColumnToProperties | None, **render_kwargs) -> None:
        """
        Store the joint analysis results in CSV and latex formats.

        If enb.config.options.analysis_dir is None or empty, no analysis is
        performed.
        """
        # pylint: disable=too-many-arguments
        if options.analysis_dir:
            # Generate the base output path
            analysis_output_path = _analysis_csv_path(
                self, target_columns, group_by, reference_group, _render_mode_str(selected_render_modes))
            enb.logger.debug(
                f"Saving analysis results to {analysis_output_path}")
            os.makedirs(os.path.dirname(analysis_output_path), exist_ok=True)

            assert set(selected_render_modes) == {"table"}, \
                f"Only the table render mode is currently supported by {self.__class__.__name__}"

            # Generate CSV tables
            with open(analysis_output_path, "w") as csv_file:
                for x_column, y_column, data_column in target_columns:

                    x_column_name = _column_label(column_to_properties, x_column, str, KeyError)
                    y_column_name = _column_label(column_to_properties, y_column, str, KeyError)
                    data_column_name = _column_label(column_to_properties, data_column, str, KeyError)

                    csv_file.write(
                        f"\n\n# Column selection: "
                        f"{repr(x_column_name)} {repr(y_column_name)} {repr(data_column_name)}\n")

                    for stat in ["avg", "count", "min", "max", "std", "median"]:
                        csv_file.write(f"\n## Statistic: {stat}\n")

                        for _, group_df in summary_df.iterrows():
                            summary_dict = group_df[f"{x_column}_{y_column}_{data_column}_{stat}"]

                            group_label = repr(str(group_df["group_label"]))
                            csv_file.write(f"### Group: {group_label}\n")

                            x_categories, y_categories = self.get_filtered_x_y_categories(
                                x_categories=summary_table.category_to_values[x_column],
                                y_categories=summary_table.category_to_values[y_column],
                                reference_group=summary_table.reference_group)

                            if summary_table.show_global_row and len(y_categories) > 1:
                                y_categories.append(None)
                            if summary_table.show_global_column and len(x_categories) > 1:
                                x_categories.append(None)

                            csv_file.write("," + ",".join(
                                str(x or self.global_group_name) for x in x_categories) + "\n")
                            number_format = self.number_format if stat != "count" else "{:d}"
                            for y_category in y_categories:
                                csv_file.write(str(y_category or self.global_group_name))
                                for x_category in x_categories:
                                    try:
                                        csv_file.write("," + number_format.format(
                                            summary_dict[(x_category, y_category)]))
                                    except KeyError:
                                        csv_file.write(",")
                                csv_file.write("\n")
                            if summary_table.include_all_group and len(y_categories) > 1:
                                csv_file.write(self.global_group_name)
                                for x_category in x_categories:
                                    try:
                                        csv_file.write("," + number_format.format(
                                            summary_dict[(x_category, None)]))
                                    except KeyError:
                                        csv_file.write(",")
                                csv_file.write("\n")

            # Generate latex tables
            with (open(analysis_output_path[:-4] + ".tex", "w") as latex_file):
                for x_column, y_column, data_column in target_columns:
                    x_column_name = _column_label(column_to_properties, x_column, str, KeyError)
                    y_column_name = _column_label(column_to_properties, y_column, str, KeyError)

                    column_header_count = len(summary_table.category_to_values[x_column])
                    if summary_table.show_global_column and len(x_categories) > 1:
                        column_header_count += 1
                    longest_row_header = max(
                        len(str(y)) for y in summary_table.category_to_values[y_column])
                    if summary_table.include_all_group and len(
                            summary_table.category_to_values[y_column]) > 1:
                        longest_row_header = max(len(self.global_group_name), longest_row_header)
                    longest_row_header += len(r"\textbf{}")

                    latex_file.write(f"\n\n% Column selection: "
                                     f"{repr(x_column_name)} {repr(y_column_name)} {repr(data_column)}\n")
                    for stat in ["avg", "count", "min", "max", "std", "median"]:
                        latex_file.write(f"\n% Statistic: {enb._misc.escape_latex(stat)}\n")
                        latex_file.write(
                            r"\begin{tabular}{l" + "c" * column_header_count + r"}" + "\n")
                        latex_file.write(r"\toprule" + "\n")

                        for _, group_df in summary_df.iterrows():
                            x_categories, y_categories = self.get_filtered_x_y_categories(
                                x_categories=summary_table.category_to_values[x_column],
                                y_categories=summary_table.category_to_values[y_column],
                                reference_group=summary_table.reference_group)

                            summary_dict = group_df[f"{x_column}_{y_column}_{data_column}_{stat}"]
                            number_format = self.number_format if stat != "count" else "{:d}"
                            longest_cell_length = max(
                                max(len(number_format.format(val)) for val in
                                    summary_dict.values()) if summary_dict else 0,
                                (max(len(str(x)) for x in x_categories)) if x_categories else 0) + len(r"\textbf{}")
                            row_header_format = f"{{:{longest_row_header}s}}"
                            cell_format = f"{{:{longest_cell_length}s}}"

                            # Write group separator if there is more than one group
                            if len(summary_df) > 1:
                                group_label = str(group_df["group_label"])
                                latex_file.write("\\midrule\n")
                                latex_file.write(f"\\multicolumn{{{column_header_count + 1}}}{{c}}"
                                                 f"{{{enb._misc.escape_latex(group_label)}}} \\\\\n")
                                latex_file.write("\\midrule\n")

                            if summary_table.show_global_row and len(y_categories) > 1:
                                y_categories.append(None)
                            if summary_table.show_global_column and len(x_categories) > 1:
                                x_categories.append(None)

                            # Write the (sub) table headers
                            latex_file.write(
                                " " * longest_row_header + " & "
                                + " & ".join(cell_format.format(
                                    r"\textbf{" + str(x or self.global_group_name) + r"}")
                                             for x in x_categories)
                                + " \\\\\n")
                            latex_file.write("\\midrule\n")

                            # Write data rows
                            for y_category in y_categories:
                                latex_file.write(row_header_format.format(
                                    f"\\textbf{{{enb._misc.escape_latex(str(y_category or self.global_group_name))}}}"))
                                for x_category in x_categories:
                                    highlight = self.should_highlight_cell(
                                        summary_dict=summary_dict, summary_table=summary_table,
                                        x_categories=x_categories, x_category=x_category,
                                        y_categories=y_categories, y_category=y_category)
                                    try:
                                        latex_file.write(
                                            " & " + cell_format.format(
                                                ("\\textbf{" if highlight else "")
                                                + number_format.format(
                                                    summary_dict[(x_category, y_category)])
                                                + ("}" if highlight else "")))
                                    except KeyError:
                                        latex_file.write(" & " + " " * longest_cell_length)
                                latex_file.write(" \\\\\n")
                            if summary_table.show_global_row and len(y_categories) > 1:
                                latex_file.write("\\midrule\n")
                                latex_file.write(row_header_format.format(
                                    f"\\textbf{{{self.global_group_name}}}"))
                                for x_category in x_categories:
                                    highlight = self.should_highlight_cell(
                                        summary_dict=summary_dict, summary_table=summary_table,
                                        x_categories=x_categories, x_category=x_category,
                                        y_categories=y_categories, y_category=None)
                                    try:
                                        latex_file.write(
                                            " & " + cell_format.format(
                                                ("\\textbf{" if highlight else "")
                                                + number_format.format(
                                                    summary_dict[(x_category, None)])
                                                + ("}" if highlight else "")))
                                    except KeyError:
                                        latex_file.write(" & " + " " * longest_cell_length)
                                latex_file.write(" \\\\\n")
                            latex_file.write(r"\bottomrule" + "\n")
                            latex_file.write(r"\end{tabular}" + "\n")

    def should_highlight_cell(self, summary_dict: Mapping, summary_table: ScalarNumericJointSummary,
                              x_categories: Sequence, x_category: object, y_categories: Sequence,
                              y_category: object) -> bool:
        highlight = False
        if (x_category, y_category) not in summary_dict:
            return False  # an empty cell (no data for that combination) is never highlighted

        if summary_table.highlight_best_row:
            if summary_table.highlight_best_row.lower() == "low":
                best_value = min(summary_dict[(x_category, y)]
                                 for y in y_categories
                                 if (x_category, y) in summary_dict)
            else:
                assert summary_table.highlight_best_row.lower() == "high"
                best_value = max(summary_dict[(x_category, y)]
                                 for y in y_categories
                                 if (x_category, y) in summary_dict)
            highlight = highlight or summary_dict[(x_category, y_category)] == best_value
        if summary_table.highlight_best_column:
            if summary_table.highlight_best_column.lower() == "low":
                best_value = min(summary_dict[(x, y_category)]
                                 for x in x_categories
                                 if (x, y_category) in summary_dict)
            else:
                assert summary_table.highlight_best_column.lower() == "high"
                best_value = max(summary_dict[(x, y_category)]
                                 for x in x_categories
                                 if (x, y_category) in summary_dict)
            highlight = highlight or summary_dict[(x_category, y_category)] == best_value

        return highlight

    def get_filtered_x_y_categories(self, x_categories: Iterable, y_categories: Iterable,
                                    reference_group: str | tuple | None) -> tuple[list, list]:
        """Take the list of x and y category values and filter out the reference group if show_reference_group
        is False.
        """
        if reference_group and not self.show_reference_group:
            if reference_group in x_categories and reference_group in y_categories:
                enb.logger.warn(f"Reference group {reference_group} is present "
                                f"both in the row and the column headers. "
                                f"It will only be considered as a reference column and not "
                                f"as a reference row.")
            if reference_group in x_categories:
                x_categories = [c for c in x_categories if c != reference_group]
            elif reference_group in y_categories:
                y_categories = [c for c in y_categories if c != reference_group]
            else:
                enb.logger.warn(f"Warning: trying to remove {reference_group=} from "
                                f"{x_categories=} and {y_categories=}, but it was not found in "
                                f"either")

        return list(x_categories), list(y_categories)


class ScalarNumericJointSummary(ScalarNumericSummary):
    """Summary tables for the ScalarNumericJoinAnalyzer class.
    """

    def __init__(self, analyzer: Analyzer, full_df: pd.DataFrame, target_columns: _Columns,
                 reference_group: str | tuple | None, group_by: _GroupBy | None, show_global_row: bool | None,
                 show_global_column: bool | None, x_header_list: Sequence | None, y_header_list: Sequence | None,
                 highlight_best_row: str | None, highlight_best_column: str | None) -> None:
        """
        Identical to :meth:`enb.analysis.analyzers.base.ScalarNumericSummary.__init__`, but calculates
        the scalar numeric description for each x-category/y-category combination (instead of for all samples,
        like ScalarNumericSummary does).
        It also allows defining the column and row order with x_header_list, y_header_list.

        The following parameters differ from :meth:`enb.analysis.analyzers.base.ScalarNumericSummary.__init__`:

        :param reference_group: if not None, it must be either an x-category value (column header)
          or a y-category value (row header). If present, the data columns are subtracted the averages
          of the entries of the selected category so that that column (if an x-category value is selected)
          or that row (if a y-category value is selected) is all zeros, and all other entries are relative
          to the selected category.
        :param x_header_list: non-empty list of strings corresponding to the x categories (column headers).
          All strings in this list must exist as a category. However, not all categories need to
          be present in this list. If None, all headers are used in alphabetical order.
        :param y_header_list: non-empty list of strings corresponding to the y categories (row headers).
          All strings in this list must exist as a category. However, not all categories need to
          be present in this list. If None, all headers are used in alphabetical order.
        :param highlight_best_row: if not None, it must be "low" or "hight", which determines how the best
          element in each column is selected, and highlighted.
        :param highlight_best_column: if not None, it must be "low" or "hight", which determines how the best
          element in each row is selected, and highlighted.
        :param show_global_row: if True, an "All" row is added with the average of all rows (assuming at least
          two rows are present)
        :param show_global_column: if True, an "All" row is added with the average of all columns (assuming at least
          two columns are present)
        """
        AnalyzerSummary.__init__(
            self=self,
            analyzer=analyzer, full_df=full_df, target_columns=target_columns,
            reference_group=reference_group, group_by=group_by,
            include_all_group=None)
        self.show_global_row = show_global_row
        self.show_global_column = show_global_column
        self.highlight_best_row = highlight_best_row
        self.highlight_best_column = highlight_best_column
        self.x_header_list = [str(x) for x in x_header_list] if x_header_list else x_header_list
        self.y_header_list = [str(y) for y in y_header_list] if y_header_list else y_header_list

        self.category_to_values = {}
        for x_column, y_column, data_column in target_columns:
            # Store the list of unique categories (unique values in the x and y columns)
            self.category_to_values[x_column] = sorted(
                (str(o) for o in self.reference_df[x_column].unique()),
                key=lambda o: str.casefold(str(o))) \
                if x_column not in self.category_to_values else self.category_to_values[x_column]
            self.category_to_values[y_column] = sorted(
                (str(o) for o in self.reference_df[y_column].unique()),
                key=lambda o: str.casefold(str(o))) \
                if y_column not in self.category_to_values else self.category_to_values[y_column]

            # Categories can be sorted y lists are manually passed to this analyzer's get_df method
            for header_list, column_name, label in (
                    (x_header_list, x_column, "x"), (y_header_list, y_column, "y")):
                if header_list is not None:
                    if not header_list:
                        raise ValueError(
                            f"Invalid empty {label}_header_list for {self.__class__.__name__}. "
                            f"It must contain at least one element.")
                    for header in header_list:
                        if header not in self.category_to_values[column_name]:
                            raise ValueError(
                                f"Invalid element {repr(header)} in {label}_header_list={header_list} "
                                f"for {self.__class__.__name__}. "
                                f"In this call, it must contain one or more of "
                                f"{self.category_to_values[column_name]}.")
                    self.category_to_values[column_name] = list(header_list)

            # Add the column functions for computing scalar numeric statistics for each (x,y,data) combination
            self.add_joint_scalar_description_columns(
                x_column=x_column, y_column=y_column, data_column=data_column)

        # Plot data elements are computed after all other columns so that they can use the results
        self.move_render_columns_back()

    def add_joint_scalar_description_columns(self, x_column: str, y_column: str, data_column: str) -> None:
        """Add column_functions to this summary table that generate the scalar data
        description of data_column grouped by (x_column, y_column).
        """
        for descriptor in ["min", "max", "avg", "std", "median", "count"]:
            self.add_column_function(
                self,
                fun=functools.partial(self.set_joint_scalar_description,
                                      x_column=x_column, y_column=y_column,
                                      data_column=data_column),
                column_properties=enb.tables.table.ColumnProperties(
                    name=f"{x_column}_{y_column}_{data_column}_{descriptor}",
                    label=f"{data_column} by {x_column} and {y_column}: {descriptor}",
                    has_dict_values=True))

    def set_joint_scalar_description(self, *args, **kwargs):
        """Set the joint scalar description of a row's column.
        For each descriptor (e.g., min or std), a dictionary is stored indexed by
        the group's (x_column,y_column) categories.
        """
        _self, group_label, row = args
        x_column, y_column, data_column = (
            kwargs[c] for c in ("x_column", "y_column", "data_column"))

        row[f"{x_column}_{y_column}_{data_column}_min"] = dict()
        row[f"{x_column}_{y_column}_{data_column}_max"] = dict()
        row[f"{x_column}_{y_column}_{data_column}_avg"] = dict()
        row[f"{x_column}_{y_column}_{data_column}_std"] = dict()
        row[f"{x_column}_{y_column}_{data_column}_median"] = dict()
        row[f"{x_column}_{y_column}_{data_column}_count"] = dict()

        full_df = _self.label_to_df[group_label]
        full_df = full_df[full_df[data_column].notna()
                          & ~full_df[data_column].isin([np.inf, -np.inf])].copy()

        # If a reference group is defined, subtract its average
        if _self.reference_group is not None:
            if _self.reference_group in self.category_to_values[x_column]:
                for y_category in self.category_to_values[y_column]:
                    reference_average = full_df[
                        (full_df[y_column] == y_category)
                        & (full_df[x_column] == _self.reference_group)][data_column].mean()
                    full_df.loc[full_df[y_column] == y_category, data_column] -= reference_average
            elif _self.reference_group in self.category_to_values[y_column]:
                for x_category in self.category_to_values[x_column]:
                    reference_average = full_df[
                        (full_df[x_column] == x_category)
                        & (full_df[y_column] == _self.reference_group)][data_column].mean()
                    full_df.loc[full_df[x_column] == x_category, data_column] -= reference_average

        # Add the (x,y) cell values
        for (x_category, y_category), split_df in full_df.groupby([x_column, y_column]):
            if _self.x_header_list and str(x_category) not in _self.x_header_list:
                continue
            if _self.y_header_list and str(y_category) not in _self.y_header_list:
                continue
            for stat, value in _self.numeric_series_to_stat_dict(split_df[data_column]).items():
                row[f"{x_column}_{y_column}_{data_column}_{stat}"][
                    (str(x_category), str(y_category))] = value

        # Add the "All" row
        if _self.show_global_row:
            # If a list of y categories is specified, only those are used for the global row "All"
            if _self.y_header_list:
                global_df = full_df[full_df[y_column].apply(str).isin(_self.y_header_list)]
            else:
                global_df = full_df

            for x_category, split_df in global_df.groupby(x_column):
                for stat, value in _self.numeric_series_to_stat_dict(split_df[data_column]).items():
                    row[f"{x_column}_{y_column}_{data_column}_{stat}"][
                        (str(x_category), None)] = value

        # Add the "All" column
        if _self.show_global_column:
            # If a list of x categories is specified, only those are used for the global column "All"
            if _self.x_header_list:
                global_df = full_df[full_df[x_column].apply(str).isin(_self.x_header_list)]
            else:
                global_df = full_df

            for y_category, split_df in global_df.groupby(y_column):
                for stat, value in _self.numeric_series_to_stat_dict(split_df[data_column]).items():
                    row[f"{x_column}_{y_column}_{data_column}_{stat}"][(None, y_category)] = value

        # Add the "All"x"All" cell
        if _self.show_global_row and _self.show_global_column:
            for stat, value in _self.numeric_series_to_stat_dict(full_df[data_column]).items():
                row[f"{x_column}_{y_column}_{data_column}_{stat}"][(None, None)] = value

    def compute_plottable_data_one_case(self, *args, **kwargs):
        _self, group_label, row = args  # pylint: disable=unused-variable
        x_column, y_column, data_column = kwargs["column_selection"]

        assert kwargs["render_mode"] == "table", (f"Only the 'table' render mode is currently "
                                                  f"supported by {_self.analyzer.__class__.__name__}")

        x_categories, y_categories = _self.analyzer.get_filtered_x_y_categories(
            _self.category_to_values[x_column],
            _self.category_to_values[y_column],
            _self.reference_group)

        avg_dict = row[f"{x_column}_{y_column}_{data_column}_avg"]
        cell_text = [[_self.analyzer.number_format.format(avg_dict[(x_category, y_category)])
                      if (str(x_category), str(y_category)) in avg_dict else ""
                      for x_category in x_categories]
                     for y_category in y_categories]

        if _self.show_global_row and len(y_categories) > 1:
            # show_global option
            y_categories.append(_self.analyzer.global_group_name)
            cell_text.append([_self.analyzer.number_format.format(avg_dict[(x_category, None)])
                              if (x_category, None) in avg_dict else ""  # no data in that column at all
                              for x_category in x_categories])

        if _self.show_global_column and len(x_categories) > 1:
            x_categories.append(_self.analyzer.global_group_name)
            if _self.show_global_row and len(y_categories) > 1:
                y_cat_iterable = y_categories[:-1] + [None]
            else:
                y_cat_iterable = y_categories
            cell_text = [row + [_self.analyzer.number_format.format(avg_dict[(None, y_category)])
                                if (None, y_category) in avg_dict else ""]  # no data in that row at all
                         for row, y_category in zip(cell_text, y_cat_iterable)]

        return [enb.analysis.draw.Table(x_values=x_categories, y_values=y_categories,
                                   cell_text=cell_text, x_label=x_column, y_label=y_column,
                                   cell_alignment=_self.analyzer.cell_alignment,
                                   col_header_aligment=_self.analyzer.col_header_alignment,
                                   row_header_alignment=_self.analyzer.row_header_alignment,
                                   edges=_self.analyzer.edges,
                                   highlight_best_row=_self.highlight_best_row,
                                   highlight_best_column=_self.highlight_best_column)]

    def apply_reference_bias(self) -> None:
        """If applicable, group reference bias is applied when computing the joint scalar descriptions.
        """
        pass


class HistogramKeyBinner:
    """Helper class to transform numeric-to-numeric dicts into other dicts
    binning keys like an histogram.
    """

    def __init__(self, min_value: float, max_value: float, bin_count: int, normalize: bool = False) -> None:
        """
        :param min_value: minimum expected key value
        :param max_value: maximum expected key value
        :param bin_count: number of bins in the histogram
        :param normalize: if True, the relative frequencies are computed,
          instead of the absolute frequences
        """
        # pylint: disable=too-many-locals
        self.min_value = min_value
        self.max_value = max_value
        self.bin_count = bin_count
        assert self.bin_count > 0
        self.bin_width = max(1e-10, (max_value - min_value) / self.bin_count)
        self.intervals = [
            (min_value, min(min_value + self.bin_width, max_value))
            for min_value in
            np.linspace(min_value, max(min_value, max_value - self.bin_width),
                        self.bin_count, endpoint=True)]

        # Define the [a,b), ..., [y,z] binned keys (used by default for
        # plotting)
        self.binned_keys = []
        for i, interval in enumerate(self.intervals):
            interval_str = "["
            interval_str += ",".join(
                f"{v:.2f}" if int(v) != v else str(v) for v in interval)
            interval_str += ")" if i < len(self.intervals) - 1 else "]"
            self.binned_keys.append(interval_str)
        self.normalize = normalize

    def __call__(self, input_dict: Mapping[float, float]) -> dict[str, float]:
        """When an instance of this class is called, it takes an input
        dictionary with numeric keys and values (e.g., something like {x:f(x)
        for x in x_values}). The specified range of key values is split into
        a given number of bins (intervals), and a dictionary is returned,
        with keys being those intervals and the values being the sum of all
        elements in the input dict with keys inside that bin.
        """
        index_to_sum = [0] * len(self.binned_keys)
        total_sum = 0
        ignored_sum = 0
        for k, v in input_dict.items():
            bin_index = math.floor((k - self.min_value) / self.bin_width)
            if bin_index < 0:
                ignored_sum += v
            else:
                try:
                    index_to_sum[bin_index] += v
                except IndexError:
                    if k == self.max_value:
                        index_to_sum[-1] += v
                    else:
                        ignored_sum += v
            total_sum += v

        if ignored_sum > 0 and enb.logger.level_active(enb.logger.level_debug.name):
            enb._console.log.warn(
                f"{self.__class__.__name__} is ignorning "
                f"{100 * ignored_sum / total_sum:.6f}% "
                f"of the values, which lie outside "
                f"{self.min_value, self.max_value}. "
                f"This is likely OK if you specified x_min or x_max manually.")

        output_dict = collections.OrderedDict()
        for i, k in enumerate(self.binned_keys):
            output_dict[k] = index_to_sum[i] / (
                total_sum if self.normalize else 1)

        return output_dict

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}" \
               f"({','.join(f'{k}={v}' for k, v in self.__dict__.items())})"


def columnname_to_labels(column_name: str) -> tuple[str, str | None]:
    """Guess x_label and y_label from a name column. If _to_ is found once in
    the string, x_label will be obtained from the text to the left,
    and y_label from the text to the right. Otherwise, x_label is set using
    the complete column_name string, and y_label is None
    """
    parts = column_name.split("_to_")
    if len(parts) == 2:
        x_label, y_label = clean_column_name(parts[0]), clean_column_name(
            parts[1])
    else:
        x_label, y_label = clean_column_name(column_name), None
    return x_label, y_label
