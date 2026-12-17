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
import natsort
import numpy as np
import pandas as pd
import enb.tables.table
from enb.tables import clean_column_name
from enb.analysis import draw
from enb.config import options
from enb.experiments import TaskFamily
from enb.analysis.analyzers._weights import check_keys, parse_weighting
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
    _ColumnToProperties: TypeAlias = MutableMapping[str, enb.tables.ColumnProperties]


def _rows_by_group(summaries: Sequence[pd.DataFrame]) -> dict[str, int]:
    """Group -> rows of the group in all the panels, from the summaries of the panels."""
    counts: dict[str, int] = {}
    for summary in summaries:
        if "group_label" in summary.columns and "group_size" in summary.columns:
            for name, size in summary[["group_label", "group_size"]].drop_duplicates("group_label").itertuples(
                    index=False):
                counts[name] = counts.get(name, 0) + int(size)
    return counts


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


def render_all(analyzers: Iterable[Analyzer | tuple[Analyzer, list[PlotRequest]]],
               strict: bool = False, extra_jobs: Iterable[PlotJob] = (),
               extra_failures: Iterable[tuple[str, str]] = ()) -> list[list[pd.DataFrame]]:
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
      raises :class:`enb.analysis.PlotBatchError` after the batch. If False (default), failures are
      collected and one :class:`PlotBatchError` is raised at the end, after everything else was produced.
    :param extra_jobs: figures already prepared, drawn in the same batch.
    :param extra_failures: (label, message) of what failed while preparing them, reported with the other failures.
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
    if enb.tables._failures.skip_outputs():  # some rows failed: no plots, tables nor summaries
        return [[] for _ in work]
    flat = [(analyzer, request) for analyzer, requests in work for request in requests]

    failures = list(extra_failures)
    main_jobs = list(extra_jobs)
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
class Analyzer(enb.tables.Table):
    """Base class for all enb analyzers.

    A |DataFrame| instance with analysis results can be obtained by calling
    get_df. In addition, if render_plots is used in that function, one or
    more figures will be produced. What plots are generated (if any) is based
    on the values of the self.selected_render_modes list, which must contain
    only elements in self.valid_render_modes.

    Data analysis is done through a surrogate
    :class:`enb.analysis.AnalyzerSummary` subclass, which is used to obtain
    the returned analysis results. Subclasses of
    :class:`enb.analysis.Analyzer` then perform any requested plotting.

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
    show_grid = None  # None: no grid, unless the style has one (see enb.analysis.draw.STYLES_WITH_GRID)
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
    # Whether the `splits` option (more axes on the sides of the plot) is available
    _supports_splits = True
    # An enb.analysis._plotjob.Declared if enb.analysis.Analysis uses this instance for one of its plots
    _declared = None
    # Whether the `weight_by` and `weight_mode` options (statistics in which every group weighs the same) are available
    _supports_weights = False
    # The _weights.WeightSpec of the request that is being reduced, or None if every row weighs the same
    _weights = None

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
        Call :meth:`render` (or :func:`enb.analysis.render_all`, to include other analyzers)
        to compute all queued requests and draw their figures in parallel. The parameters are those of
        :meth:`get_df`, which is equivalent to ``plan`` followed by ``render`` for a single request.

        The request keeps a reference to `full_df` (not a copy) until it is rendered: do not modify the
        dataframe in between. Analyzer attributes (e.g., ``show_grid``) are read when the request is
        rendered, not when it is planned.

        :param plot_config: optional :class:`enb.analysis.PlotConfig` with the drawing and output options of the
          figures of this request. Only the fields that differ from the PlotConfig defaults are used, and
          keyword arguments in render_kwargs take precedence over them.
        :param output_analysis_dir: path of the directory where the analysis tables (csv, tex) of this request are
          saved, as `output_plot_dir` does for the figures. If None, `enb.config.options.analysis_dir` is used;
          if it is an empty string, no tables are saved.
        :return: a :class:`enb.analysis.PlotRequest`. After the analysis, its `summary_df` attribute holds the
          returned dataframe, and `jobs` and `results` the figures drawn.
        """
        # pylint: disable=too-many-arguments
        # Table get_df is not called here, the flag is changed to avoid incorrect warning messages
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
        :class:`enb.analysis.PlotBatchError` summarizing the failures is raised at the end.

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
        :func:`enb.analysis.render_all`) to draw several figures in parallel.

        Rendering is performed for all modes contained
        self.selected_render_modes, which must be in self.valid_render_modes.
        You can pass additional parameters for rendering in render_kwargs,
        which will in turn be sent to enb.analysis.draw.render_plds_by_group.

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
          entries. Table instances provide it in the
          :attr:`column_to_properties` attribute, :class:`Experiment` instances
          can also use the :attr:`joined_column_to_properties` attribute to
          obtain both the dataset and experiment's columns.
        :param show_global: if True, a group containing all elements is also
          included in the analysis. If None, self.show_count is used.
        :param show_count: if True or False, it determines whether the number
          of elements in each group is shown next to its name. If None,
          self.show_count is used.
        :param render_kwargs: additional parameters for rendering in render_kwargs,
          which will in turn be sent to enb.analysis.draw.render_plds_by_group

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
        if enb.tables._failures.skip_outputs():  # some rows failed: no plots, tables nor summaries
            return pd.DataFrame()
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
                      f"Please call its render() method, or enb.analysis.render_all, after plan()."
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
            request.target_columns = _numeric_columns(full_df)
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
                request.column_to_properties[column] = enb.tables.ColumnProperties(clean_column_name(column))
        self._group_levels_as_facets(request)
        self._check_facets(request)
        self._check_splits(request)
        self._check_weights(request)

    def _check_weights(self, request: PlotRequest) -> None:
        """Check the `weight_by` and `weight_mode` options of the request (see :mod:`enb.analysis.analyzers._weights`).
        Raise a ValueError if they are wrong, or if the analyzer cannot weigh its statistics that way: it is refused
        instead of being ignored, so that a figure never mixes both rules."""
        spec = parse_weighting(request.render_kwargs.get("weight_by"), request.render_kwargs.get("weight_mode"))
        if spec is None:
            return
        name = self.__class__.__name__
        if not self._supports_weights:
            raise ValueError(f"{name} does not support weight_by (statistics in which every group weighs the same) "
                             f"yet: it is available for ScalarNumericAnalyzer and ScalarNumericJointAnalyzer.")
        if spec.column not in request.full_df.columns:
            close = difflib.get_close_matches(spec.column, [str(c) for c in request.full_df.columns], n=3)
            raise ValueError(f"weight_by={spec.column!r} is not a column of the dataframe."
                             + (f" Did you mean {' or '.join(repr(c) for c in close)}?" if close else ""))
        check_keys(request.full_df[spec.column], spec.column)
        modes = request.selected_render_modes
        modes = {modes} if isinstance(modes, str) else set(self.selected_render_modes if modes is None else modes)
        refused = self._weights_refused(modes)
        if refused:
            raise ValueError(f"{name} with weight_by: {refused}")

    def _weights_refused(self, modes: set[str]) -> str | None:
        """Hook for subclasses that support `weight_by`: the reason why the render `modes` (or the options of the
        analyzer) cannot be used with it, or None."""
        return None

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

    def _check_splits(self, request: PlotRequest) -> None:
        """Check the `splits` option of the request (see :class:`enb.analysis.AxisSplit`) and keep which limits of the
        main axes the user gave. Raise a ValueError if the plot cannot have splits."""
        splits = request.render_kwargs.get("splits")
        if splits is None:
            return
        name = self.__class__.__name__
        if not self._supports_splits:
            raise ValueError(f"{name} does not support splits (more axes on the sides of the plot): they are for "
                             f"plots of points, lines, histograms and bars.")
        if request.render_kwargs.get("facet_by") is not None:
            raise ValueError("splits are not supported yet on plots with panels (facet_by, or group_by with two "
                             'columns of a histogram: give group_layout="flat" to draw one row per group).')
        request.render_kwargs["splits"] = draw.prepare_splits(splits, main_limits=request.render_kwargs)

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
        if isinstance(request.render_kwargs.get("weight_by"), str):
            columns.append(request.render_kwargs["weight_by"])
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
                summary_df, jobs = self._reduce_facets(request, full_df, facet_by, facet_order, render_kwargs)
            else:
                if any(draw.depends_on_data(element) for element in render_kwargs.get("extra_plds") or ()):
                    render_kwargs["extra_plds"] = draw.resolve_positions(render_kwargs["extra_plds"], full_df)
                summary_df, jobs = self._reduce_request_df(
                    full_df, request.target_columns, request.selected_render_modes,
                    request.output_plot_dir, request.group_by, request.reference_group,
                    request.column_to_properties, request.show_global, request.show_count,
                    **render_kwargs)
            if self._declared is not None:
                for job in jobs:
                    if self._declared.x_label is not None:
                        job.global_x_label = self._declared.x_label
                    if self._declared.y_label is not None:
                        job.global_y_label = self._declared.y_label
            return summary_df, jobs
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
        extras = render_kwargs.get("extra_plds") or ()
        positions_from_data = any(draw.depends_on_data(element) for element in extras)
        summaries, jobs_by_value = [], {}
        try:
            for value in values:
                self._stats_scope_token = None if scope is None else (scope, facet_by, value)
                if analysis_dir:
                    # The tables of each panel have their own subdirectory
                    options.analysis_dir = os.path.join(analysis_dir, f"facet__{facet_by}__{_file_safe(value)}")
                panel_df = full_df[full_df[facet_by] == value]
                panel_kwargs = render_kwargs if not positions_from_data else dict(
                    render_kwargs, extra_plds=draw.resolve_positions(extras, panel_df, value, faceted=True))
                summary_df, jobs = self._reduce_request_df(
                    panel_df, request.target_columns, request.selected_render_modes,
                    request.output_plot_dir, request.group_by, request.reference_group,
                    request.column_to_properties, request.show_global, show_count, **panel_kwargs)
                summaries.append(summary_df.assign(facet_value=value))
                jobs_by_value[value] = jobs
        finally:
            options.analysis_dir = analysis_dir
            self._facet_ranges = None
        merged_jobs = []
        group_counts = _rows_by_group(summaries) if show_count else None
        for panel_jobs in zip(*jobs_by_value.values()):
            merged_jobs.append(self._merge_facet_jobs(
                dict(zip(values, panel_jobs)), facet_by, facet, group_name_order, render_kwargs, group_counts))
            if positions_from_data:
                merged_jobs[-1].panel_extra_plds = {
                    value: list(job.extra_plds) for value, job in zip(values, panel_jobs)}
        return pd.concat(summaries), merged_jobs

    def _facet_column_ranges(self, request: PlotRequest, full_df: pd.DataFrame, share_x: bool) -> dict:
        """Dict column -> (minimum, maximum) that replaces the range of the data of each panel when the panels are
        analyzed, so that, e.g., all histograms have the same bins. By default, none."""
        # pylint: disable=unused-argument
        return {}

    def _merge_facet_jobs(self, jobs_by_value: dict[Any, PlotJob], facet_by: str, facet: FacetConfig,
                          group_name_order: Sequence | None, render_kwargs: dict[str, Any],
                          group_counts: Mapping[str, int] | None = None) -> PlotJob:
        """Combine the jobs that draw the same figure for each value of the facet column into one job with all the
        panels, whose groups are in the same order in all of them, with the limits of the shared axes merged.
        If group_counts is given (group -> rows in all the panels), the legend shows them."""
        # pylint: disable=too-many-arguments,too-many-locals
        values, jobs = list(jobs_by_value), list(jobs_by_value.values())
        first = jobs[0]
        group_names = {}
        for job in jobs:
            group_names.update({name: None for name in job.pds_by_group_name})
        names = enb.analysis.draw._get_sorted_group_names(  # pylint: disable=protected-access
            group_name_order=group_name_order, pds_by_group_name=group_names) if group_names else []
        labels = {}
        for job in reversed(jobs):
            labels.update(job.y_labels_by_group_name or {})
        if group_counts is not None:
            # The legend is shared by the panels, which have different numbers of rows: it shows those of the figure
            labels = {name: f"{name} ({group_counts[name]})" if name in group_counts else label
                      for name, label in labels.items()}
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
            first, config=config,
            output_path=first.output_path if self._declared is not None else f"{stem}-facetby__{facet_by}{extension}",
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
        colors, markers = enb.analysis.draw.color_cycle, enb.analysis.draw.marker_cycle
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
        weights = parse_weighting(render_kwargs.pop("weight_by", None), render_kwargs.pop("weight_mode", None))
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
            self._weights = weights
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
            self._weights = None


    def render_all_modes(
            self,
            # Dynamic arguments with every call
            summary_df: pd.DataFrame, target_columns: _Columns, output_plot_dir: str | None,
            reference_group: str | tuple | None, group_by: _GroupBy | None,
                         column_to_properties: _ColumnToProperties | None,
            # Arguments normalized by the
            # @enb.analysis.Analyzer.normalize_parameters, in turn
            # manageable through .ini configuration files via the
            # @enb.config.aini.managed_attributes decorator.
            selected_render_modes: str | Collection[str] | None, show_global: bool | None, show_count: bool | None,
            # Rendering options, directly passed to
            # render.render_plds_by_group
            **render_kwargs) -> list[PlotJob]:
        """Build the :class:`enb.analysis.PlotJob` of every target mode and column, to be drawn into
        output_plot_dir by :meth:`render`, with file names based on self's class name, the target column and the
        target render mode. Return the list of jobs.

        Subclasses may overwrite their update_render_kwargs_one_case method
        to customize the rendering parameters that are passed to the parallel
        rendering function from enb.analysis.draw. These overwriting methods are
        encouraged to call
        `enb.analysis.Analyzer.update_render_kwargs_one_case` (directly or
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
            # @enb.analysis.Analyzer.normalize_parameters, in turn manageable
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

        # The columns of these plots are numbers (the analyzers of rows of groups or of keys say otherwise)
        column_kwargs.setdefault("x_discrete", False)
        column_kwargs.setdefault("y_discrete", False)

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
            enb.analysis.draw.ignore_removed_options({"global_y_label_margin": column_kwargs.pop("global_y_label_margin")})
        if "global_y_label_margin" in dir(self):
            enb.analysis.draw.ignore_removed_options({"global_y_label_margin": None}, owner=f"{type(self).__name__} class")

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
        if self._declared is not None:
            # enb.analysis.Analysis names its files (see enb.analysis._naming)
            return os.path.join(output_plot_dir, f"{self._declared.stem}.pdf")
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
            (f"-referencegroup__{reference_group}" if reference_group is not None else "") +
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
                              enb.tables.Table.private_index_column])].copy().rename(
                columns=column_rename_dict).to_csv(analysis_output_path, index=False)

            # Generate tex summary
            show_count = "show_count" in render_kwargs and render_kwargs["show_count"] is True
            summary_df[list(
                c for c in summary_df.columns
                if c not in summary_table.render_column_names
                and c not in ["row_created", "row_updated",
                              enb.tables.Table.private_index_column]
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
                    # @enb.analysis.Analyzer.normalize_parameters, in turn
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
                target_columns = _numeric_columns(full_df)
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
                    column_to_properties[column] = enb.tables.ColumnProperties(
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
        """Build a :class:`enb.analysis.AnalyzerSummary` instance with the
        appropriate columns to perform the intended analysis. See
        :class:`enb.analysis.AnalyzerSummary` for documentation on the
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
          See :class:`enb.analysis.get_df` for details.

        :return: the built summary table, without having called its get_df method.
        """
        # pylint: disable=too-many-arguments
        raise SyntaxError(
            f"Subclasses must implement this method. {self.__class__} did not. "
            f"Typically, the associated AnalyzerSummary needs to be "
            f"instantiated and returned. See enb.analysis.Analyzer's documentation.")

    def get_render_column_name(self, column_selection: str | Sequence, selected_render_mode: str) -> str:
        """Return the canonical name for columns containing plottable data instances.
        """
        # pylint: disable=no-self-use
        return f"{column_selection}_render-{selected_render_mode}"


class AnalyzerSummary(enb.tables.SummaryTable):
    """Base class for the surrogate, dynamic summary tables employed by
    :class:`enb.analysis.Analyzer` subclasses to gather analysis results and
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

        :param analyzer: :class:`enb.analysis.Analyzer` subclass instance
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
        instances from the enb.analysis.draw module. :return the list of column names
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
                    column_properties=enb.tables.ColumnProperties(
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
        count_rows = progress_tracker and getattr(progress_tracker, "start_counting_rows", lambda: False)()
        computed_series = []
        for index in target_indices:
            started = time.perf_counter()
            computed_series.append(self.compute_one_row(
                filtered_df=target_df, index=index,
                loc=self._loc_of(index),
                column_fun_tuples=column_fun_tuples, overwrite=overwrite))
            if count_rows:
                progress_tracker.add_computed_row(None, time.perf_counter() - started,
                                                  failed=isinstance(computed_series[-1], Exception))
        found_exceptions = [e for e in computed_series if isinstance(e, Exception)]
        if found_exceptions:
            raise enb.tables.ColumnFailedError(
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
        draw.Element instances that represent one group,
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
            f"to a list of enb.analysis.draw.Element instances. "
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
        weights = self.analyzer._weights
        key = (token, group_key, bool(self.include_all_group), self.reference_group, weights and weights.key,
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
        if self.reference_group is not None:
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


def _numeric_columns(df: pd.DataFrame) -> list:
    """The columns that are analyzed by default: those whose first value is a number, or without rows, those of a
    numeric type."""
    if not len(df):
        return [c for c in df.columns
                if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
    return [c for c in df.columns if isinstance(df.iloc[0][c], numbers.Number)]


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


def _column_properties(column_to_properties: Mapping[str, enb.tables.ColumnProperties] | None,
                       column_name: str) -> enb.tables.ColumnProperties:
    """The ColumnProperties of column_name in column_to_properties, or default ones if there are none."""
    try:
        return column_to_properties[column_name]
    except (KeyError, TypeError):
        return enb.tables.ColumnProperties(name=column_name)


def _column_label(column_to_properties: Mapping[str, enb.tables.ColumnProperties] | None, column_name: str,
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

    column_kwargs["y_discrete"] = True  # one row per group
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
