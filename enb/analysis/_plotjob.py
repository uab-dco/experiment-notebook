#!/usr/bin/env python3
"""Plot jobs of :mod:`enb.analysis`: light, picklable descriptions of one figure, and the runner that draws many of
them in the enb parallel pool. Users reach these classes through :class:`enb.analysis.Analyzer`
(`plan`/`render`), as `enb.analysis.PlotJob`, `PlotConfig`, `PlotResult` and `PlotBatchError`.

A :class:`PlotJob` holds the already reduced data of one figure (the :class:`enb.analysis.draw.Element` instances
of each group), its :class:`PlotConfig` and the output path. It holds no reference to the analyzer nor to the
dataframe that was analyzed, so it can be sent to any worker cheaply.

Serialization: jobs travel to the workers as bytes made by :meth:`PlotJob.to_bytes`. The standard pickle is used
when it can (about 10 times faster than dill for these objects: the pool serializes tasks one after another in
the main process, so slow serialization serializes the whole batch); dill is the fallback because users may put
lambdas or classes defined inside functions in the plot options (e.g., custom plottable data), which pickle cannot
serialize. Both ends of the transfer are enb processes of the same run: the bytes are created and consumed in
memory, never read from a file written by someone else, so no restricted unpickler is used. Do not use
:meth:`PlotJob.from_bytes` on data you did not just produce.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/21"

from typing import TYPE_CHECKING
import dataclasses
import os
import pickle
import time
import traceback
import typing

import enb
from enb.config import options

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from typing import Any


def serialize(obj: object) -> bytes:
    """Serialize obj for a worker: standard pickle if it can, dill otherwise (see the module documentation)."""
    try:
        return b"P" + pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
    except Exception:  # pylint: disable=broad-except
        import dill  # pylint: disable=import-outside-toplevel
        return b"D" + dill.dumps(obj)


def deserialize(data: bytes):
    """Inverse of :func:`serialize`. Only for bytes just produced by this run (never for foreign files)."""
    if data[:1] == b"P":
        return pickle.loads(data[1:])
    import dill  # pylint: disable=import-outside-toplevel
    return dill.loads(data[1:])


@dataclasses.dataclass
class PlotConfig:
    """The rendering options (for matplotlib) of one figure, and nothing bound to the data: figure size and style,
    layout of the groups, axes limits, scale, tick direction and grid, legend, title, and the output files
    (formats, PNG dpi and deterministic PDFs, i.e., without a creation date, so that the same job always writes the
    same bytes; ``deterministic_output=False`` restores the date).

    What belongs to the data (group names and order, colors by group, row labels, tick positions and labels in data
    coordinates, extra plottable data) lives in :class:`PlotJob`, and what is analyzed (columns, grouping, reference
    group, render modes) stays in the arguments of `Analyzer.plan`. Every field of this class and of the data side of
    PlotJob can still be given to `Analyzer.plan`/`get_df` as a keyword argument (each is routed to its object);
    all the rendering options can also be given at once as ``plot_config=PlotConfig(...)`` (explicit keyword arguments
    win). Defaults reproduce the historical output."""
    # -- figure
    fig_width: float | None = None
    fig_height: float | None = None
    style_list: typing.Sequence = ()
    # -- groups (rows of subplots)
    combine_groups: bool = False
    force_monochrome_group: bool = True
    # Combined groups: one line style per group (in addition to color and marker), for grayscale prints
    vary_line_styles: bool = False
    left_y_label: bool = False
    group_row_margin: float | None = None
    # -- axes: limits and scale
    x_min: float | None = None
    x_max: float | None = None
    y_min: float | None = None
    y_max: float | None = None
    horizontal_margin: float | None = None
    vertical_margin: float | None = None
    semilog_y: bool | None = None
    semilog_y_base: float = 10
    semilog_y_min_bound: float = 1e-10
    # -- axes: ticks and grid
    show_grid: bool | None = None
    show_subgrid: bool | None = None
    grid_alpha: float = 0.6
    subgrid_alpha: float = 0.4
    tick_direction: str = "in"
    x_tick_label_angle: float = 0
    # -- legend and title
    show_legend: bool = True
    legend_position: str | None = None
    legend_column_count: int | None = None
    plot_title: str | None = None
    title_y: float | None = None
    # -- axes attached to the sides of the plot, each with its own range (dict side -> enb.analysis.AxisSplit)
    splits: typing.Any = None
    # -- a function called with every matplotlib axes of the figure, once drawn (see render_plds_by_group)
    modify_axes: typing.Any = None
    # -- output files (the same configuration object carries them: there is no separate output class).
    # Extensions written next to each other with the stem of the job's output path; the default is today's PDF + PNG.
    output_formats: typing.Sequence = ("pdf", "png")
    # Resolution of the PNG (the PDF is vector graphics and has no resolution)
    png_dpi: int = 300
    # No creation date in PDFs, so that the same job always writes the same bytes
    deterministic_output: bool = True


@dataclasses.dataclass
class FacetConfig:
    """Options of the figures that are a grid of panels (`facet_by`), see :func:`enb.analysis.draw.render_plds_by_panel`.
    They are not part of :class:`PlotConfig`, whose options all belong to the one-column figures as well."""
    # Panels per row (None: min(number of panels, 3))
    facet_columns: int | None = None
    # Share the x and y axes (limits and tick labels) of all panels
    share_x: bool = True
    share_y: bool = True
    # Panel titles: True ("(a) column = value"), False/None (none), a format string or a function value -> title
    panel_labels: typing.Any = True
    # "shared": one legend above all panels; "each": one legend in each panel; None: no legend
    facet_legend: str | None = "shared"


@dataclasses.dataclass
class Declared:
    """What a plot declared with :class:`enb.analysis.Analysis` asks of the analyzer that computes it (in the
    attribute `_declared` of the analyzer, None when the analyzer is used directly)."""
    # Name of the files (plot and analysis tables), without extension
    stem: str
    # Axis labels given by the user (None: the usual ones)
    x_label: str | None = None
    y_label: str | None = None
    # Draw the linear fit of each group of a scatter plot, and write its correlation
    fit: bool = False
    show_r: bool = False


@dataclasses.dataclass
class PlotResult:
    """Outcome of drawing one job (returned by the worker, which never raises)."""
    label: str
    output_path: str
    ok: bool
    seconds: float
    pid: int
    error: str | None = None
    traceback: str | None = None
    # Epoch times at which the worker started and finished the job (to inspect the parallelism achieved)
    started: float = 0.0
    finished: float = 0.0


class PlotBatchError(Exception):
    """Raised after everything else was done, when one or more requests or figures failed. The attribute
    `failures` lists (label, error message) pairs, `results` all the :class:`PlotResult` instances."""

    def __init__(self, failures: Iterable[tuple[str, str]], results: Iterable[PlotResult] = ()) -> None:
        self.failures = list(failures)
        self.results = list(results)
        super().__init__(f"{len(self.failures)} plot(s) failed:\n" + "\n".join(
            f"  {label}: {message}" for label, message in self.failures))


#: Options that only the figures with panels (`facet_by`) have, and that live in FacetConfig
FACET_OPTIONS = tuple(f.name for f in dataclasses.fields(FacetConfig))

#: Options of the renderer that are bound to the data and live in PlotJob, not in PlotConfig
DATA_SIDE_OPTIONS = ("group_name_order", "color_by_group_name", "y_labels_by_group_name", "x_tick_list",
                     "x_tick_label_list", "y_tick_list", "y_tick_label_list", "x_discrete", "y_discrete",
                     "extra_plds", "marker_by_group_name",
                     "grouped_legend", "row_clusters")


@dataclasses.dataclass
class PlotJob:
    """Everything needed to draw one figure, picklable and independent of the analyzer that made it."""
    # Path of the main output (a PDF; the PNG is written next to it, as always)
    output_path: str
    # Reduced data: group name -> list of Element
    pds_by_group_name: dict
    column_properties: typing.Any
    global_x_label: str
    global_y_label: str
    config: PlotConfig = dataclasses.field(default_factory=PlotConfig)
    # Human readable identification used in progress and error reports
    label: str = ""
    # -- data side options, bound to the group names and to the data coordinates (all optional)
    # Display order of the groups (default: alphabetical), and their colors
    group_name_order: list | None = None
    color_by_group_name: dict | None = None
    # Text of the label of each group (row)
    y_labels_by_group_name: dict | None = None
    # Tick positions and labels, in data coordinates
    x_tick_list: list | None = None
    x_tick_label_list: list | None = None
    y_tick_list: list | None = None
    y_tick_label_list: list | None = None
    # True for the axes that show discrete values (no minor ticks), False for numbers, None to tell from the ticks
    x_discrete: bool | None = None
    y_discrete: bool | None = None
    # Additional plottable data drawn in every subplot
    extra_plds: typing.Sequence = ()
    # Groups defined by several columns: markers of the groups, legend of the two levels, and labels of the clusters of
    # rows, see enb.analysis.draw.render_plds_by_group
    marker_by_group_name: dict | None = None
    grouped_legend: dict | None = None
    row_clusters: list | None = None
    # -- facets: if pds_by_panel is not None, the job draws a grid of panels (see enb.analysis.draw.render_plds_by_panel)
    # and pds_by_group_name is empty. Panel value -> {group name -> list of Element}, in display order
    pds_by_panel: dict | None = None
    # Name of the column that defines the panels, and the options of the grid
    facet_column: str | None = None
    facet: FacetConfig | None = None
    # Panel value -> dict with some of x_min, x_max, y_min, y_max (axis limits of that panel)
    panel_limits: dict | None = None
    # Panel value -> list of elements that replace extra_plds in that panel (lines whose position depends on it)
    panel_extra_plds: dict | None = None
    # Render mode that produced the data (informative; e.g. "boxplot")
    render_mode: str | None = None
    # If not None, the job draws several plots in one figure (an enb.analysis._grid.GridLayout), and
    # pds_by_group_name is empty
    grid: typing.Any = None

    @classmethod
    def from_render_kwargs(cls, render_kwargs: Mapping[str, Any], label: str = "") -> PlotJob:
        """Build a job from the kwargs that `Analyzer.update_render_kwargs_one_case` returns (the arguments of
        :func:`enb.analysis.draw.render_plds_by_group`). Unknown keys raise TypeError."""
        render_kwargs = dict(render_kwargs)
        config_names = {f.name for f in dataclasses.fields(PlotConfig)}
        data_side_names = DATA_SIDE_OPTIONS
        job_kwargs = dict(
            output_path=render_kwargs.pop("output_plot_path"),
            pds_by_group_name=render_kwargs.pop("pds_by_group_name"),
            column_properties=render_kwargs.pop("column_properties"),
            global_x_label=render_kwargs.pop("global_x_label"),
            global_y_label=render_kwargs.pop("global_y_label"))
        job_kwargs.update({k: render_kwargs.pop(k) for k in list(render_kwargs) if k in data_side_names})
        config_kwargs = {k: render_kwargs.pop(k) for k in list(render_kwargs) if k in config_names}
        if render_kwargs:
            raise TypeError(f"Unknown plot options: {sorted(render_kwargs)}")
        return cls(config=PlotConfig(**config_kwargs),
                   label=label or os.path.basename(job_kwargs["output_path"]), **job_kwargs)

    def render_kwargs(self) -> dict[str, Any]:
        """The keyword arguments of :func:`enb.analysis.draw.render_plds_by_group` that draw this job (those of
        :func:`enb.analysis.draw.render_plds_by_panel` if the job has panels)."""
        kwargs = {f.name: getattr(self.config, f.name) for f in dataclasses.fields(self.config)}
        kwargs.update({name: getattr(self, name) for name in DATA_SIDE_OPTIONS})
        kwargs.update(
            output_plot_path=self.output_path,
            column_properties=self.column_properties,
            global_x_label=self.global_x_label, global_y_label=self.global_y_label)
        if self.pds_by_panel is None:
            kwargs["pds_by_group_name"] = self.pds_by_group_name
        else:
            kwargs.update({f.name: getattr(self.facet or FacetConfig(), f.name)
                           for f in dataclasses.fields(FacetConfig)})
            kwargs.update(pds_by_panel=self.pds_by_panel, facet_column=self.facet_column,
                          panel_limits=self.panel_limits, panel_extra_plds=self.panel_extra_plds)
        return kwargs

    def weight(self) -> int:
        """Rough relative cost, used to start the most expensive figures first."""
        if self.grid is not None:
            return 1 + sum(cell.job.weight() for cell in self.grid.cells if cell.job is not None)
        total = 1
        groups = [self.pds_by_group_name] if self.pds_by_panel is None else list(self.pds_by_panel.values())
        for pds_by_group_name in groups:
            for plds in pds_by_group_name.values():
                for pld in plds:
                    try:
                        total += len(pld.x_values)
                    except (AttributeError, TypeError):
                        total += 1
        return total

    def to_bytes(self) -> bytes:
        """Serialize this job (see the module documentation for the pickle/dill choice)."""
        return serialize(self)

    @staticmethod
    def from_bytes(job_bytes: bytes) -> PlotJob:
        """Inverse of :meth:`to_bytes`. Only for bytes just produced by this run (never for foreign files)."""
        return deserialize(job_bytes)

    def render(self) -> PlotResult:
        """Draw this job in the current process. Never raises: a failure is reported in the returned
        :class:`PlotResult`. Leaves matplotlib without open figures."""
        # pylint: disable=broad-except,import-outside-toplevel
        started = time.perf_counter()
        started_epoch = time.time()
        try:
            if enb.parallel._ray.is_remote_node():
                os.chdir(os.path.expanduser(enb.parallel._ray.remote_project_path()))
            else:
                os.chdir(options.project_root)
            if self.grid is not None:
                enb.analysis._grid.render_grid(self)
            elif self.pds_by_panel is None:
                enb.analysis.draw.render_plds_by_group(**self.render_kwargs())
            else:
                enb.analysis.draw.render_plds_by_panel(**self.render_kwargs())
            return PlotResult(self.label, self.output_path, True, time.perf_counter() - started, os.getpid(),
                              started=started_epoch, finished=time.time())
        except Exception as ex:
            return PlotResult(self.label, self.output_path, False, time.perf_counter() - started, os.getpid(),
                              error=repr(ex), traceback=traceback.format_exc(),
                              started=started_epoch, finished=time.time())
        finally:
            from matplotlib import pyplot as plt
            plt.close("all")


@enb.parallel.parallel()
def parallel_render_job(job_bytes: bytes) -> PlotResult:
    """Worker entry point: draw the job serialized in job_bytes."""
    return PlotJob.from_bytes(job_bytes).render()


class PlotJobRunner:
    """Draws a list of jobs in the enb parallel pool, one task per figure.

    - The most expensive figures start first; the files written do not depend on the order or on the number of
      workers.
    - Jobs that write the same output path: only the last one is drawn (as if drawn one after the other).
    - Failures are collected in the results; :meth:`run` never raises them (the caller decides).
    - Ctrl-C stops the pool (`enb.parallel.shutdown_pool`) and is re-raised.
    - One progress panel for the whole run (only if enb progress is enabled).
    """

    def __init__(self, jobs: Iterable[PlotJob], progress_owner: object = None) -> None:
        unique = {}
        for job in jobs:
            if job.output_path in unique:
                enb.logger.warn(f"Several plots write {job.output_path}; only the last one is rendered.")
            unique[job.output_path] = job
        self.jobs = sorted(unique.values(), key=lambda j: -j.weight())
        self.progress_owner = progress_owner
        self.results = []
        self.extra_results = []
        self.wall_seconds = 0.0

    def run(self, extra_futures: Iterable = ()) -> list[PlotResult]:
        """Draw all jobs and return the list of :class:`PlotResult` sorted by output path. The results of
        `extra_futures` (other tasks started in the pool by the caller) are waited for in the same progress
        panel and left in `self.extra_results`."""
        extra_futures = list(extra_futures)
        if not self.jobs and not extra_futures:
            return []
        started = time.perf_counter()
        try:
            ids = [parallel_render_job.start(job.to_bytes()) for job in self.jobs] + extra_futures
            getter = enb.parallel.ProgressiveGetter(id_list=ids, iteration_period=0.2, alive_bar=None)
            progress = None if self.progress_owner is None \
                else enb._console.reporting.create_progress(self.progress_owner, len(ids), len(ids))
            if progress is not None:
                with progress as tracker:
                    for _ in getter:
                        tracker.update_chunk_completed_rows(len(getter.completed_ids))
                    self.results = list(enb.parallel.get(ids))
                    tracker.complete_chunk()
                    tracker.update_chunk_completed_rows(0)
            else:
                for _ in getter:
                    pass
                self.results = list(enb.parallel.get(ids))
        except KeyboardInterrupt:
            enb.parallel.shutdown_pool()
            raise
        self.wall_seconds = time.perf_counter() - started
        self.extra_results = self.results[len(self.jobs):]
        self.results = sorted(self.results[:len(self.jobs)], key=lambda r: r.output_path)
        return self.results
