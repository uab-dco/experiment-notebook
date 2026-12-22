#!/usr/bin/env python3
"""What enb reports, the progress of the get_df calls of the tables and the log messages, apart from whatever shows it.

A table writes what it is doing into a :class:`TableProgress`, the model of its progress; the logger makes one
:class:`LogMessage` per message. Reporters, subclasses of :class:`Reporter`, show or send both: those of the console
(the live box, :class:`enb._console.progress.ConsoleReporter`, and the printed messages, :class:`enb._console.log.ConsoleLogReporter`)
are the default ones. This module does not draw or print anything.

The contract:

- A table tells what happens only through the methods of TableProgress, and code logs only through the logger (print
  included, which enb sends to it). Neither knows the reporters.
- A reporter only reads what it is given: the attributes and properties of a TableProgress, or
  :meth:`TableProgress.snapshot`, a copy made of plain values only (e.g., to send it to another process), and the
  LogMessage instances.
- For progress, the reporters of a table are those returned by its `progress_reporters(progress)` method, which by
  default are those made by the functions of `Reporters.progress_factories` (which apply to all the tables of the process).
- For log messages, the reporters are those of `Reporters.log`.
- A partial interface adds its reporters next to those of the console. A full one also removes those of the console:
  `Reporters.console_log` from `Reporters.log`, and `enb._console.progress.console_reporter` from
  `Reporters.progress_factories`.

Only what happens in the main process is reported: what rows log in the worker processes (local or of a cluster) is
printed by those processes.

For instance, an interface that shows both::

    class MyInterface(enb._console.reporting.Reporter):
        log_level = "info"  # the messages it wants, whatever the verbosity of the console

        def on_change(self, progress):
            snapshot = progress.snapshot()  # throttle: this method may be called very often
            ...

        def on_log(self, message):
            ...

    interface = MyInterface()
    enb._console.reporting.Reporters.log.append(interface)
    enb._console.reporting.Reporters.progress_factories.append(lambda progress: interface)

and for the progress of just one kind of table::

    class MyTable(enb.tables.Table):
        def progress_reporters(self, progress):
            return super().progress_reporters(progress) + [MyInterface()]
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/25"

from typing import TYPE_CHECKING
import bisect
import collections
import contextlib
import dataclasses
import enum
import math
import os
import shutil
import socket
import sys
import threading
import time
import weakref
from typing import Optional

from enb import _platform
import enb

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from types import ModuleType, TracebackType
    from typing import Any


class Status(str, enum.Enum):
    """What a table is doing, when it is something else than computing rows as usual (then there is no status and what
    matters is how many jobs run). The value of each one is the short text to show."""

    #: Reading stored rows from persistence
    LOADING = "loading"
    #: Setting up the rows to compute, before the first one starts
    PREPARING = "preparing"
    #: Handing all the rows to the pool or the cluster (the detail says how many already are)
    SUBMITTING = "submitting"
    #: No more rows start until the first ones of a new kind or size finish and tell how much RAM they need
    MEASURING = "measuring"
    #: No more rows start because the next one does not fit in the RAM that the rows may use
    RAM_FULL = "RAM full"
    #: No more rows start because the machine would be left with very little RAM available
    RAM_LOW = "RAM low"
    #: Storing computed rows in persistence (rows may be running meanwhile)
    SAVING = "saving"
    #: Gathering the results of the computed rows
    COLLECTING = "collecting"

    def __str__(self) -> str:
        return self.value

    def __format__(self, format_spec: str) -> str:
        return format(self.value, format_spec)


@dataclasses.dataclass(frozen=True)
class ProgressSnapshot:
    """A copy of a TableProgress at one moment, with plain values only (see `dataclasses.asdict`)."""
    table_name: str
    row_count: int
    completed_rows: int
    completed_chunks: int
    #: None if the size of the chunks is adaptive
    chunk_count: Optional[int]
    running_jobs: int
    max_jobs: int
    #: The text of a Status, or None
    status: Optional[str]
    status_detail: Optional[str]
    rows_per_second: Optional[float]
    remaining_seconds: Optional[float]
    elapsed_seconds: float
    finished: bool
    #: RAM expected for the running rows over the size of their inputs, at least min_ram_scale
    ram_scale: float
    #: Fraction of the RAM of this machine that the rows may not use, or None
    reserved: Mapping[str, float]
    #: Use of the CPU, RAM, swap and disk of this machine, see `host_usage`
    usage: dict
    #: With a ray cluster with remote nodes (and if `watch_nodes` was called), one dict per node of the cluster, the
    #: head first, also those that are missing: see :attr:`TableProgress.nodes`
    nodes: list
    #: What each host did so far (if `watch_summary` was called), see :attr:`TableProgress.summary`
    summary: list
    #: The rows computed so far by each host (if `watch_summary` was called), see :attr:`TableProgress.node_rows`
    node_rows: list = dataclasses.field(default_factory=list)
    #: How many of the completed rows were loaded from persistence, not computed
    stored_rows: int = 0
    #: Rows of the current batch and how many are completed, and seconds until the next store (None: not periodic)
    batch_rows: Optional[int] = None
    batch_done: int = 0
    next_save_seconds: Optional[float] = None
    #: Seconds between stores (None or 0: not periodic)
    save_period: Optional[float] = None
    #: With ray, rows that wait until the memory of their node allows them to start (not among the running jobs)
    waiting_rows: int = 0


class Reporter:
    """Base class of what shows or sends what enb reports. Override any of these methods: on_start, on_change and on_stop
    for the progress of the get_df calls of tables, on_log for the log messages. They run in the thread that computes the
    table or logs (on_change also in the one that reads the nodes of a cluster), so they must not take long. A reporter
    that raises an exception is not used any more, and the computation goes on."""

    #: Name of the least important level of the messages that on_log gets ("core", "error", "warn", "message", "verbose",
    #: "info" or "debug"), or None for the same ones as the console (those of the selected verbosity)
    log_level = None

    def on_start(self, progress: TableProgress) -> None:
        """Called once before the rows are computed. `progress` is the :class:`TableProgress` to read."""

    def on_change(self, progress: TableProgress) -> None:
        """Called after each change that the table reports. It may be called very often (e.g., once per row handed to
        the pool): be quick, or throttle. The use of the machine (:meth:`TableProgress.host_usage`) and the passing of
        time do not cause calls: reporters that show them must read them periodically."""

    def on_stop(self, progress: TableProgress) -> None:
        """Called once at the end, also if the computation failed."""

    def on_log(self, message: LogMessage) -> None:
        """Called for each log message (a :class:`LogMessage`) of the levels given by `log_level`. What this method logs
        or prints is not given back to it."""


def foreign_file(file: object) -> object | None:
    """`file` if it is a stream of the program (e.g., what `print(..., file=out)` or code that captures the standard
    output asks for) and not the terminal of the process; else None. Such text is not part of the log."""
    if file is None or file in (sys.__stdout__, sys.__stderr__) or getattr(file, "enb_standard", False):
        return None
    return file


@dataclasses.dataclass(frozen=True)
class LogMessage:
    """A message of the logger. Apart from `file`, its fields are plain values."""
    #: The message, without the prefix of its level
    text: str
    #: Name of the level, and its priority (0 is the most important)
    level: str
    priority: int
    #: What follows the text: a message that does not end a line is continued by the next one
    end: str = "\n"
    #: Seconds since the epoch
    time: float = 0.0
    #: True if the text has rich markup (e.g., "[bold]x[/bold]") to be interpreted
    markup: bool = False
    #: True if numbers, constants, etc. of the text may be highlighted
    highlight: bool = False
    #: Style (e.g., a color) suggested to show it
    style: Optional[str] = None
    #: True if it is a title to be shown between horizontal lines, with the options of `rule_options`
    rule: bool = False
    rule_options: dict = dataclasses.field(default_factory=dict)
    #: The stream it was sent to, or None for the standard output
    file: object = None
    #: For a message that is a box (the settings at the start, `enb.report_table`), what it shows, as plain values (see
    #: :mod:`enb._console.boxes`), else None. `text` is then the box without colors.
    data: Optional[dict] = None


def emit_log(message_factory: Callable[[], LogMessage], priority: int, level_priorities: dict[str, int],
             console_priority: int) -> None:
    """Give a message of the given priority to the reporters of `Reporters.log` that want it. `message_factory` makes the
    LogMessage, and is only called if someone wants it. `level_priorities` maps level names to priorities, and
    `console_priority` is that of the verbosity selected for the console."""
    message = None
    active = Reporters.handling.__dict__.setdefault("active", set())
    for reporter in list(Reporters.log):
        if reporter not in Reporters.log:
            continue  # dropped while the previous ones handled the message
        limit = console_priority if reporter.log_level is None else level_priorities[reporter.log_level]
        if priority > limit or id(reporter) in active:
            continue
        message = message_factory() if message is None else message
        active.add(id(reporter))
        try:
            reporter.on_log(message)
        except Exception as ex:  # pylint: disable=broad-except
            if reporter in Reporters.log:
                Reporters.log.remove(reporter)
            enb.logger.warn(f"The log reporter {type(reporter).__name__} failed and is not used any more: {ex!r}")
        finally:
            active.discard(id(reporter))


class Reporters:
    """The reporters of the process. They are attributes of a class, and not of this module, so that they are never
    part of what is sent to the workers: dill may copy whole modules, and reporters need not be serializable."""

    #: Functions that get a TableProgress and return a reporter for it, or None. They make the default reporters of all
    #: the tables (see Table.progress_reporters). :mod:`enb._console.progress` adds the one of the console.
    progress_factories = []
    #: The reporters that get the log messages. :mod:`enb._console.log` puts `console_log` here.
    log = []
    #: The reporter that prints the log messages to the console. Remove it from `log` to replace the console output.
    console_log = None
    #: Per thread, the reporters that are handling a log message
    handling = threading.local()


def default_reporters(progress: TableProgress) -> list[Reporter]:
    """The reporters made by `Reporters.progress_factories` for `progress`."""
    reporters = (factory(progress) for factory in Reporters.progress_factories)
    return [reporter for reporter in reporters if reporter is not None]


def create_progress(table: object, row_count: int, chunk_size: int | None) -> TableProgress | None:
    """Return a new TableProgress for a computation of `table` (see :class:`TableProgress` for the other parameters),
    with the reporters of the table, to be used as a context manager. Return None if nobody is going to report it."""
    progress = TableProgress(table, row_count, chunk_size)
    make_reporters = getattr(table, "progress_reporters", None)
    progress.reporters = list(make_reporters(progress) if make_reporters else default_reporters(progress))
    return progress if progress.reporters else None


class _HostUse:
    """What a host did while a progress was reported: the jobs and CPU over time, and the peaks of RAM and swap."""

    def __init__(self, name: str, head: bool) -> None:
        self.name, self.head = name, head
        self.cpus = 0
        self.job_seconds = self.jobs_time = 0.0
        self.cpu_seconds = self.cpu_time = 0.0
        self.totals = {"ram": None, "swap": None}
        self.peaks = {"ram": None, "swap": None}

    def add(self, seconds: float, job_seconds: float, cpus: float | None, cpu: float | None,
            usage: Mapping[str, Any] | None) -> None:
        """Add `seconds` during which `job_seconds` of jobs ran on a host with `cpus`, with the CPU fraction `cpu` and
        the `usage` (see :func:`system_usage`) read at their end; `cpu`, `usage` and its values may be None."""
        self.cpus = cpus or self.cpus
        self.job_seconds += job_seconds
        self.jobs_time += seconds
        if cpu is not None:
            self.cpu_seconds += cpu * seconds
            self.cpu_time += seconds
        for kind in self.peaks:
            used = (usage or {}).get(f"{kind}_used")
            if used is not None:
                self.peaks[kind] = used if self.peaks[kind] is None else max(self.peaks[kind], used)
                self.totals[kind] = usage.get(f"{kind}_total")

    def forget_jobs(self) -> None:
        self.job_seconds = self.jobs_time = 0.0

    def as_dict(self) -> dict[str, Any]:
        return dict(name=self.name, head=self.head, cpus=self.cpus,
                    jobs=self.job_seconds / self.jobs_time if self.jobs_time else 0.0,
                    cpu=self.cpu_seconds / self.cpu_time if self.cpu_time else None,
                    ram_peak=self.peaks["ram"], ram_total=self.totals["ram"],
                    swap_peak=self.peaks["swap"], swap_total=self.totals["swap"])


def stretched_speed(history: list[tuple[float, int]], now: float, period: float, longest_gap: float,
                    quiet: float) -> float | None:
    """Rows per second over a period that holds at least `period` seconds and twice the longest wait for a row so far
    (`longest_gap`) and the current one (`quiet`), from `history`, a list of (time, rows until then)."""
    start = now - max(period, 2 * longest_gap, 2 * quiet)
    anchor_time, anchor_rows = next((point for point in reversed(history) if point[0] <= start), history[0])
    rows = history[-1][1] - anchor_rows
    return rows / (now - anchor_time) if rows > 0 and now > anchor_time else None


def binned_speeds(history: list[tuple[float, int]], start: float, end: float, points: int) -> list[float]:
    """The rows per second between `start` and `end` in `points` periods of the same length, from `history`, a list of
    (time, rows until then) that starts at or before `start`. Empty if there is no period."""
    if end <= start or not points:
        return []
    times, counts = [t for t, _ in history], [c for _, c in history]

    def computed_at(moment: float) -> float:
        position = bisect.bisect_right(times, moment)
        if position >= len(times):
            return counts[-1]
        if position == 0:
            return counts[0]
        t0, t1, c0, c1 = times[position - 1], times[position], counts[position - 1], counts[position]
        return c0 + (c1 - c0) * (moment - t0) / (t1 - t0) if t1 > t0 else c1

    step = (end - start) / points
    edges = [computed_at(start + i * step) for i in range(points)] + [computed_at(end)]
    return [max(0.0, b - a) / step for a, b in zip(edges, edges[1:])]


class _HostRows:
    """The rows that a host computed."""

    def __init__(self, name: str, head: bool, started_at: float | None = None) -> None:
        self.name, self.head = name, head
        self.rows = self.failed_rows = 0
        self.seconds = 0.0  # of the rows (not the failed ones) whose time is known
        self.timed_rows = 0
        # (time, rows it computed until then, failed ones too), about one point per second at most: for its speed
        self.history = collections.deque([(time.monotonic() if started_at is None else started_at, 0)], maxlen=20000)
        self.longest_gap = 0.0  # longest time without any row completing

    def add(self, seconds: float | None, failed: bool) -> None:
        now = time.monotonic()
        last_time, count = self.history[-1]
        self.longest_gap = max(self.longest_gap, now - last_time)
        point = (now, count + 1)
        if now - last_time > 1:
            # it computed nothing meanwhile (e.g., it joined late): the plot does not spread this row over the wait
            self.history.append((now - 1e-3, count))
            self.history.append(point)
        elif len(self.history) > 1 and now - self.history[-2][0] < 1:
            self.history[-1] = point
        else:
            self.history.append(point)
        if failed:
            self.failed_rows += 1
            return
        self.rows += 1
        if seconds is not None:
            self.seconds += seconds
            self.timed_rows += 1

    def speed(self, now: float, period: float) -> float | None:
        """Rows per second that this host computed lately, or None if it computed none (see `stretched_speed`)."""
        last_time, count = self.history[-1]
        if not count:
            return None
        return stretched_speed(list(self.history), now, period, self.longest_gap, max(0.0, now - last_time))

    def as_dict(self) -> dict[str, Any]:
        return dict(name=self.name, head=self.head, rows=self.rows, failed_rows=self.failed_rows,
                    row_seconds=self.seconds / self.timed_rows if self.timed_rows else None)


class TableProgress:
    """The model of the progress of the get_df call of a table: written by the table, read by the reporters."""

    #: Seconds between two queries of the number of CPUs of the ray cluster
    MAX_JOBS_REFRESH_SECONDS = 2
    #: The speed is that of the rows completed during these last seconds
    SPEED_PERIOD = 30.0
    #: Seconds between two readings for the summary of the use of the hosts (see `watch_summary`)
    SUMMARY_PERIOD = 2.0

    def __init__(self, table: object, row_count: int, chunk_size: int | None,
                 reporters: Iterable[Reporter] = ()) -> None:
        """
        :param table: Table subclass instance whose progress is tracked
        :param row_count: total number of rows that need to be computed
        :param chunk_size: chunk size (any non-positive number is also interpreted as a chunk size equal to row_count).
          If None, the chunk size is adaptive: the number of chunks is not known in advance, and complete_chunk must be
          called with the number of rows of the chunk.
        :param reporters: the :class:`Reporter` instances to tell about the changes
        """
        self.table = table
        self._live = None  # see live_lines
        self.row_count = row_count
        #: dataset entry -> rows of this get_df that are of it, and how many of those are done (see `cohort_fraction`)
        self.cohort_rows, self.cohort_done = collections.Counter(), collections.Counter()
        self._cohort_entries = {}  # node filter -> the dataset entries that it may run
        #: dataset entry -> name of the cohort of the dataset that has it (see `set_cohort_names`)
        self.cohort_names = {}
        self.adaptive = chunk_size is None
        self.chunk_size = None if self.adaptive else min(row_count, chunk_size if chunk_size > 0 else row_count)
        self.reporters = list(reporters)
        #: Rows completed, and number of chunks completed
        self.completed_rows = 0
        self.completed_chunks = 0
        self._rows_in_completed_chunks = 0
        self._chunk_stored_rows = 0  # rows of the current chunk that are not computed: they were stored
        self._stored_in_completed_chunks = 0
        #: Rows of the batch (chunk) that is computed now, or None between two of them
        self.batch_rows = None
        #: Seconds between two stores of the results (0 or None: not periodic) and when they were last stored
        self.save_period = enb.config.options.save_period
        self.last_saved_at = time.monotonic()
        cpu_limit = enb.config.options.cpu_limit
        #: Number of jobs that can run at the same time, and number of jobs currently running (an estimate)
        self.max_jobs = cpu_limit if cpu_limit and cpu_limit > 0 else (os.cpu_count() or 1)
        self._max_jobs_checked_at = 0
        self.running_jobs = 0
        self.failed_rows_seen = 0  # rows that failed so far (the table tells as soon as it sees them)
        self.pending_rows = 0  # rows of the chunk that were given to the workers and are not finished
        #: With ray, rows that hold a CPU but wait until the memory of their node allows them to start
        self.waiting_rows = 0
        self._activity = None  # (Status, detail) while the main process is busy with a step
        #: What the RAM dispatcher knows (see :func:`enb.tables._ram_budget.dispatch_within_budget`)
        self.calibration = {}
        self._nodes = []  # see `nodes` and `update_nodes`
        self._nodes_thread = None
        self._reserved = None  # not computed yet
        self._reserved_version = None
        self._started_at = time.monotonic()
        self._stopped_at = None
        self._job_seconds = 0.0  # integral of running_jobs over time, up to _jobs_changed_at
        self._jobs_changed_at = self._started_at
        self._host_use = None  # {None for this machine, or the name of a remote node: _HostUse}, if watched
        self._samples = collections.deque(maxlen=1000)  # (time, rows completed since the previous sample)
        # For the speed of slow rows (see `speed`): (time, rows computed until then), about one point per second at most
        self._history = collections.deque([(self._started_at, 0)], maxlen=20000)
        self._longest_gap = 0.0  # longest time without any row completing
        self._window_gap = 0.0  # time without rows completing right before the first of the _samples
        #: True once the table computes rows and which host computes each one is counted (see `node_rows`)
        self.counts_rows = False
        self._host_rows = {}  # {None for this machine, or the name of a remote node: _HostRows}
        self._node_hosts = {}  # {node of a ray cluster (see add_computed_row): (key of _host_rows, name)}

    def __enter__(self) -> TableProgress:
        enb._console.steps.STEPS.start(enb._console.steps.TABLE, self.table.__class__.__name__,
                                       enb._console.steps.describe_table(self.table))
        self._notify("on_start")
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc_value: BaseException | None,
                 traceback: TracebackType | None) -> None:
        self._stopped_at = time.monotonic()
        if self._nodes_thread is not None:
            self._nodes_thread.stopped.set()
        self.sample_summary(last=True)
        self._notify("on_stop")
        enb._console.steps.STEPS.finish(enb._console.steps.TABLE, self.table.__class__.__name__,
                                        done=exc_type is None)
        if exc_type is None or self.completed_rows:
            enb._console.estimate.record_table(self.table.__class__.__name__,
                                               getattr(self.table, "persistence_folder", None), self.row_count)
        if enb._console.screen.current().active:
            enb._console.screen.current().record_table(self.table.__class__.__name__, self.completed_rows,
                                                       self.elapsed, failed=exc_type is not None)

    def _notify(self, method_name: str) -> None:
        if method_name == "on_change":
            self.sample_summary()
        for reporter in list(self.reporters):
            if reporter not in self.reporters:
                continue  # dropped meanwhile
            try:
                getattr(reporter, method_name)(self)
            except Exception as ex:  # pylint: disable=broad-except
                self.reporters.remove(reporter)
                enb.logger.warn(f"The progress reporter {type(reporter).__name__} failed in {method_name} "
                                f"and is not used any more: {ex!r}")

    # What the table reports

    @contextlib.contextmanager
    def activity(self, status: Status | str, detail: str | None = None) -> Iterator[TableProgress]:
        """Context manager: while the block runs, the status is `status` (a :class:`Status` or its text), with `detail`
        (e.g. "1000 rows"). Use it around the steps that keep the main process busy. The previous status is restored on
        exit, also if the block raises."""
        previous = self._activity
        self._activity = (Status(status), detail)
        self._notify("on_change")
        try:
            yield self
        finally:
            if self._activity is not None and self._activity[0] == Status.SAVING:
                self.last_saved_at = time.monotonic()
            self._activity = previous
            self._notify("on_change")

    def update_status_detail(self, detail: str | None) -> None:
        """Change the detail of the current activity (see :meth:`activity`)."""
        if self._activity is not None:
            self._activity = (self._activity[0], detail)
            self._notify("on_change")

    def update_running_jobs(self, running_jobs: int) -> None:
        """Set the number of jobs (rows being computed) that are running at this moment. It is capped to the number of
        jobs that can run at the same time. Those that wait for memory (see `waiting_rows`) are not counted."""
        self._refresh_max_jobs()
        now = time.monotonic()
        self._job_seconds, self._jobs_changed_at = self._total_job_seconds(now), now
        self.pending_rows = max(0, running_jobs)  # started or queued, not finished (running_jobs is capped below)
        self.waiting_rows = self._count_waiting_rows() if running_jobs > 0 else 0
        self.running_jobs = max(0, min(self.jobs_allowed(), running_jobs) - self.waiting_rows)
        if not self.running_jobs:
            self.calibration.pop("hold", None)  # nothing is held back if nothing runs
        self._notify("on_change")

    def jobs_allowed(self) -> int:
        """The jobs that may run at the same time now: `max_jobs`, or the CPU limit that the user set while the stage runs
        (which may be over it; only with the local pool, see :mod:`enb.parallel._limits`)."""
        if enb.parallel._ray.is_ray_enabled():
            return self.max_jobs
        limits = enb.parallel._limits
        return limits.local_workers(limits.local_ceiling(self.max_jobs)) or self.max_jobs

    def _count_waiting_rows(self) -> int:
        """The rows waiting for memory in this machine and in the remote nodes of a ray cluster."""
        if not enb.tables._ram_budget.tuning.ram_gate or not enb.parallel._ray.is_ray_enabled():
            return 0
        return enb.tables._ram_gate.waiting_count() \
            + sum(node.get("waiting") or 0 for node in self._nodes if not node.get("head"))

    def _total_job_seconds(self, now: float) -> float:
        return self._job_seconds + self.running_jobs * (now - self._jobs_changed_at)

    def _refresh_max_jobs(self) -> None:
        """With ray, the number of jobs that can run at the same time is the number of CPUs of the whole cluster
        (the head and the remote nodes, which may join after the table started), not those of this host."""
        now = time.time()
        if now - self._max_jobs_checked_at < self.MAX_JOBS_REFRESH_SECONDS:
            return
        self._max_jobs_checked_at = now
        cluster_cpus = enb.parallel._ray.cluster_cpu_count()
        if cluster_cpus:
            self.max_jobs = cluster_cpus

    def update_calibration(self, calibration: Mapping[str, Any]) -> None:
        """Set what the RAM dispatcher knows (a dict, see `enb.tables._ram_budget.dispatch_within_budget`). Called by the
        dispatcher, a couple of times per second at most."""
        self.calibration = dict(calibration)
        self._notify("on_change")

    def _rows_before_chunk(self) -> int:
        return self._rows_in_completed_chunks if self.adaptive else self.completed_chunks * self.chunk_size

    def start_chunk(self, rows: int) -> None:
        """Called by the table when it starts a batch (chunk) of `rows` rows."""
        self.batch_rows = rows
        self._notify("on_change")

    @property
    def batch_done(self) -> int:
        """Rows of the current batch that are completed (stored or computed)."""
        return max(0, self.completed_rows - self._rows_before_chunk())

    @property
    def next_save_seconds(self) -> float | None:
        """Seconds until the results are stored again (0 if overdue), or None if they are not stored periodically."""
        if not self.save_period or self.save_period <= 0:
            return None
        now = self._stopped_at or time.monotonic()
        return max(0.0, self.save_period - (now - self.last_saved_at))

    def update_chunk_stored_rows(self, chunk_stored_rows: int) -> None:
        """Set the number of rows of the current chunk that need no computation, because they are stored. They count as
        completed at once, but not for the speed."""
        self._chunk_stored_rows = chunk_stored_rows
        self.completed_rows = self._rows_before_chunk() + chunk_stored_rows
        self._notify("on_change")

    def update_chunk_completed_rows(self, chunk_computed_rows: int) -> None:
        """Set the number of rows of the current chunk computed so far (apart from the stored ones, see
        :meth:`update_chunk_stored_rows`)."""
        completed = self._rows_before_chunk() + self._chunk_stored_rows + chunk_computed_rows
        now = time.monotonic()
        while self._samples and self._samples[0][0] < now - self.SPEED_PERIOD:
            self._samples.popleft()
        if completed > self.completed_rows:
            last_time, computed = self._history[-1]
            gap = now - last_time
            self._longest_gap = max(self._longest_gap, gap)
            if not self._samples:
                self._window_gap = gap
            self._samples.append((now, completed - self.completed_rows))
            point = (now, computed + completed - self.completed_rows)
            if len(self._history) > 1 and now - self._history[-2][0] < 1:
                self._history[-1] = point
            else:
                self._history.append(point)
        self.completed_rows = completed
        self._notify("on_change")

    def complete_chunk(self, rows: int | None = None) -> None:
        """Add 1 to the number of completed chunks.

        :param rows: number of rows of the completed chunk (needed if the chunk size is adaptive).
        """
        if rows is not None:
            self._rows_in_completed_chunks += rows
        self.completed_chunks += 1
        self._stored_in_completed_chunks += self._chunk_stored_rows
        self._chunk_stored_rows = 0
        self.batch_rows = None
        self._notify("on_change")

    def set_cohort_rows(self, entries: Sequence[str | None]) -> None:
        """Called by the table, in a cluster whose nodes run different dataset entries, with the dataset entry of each row
        that this computation must have done (None for the rows that have none)."""
        self.cohort_rows = collections.Counter(entry for entry in entries if entry is not None)
        self.cohort_done = collections.Counter()
        self._cohort_entries = {}

    def set_cohort_names(self, names: Mapping[str, str]) -> None:
        """Called by the table, whose dataset has named cohorts, with the name of the cohort of each dataset entry of its rows."""
        self.cohort_names = dict(names)

    def cohort_progress(self) -> dict[str, tuple[int, int]]:
        """For each cohort of the dataset that this computation has rows of, in the order in which they come: (rows, rows done).
        Empty if the cohorts of the rows are not known."""
        result = {}
        if not self.cohort_names:
            return result
        for entry, rows in self.cohort_rows.items():
            name = self.cohort_names.get(entry)
            if name is not None:
                total, done = result.get(name, (0, 0))
                result[name] = (total + rows, done + min(rows, self.cohort_done[entry]))
        return result

    def add_cohort_done(self, entries: Iterable[str | None]) -> None:
        """Called by the table with the dataset entries of rows that are done (stored or computed)."""
        self.cohort_done.update(entry for entry in entries if entry is not None)

    def cohort_fraction(self, pattern: str | None) -> float | None:
        """The fraction of the rows of the dataset entries that a node with this `datasets` filter may run that are done, or
        None if the table has none of them (or the entries of its rows are not known)."""
        if not self.cohort_rows:
            return None
        key = enb.parallel._ray.normalized_pattern(pattern)
        if key not in self._cohort_entries:
            self._cohort_entries[key] = [entry for entry in self.cohort_rows
                                         if enb.parallel._ray.entry_matches(entry, key)]
        entries = self._cohort_entries[key]
        total = sum(self.cohort_rows[entry] for entry in entries)
        return sum(min(self.cohort_rows[entry], self.cohort_done[entry]) for entry in entries) / total if total else None

    def start_counting_rows(self) -> bool:
        """Called by the table before it computes rows. Return True if it must call :meth:`add_computed_row` for each
        of them: when some reporter keeps the summary (see `watch_summary`)."""
        self.counts_rows = self._host_use is not None
        return self.counts_rows

    def add_computed_row(self, node: tuple[str, str, str] | None, seconds: float | None, failed: bool = False) -> None:
        """Count a row computed by this get_df (not those loaded from persistence). `node` is (id, ip, host name) of
        the node of a ray cluster that computed it (see :func:`enb.parallel._ray.worker_node`), or None for this
        machine, `seconds` the time it took there (or None) and `failed` is True if a column of the row failed.
        Reporters are not told: the table reports the completed rows right after."""
        key, name = self._host_of(node)
        host = self._host_rows.get(key)
        if host is None:
            host = self._host_rows[key] = _HostRows(name, key is None, self._started_at)
        host.add(seconds, failed)

    def _host_of(self, node: tuple[str, str, str] | None) -> tuple[str | None, str]:
        """Return (key, name) of the host of `node` (see `add_computed_row`), the key being None for this machine."""
        if node is None or not enb.parallel._ray.is_ray_enabled():
            return None, socket.gethostname()
        host = self._node_hosts.get(node)
        if host is None:
            known = next((n for n in self.nodes if n.get("node_id") == node[0]), None)
            head, name = (known["head"], known["name"]) if known else enb.parallel._ray.identify_node(*node)
            host = self._node_hosts[node] = (None if head else name), name
        return host

    def live_lines(self) -> list[tuple[str, str]]:
        """The live fields of the table (see :func:`enb.tables.report`) as (name, text), read at most once per second;
        empty if the table has none."""
        import enb.tables._live  # pylint: disable=import-outside-toplevel,redefined-outer-name,reimported
        if self._live is None:
            self._live = enb.tables._live.LiveFields(
                self.table, remote=lambda: [report for node in self.nodes if not node.get("head")
                                            for report in node.get("live") or []])
        return self._live.update()

    def update_nodes(self, nodes: list[dict[str, Any]]) -> None:
        """Set what the nodes of the cluster are doing (see `nodes`)."""
        self.nodes = nodes
        self._notify("on_change")

    # What the reporters read

    @property
    def nodes(self) -> list[dict[str, Any]]:
        """With a ray cluster with remote nodes (and if `watch_nodes` was called), one dict per node of the cluster
        CSV, the head first, also those that are not in the cluster now; else an empty list. All that is known of a
        node is in its dict:

        - `name` (the address in the cluster CSV; the host name for the head), `head` (True or False), `ip`.
        - `state`: one of enb.parallel._ray.NODE_STATES ("connecting", "building", "joining", "joined", "down", "error"), `since`
          (seconds since the epoch, or None), `error` (the last one, or None) and `next_retry` (when it is tried again,
          or None). The head is always "joined".
        - `waiting` (rows that have a CPU but wait until the memory of the node allows them to start, part of
          `running`).
        - `cpus`, `running` (jobs), `cpu` (fraction, or None) and `usage` (see :func:`system_usage`, or None), as ray
          sees them now: 0 and None if ray does not have the node.
        - `datasets`: the filter of the dataset entries that the node may run (a regular expression or `cohort:` list;
          `.*` for all of them).
        - `rows`, `failed_rows` and `row_seconds` computed there by this get_df (see `node_rows`): they are kept while
          the node is away.

        (And `node_id` and `hostname`, those of ray, or None.)"""
        for node in self._nodes:
            host = self._host_rows.get(None if node.get("head") else node["name"])
            node.update(rows=host.rows if host else 0, failed_rows=host.failed_rows if host else 0,
                        row_seconds=host.as_dict()["row_seconds"] if host else None)
        return self._nodes

    @nodes.setter
    def nodes(self, nodes: list[dict[str, Any]]) -> None:
        self._nodes = nodes

    @property
    def stored_rows(self) -> int:
        """How many of the completed rows were loaded from persistence, not computed by this call."""
        return self._stored_in_completed_chunks + self._chunk_stored_rows

    @property
    def status(self) -> Status | None:
        """The :class:`Status`, or None while rows are computed as usual."""
        if self._activity is not None:
            return self._activity[0]
        return self.calibration.get("hold")

    @property
    def status_detail(self) -> str | None:
        """A short text about the current activity, or None."""
        return None if self._activity is None else self._activity[1]

    @property
    def chunk_count(self) -> int | None:
        """The number of chunks, or None if the chunk size is adaptive (it is not known in advance)."""
        if self.adaptive:
            return None
        return math.ceil(self.row_count / self.chunk_size) if self.chunk_size else 0

    @property
    def finished(self) -> bool:
        """True once all the rows are completed."""
        return self.completed_rows >= self.row_count

    @property
    def speed(self) -> float | None:
        """Rows per second computed lately, or None if not known. It is that of the last SPEED_PERIOD seconds while
        rows complete often. When they take longer than that, it is measured over a period that stretches with the
        longest wait for a row so far (the current one included), and the change from one to the other is gradual."""
        samples = list(self._samples)
        fast, span = None, 0.0
        if len(samples) > 1:
            span = samples[-1][0] - samples[0][0]
            if span > 0:
                fast = sum(rows for _, rows in samples[1:]) / span
        history = list(self._history)
        last_time, computed = history[-1]
        if not computed or (self.finished and fast):
            return fast
        now = self._stopped_at or time.monotonic()
        quiet = 0.0 if self.finished else max(0.0, now - last_time)
        period = self.SPEED_PERIOD
        if fast is None:
            if max(self._longest_gap, quiet) < period:
                return None  # too early to tell
            weight = 1.0
        elif self._window_gap >= period and span < self._window_gap:
            weight = 1.0  # a few rows that ended together after a long wait say nothing about the speed
        else:
            weight = min(1.0, max(0.0, quiet / period - 1))
            weight *= weight * (3 - 2 * weight)
            if not weight:
                return fast
        slow = self._stretched_speed(history, now, quiet)
        if not slow or weight == 1:
            return slow or fast
        return fast ** (1 - weight) * slow ** weight

    def _stretched_speed(self, history: list[tuple[float, int]], now: float, quiet: float) -> float | None:
        """Rows per second over a period that holds at least twice the longest wait for a row so far."""
        return stretched_speed(history, now, self.SPEED_PERIOD, self._longest_gap, quiet)

    def _speed_span(self) -> tuple[float, float] | None:
        """(start, end) of the period that the plots of the speed show, or None if no row was computed. It ends when the
        last row completed, unless the wait for the next one is already longer than all the previous ones."""
        history = self._history
        start, (last_time, computed) = history[0][0], history[-1]
        if not computed:
            return None
        now = self._stopped_at or time.monotonic()
        end = last_time
        if not self.finished:
            end += max(0.0, now - last_time - max(self._longest_gap, self.SPEED_PERIOD))
        return (start, end) if end > start else None

    def _plot_window(self, points: int, resolution: float | None) -> tuple[float, float, int] | None:
        """(start, end, periods) of what the plots of the speed show, or None if there is nothing to show. Without
        `resolution` it is the whole computation in `points` periods; with it (the seconds of each period) it is as many periods
        as the computation has taken, at least one and at most `points`, ending when the plots end (so that the scale is
        the same all along and, from `points` periods on, the plot follows the last part)."""
        span = self._speed_span()
        if span is None:
            return None
        start, end = span
        if not resolution:
            return start, end, points
        periods = min(points, max(1, math.ceil((end - start) / resolution)))
        return end - periods * resolution, end, periods

    def _binned(self, history: list[tuple[float, int]], points: int, resolution: float | None) -> list[float]:
        """The speeds of `history` in the periods of the plots (see `_plot_window`). The first period is measured only
        over the time that the computation has been going on in it."""
        window = self._plot_window(points, resolution)
        if window is None:
            return []
        start, end, periods = window
        began = self._history[0][0]
        if history[0][0] > start:
            history = [(start, 0)] + history
        speeds = binned_speeds(history, start, end, periods)
        step = (end - start) / periods
        observed = start + step - began
        if resolution and speeds and 0 < observed < step:
            speeds[0] *= step / observed  # the computation began inside the first period
        return speeds

    def speed_history(self, points: int, resolution: float | None = None) -> list[float]:
        """The rows per second over the computation so far, in `points` periods of the same length, or an empty list
        if no row was computed. With `resolution`, each period has those seconds and there are fewer than `points`
        while the computation is shorter (see `_plot_window`). A wait for a row only shows once it is longer than the
        previous ones."""
        return self._binned(list(self._history), points, resolution)

    def host_speed(self, name: str) -> float | None:
        """Rows per second that the host `name` (as in :attr:`nodes`) computed lately, or None if not known."""
        host = next((h for h in self._host_rows.values() if h.name == name), None)
        return None if host is None else host.speed(self._stopped_at or time.monotonic(), self.SPEED_PERIOD)

    def host_speed_history(self, name: str, points: int, resolution: float | None = None) -> list[float]:
        """As :meth:`speed_history`, for the rows that the host `name` computed, over the same period."""
        host = next((h for h in self._host_rows.values() if h.name == name), None)
        return [] if host is None else self._binned(list(host.history), points, resolution)

    @property
    def time_remaining(self) -> float | None:
        """Expected seconds until all rows are completed, or None if not known."""
        if self.finished:
            return 0.0
        remaining = self.row_count - self.completed_rows
        # Until the first row of each worker has ended (a first "wave"), the rows that end say nothing about the speed of all of
        # them: 4 rows in 18 minutes with 41 workers that started together are not 25 days
        if self._history[-1][1] < min(remaining, max(2, self.max_jobs or 0)):
            return None
        speed = self.speed
        return math.ceil(remaining / speed) if speed else None

    @property
    def elapsed(self) -> float:
        """Seconds since the computation started (until it stopped)."""
        return (self._stopped_at or time.monotonic()) - self._started_at

    @property
    def ram_scale(self) -> float:
        """The RAM scale of the dispatcher: the RAM expected for the running rows over the size of their inputs, at
        least min_ram_scale."""
        minimum = getattr(self.table, "min_ram_scale", 1.0) or 0.0
        return max(minimum, self.calibration.get("scale") or 0.0)

    @property
    def reserved(self) -> dict[str, float]:
        """Fractions of the RAM and swap of this machine that the rows may not use (see `reserved_fractions`)."""
        version = enb.parallel._limits.Limits.version  # the user may change the memory limit while the stage runs
        if self._reserved is None or self._reserved_version != version:
            self._reserved, self._reserved_version = reserved_fractions(self.table), version
        return self._reserved

    def host_usage(self) -> dict[str, Any]:
        """The use of this machine now: the keys of :func:`system_usage` and `cpu` (see :func:`cpu_usage`)."""
        return dict(system_usage(), cpu=cpu_usage())

    def watch_nodes(self) -> None:
        """With ray, start reading in the background what the nodes of the cluster do, into `nodes`. Reporters that show
        the nodes call this in on_start."""
        if self._nodes_thread is None and enb.parallel._ray.is_ray_enabled():
            self._nodes_thread = _NodesThread(self)
            self._nodes_thread.start()

    def watch_summary(self) -> None:
        """Start keeping the summary of what each host does (see `summary`). Reporters that show it call this in
        on_start. It is read when the table reports changes and whenever `sample_summary` is called."""
        if self._host_use is None:
            now = time.monotonic()
            cpu_usage()  # the next reading measures from here
            self._watched_at = self._sampled_at = now
            self._sampled_job_seconds = self._total_job_seconds(now)
            self._host_use = {}

    def sample_summary(self, last: bool = False) -> None:
        """Add the current use of the hosts to the summary, at most once per SUMMARY_PERIOD (or now, if it is the `last`
        reading, made when the computation stops). Reporters that show the summary call this when they refresh what they
        show, as a table may report no change for a long time. It does nothing unless `watch_summary` was called."""
        if self._host_use is None or (self._stopped_at is not None and not last):
            return
        now = time.monotonic()
        seconds = now - self._sampled_at
        if not last and seconds < self.SUMMARY_PERIOD:
            return
        self._sampled_at = now
        job_seconds = self._total_job_seconds(now)
        local_job_seconds, self._sampled_job_seconds = job_seconds - self._sampled_job_seconds, job_seconds
        nodes = self.nodes
        if len(nodes) > 1:
            if not any(key is not None for key in self._host_use) and None in self._host_use:
                self._host_use[None].forget_jobs()  # they were those of the whole cluster
            for node in nodes:
                if not node["cpus"] and node.get("state", "joined") != "joined":
                    continue  # it is not in the cluster: that time is not part of its averages
                key = None if node["head"] else node["name"]
                use = self._host_use.setdefault(key, _HostUse(node["name"], node["head"]))
                computing = max(0, node["running"] - (node.get("waiting") or 0))
                use.add(seconds, computing * seconds, node["cpus"], node.get("cpu"), node.get("usage"))
        else:
            use = self._host_use.setdefault(None, _HostUse(socket.gethostname(), True))
            # a reading of less than a second after the first one measures nothing
            use.add(seconds, local_job_seconds, self.max_jobs,
                    cpu_usage() if now - self._watched_at >= 1.0 else None, system_usage())

    @property
    def stopped(self) -> bool:
        """True once the computation ended."""
        return self._stopped_at is not None

    @property
    def summary(self) -> list[dict[str, Any]]:
        """What each host did since `watch_summary` was called (an empty list if it was not), this machine first: dicts
        with `name`, `head` (True for this machine), `cpus`, `jobs` (average of the running ones), `cpu` (average
        fraction, or None), `ram_peak`, `ram_total`, `swap_peak` and `swap_total` (bytes, or None), and `rows`,
        `failed_rows` and `row_seconds` (see :attr:`node_rows`). The averages are over time, and the peaks those of the
        readings, one every SUMMARY_PERIOD seconds at most. A remote node that computed rows but whose use was never
        read (e.g., all was done before the first reading) has `jobs` None, and so does this machine then."""
        if self._host_use is None:
            return []
        entries = {key: use.as_dict() for key, use in self._host_use.items()}
        for key, entry in entries.items():
            entry.update(rows=0, failed_rows=0, row_seconds=None)
        unread = [key for key in self._host_rows if key is not None and key not in entries]
        if unread and None in entries and not any(key is not None for key in entries):
            entries[None]["jobs"] = None  # what was read as jobs of this machine were those of the whole cluster
        for key, host in list(self._host_rows.items()):
            entry = entries.get(key)
            if entry is None:
                entry = entries[key] = dict(_HostUse(host.name, host.head).as_dict(), jobs=None)
            entry.update({k: v for k, v in host.as_dict().items() if k not in ("name", "head")})
        return sorted(entries.values(), key=lambda entry: (not entry["head"], entry["name"]))

    @property
    def node_rows(self) -> list[dict[str, Any]]:
        """The rows that each host has computed so far, this machine first: dicts with `name`, `head` (True for this
        machine), `rows` (computed ones), `failed_rows` (those with a failing column, not part of `rows`) and
        `row_seconds` (average time of the computed rows on that host, or None). Rows loaded from persistence are not
        counted. It is empty unless `watch_summary` was called before the rows were computed."""
        hosts = list(self._host_rows.values())
        return [host.as_dict() for host in sorted(hosts, key=lambda host: (not host.head, host.name))]

    def snapshot(self) -> ProgressSnapshot:
        """Return a :class:`ProgressSnapshot` of this moment."""
        status = self.status
        return ProgressSnapshot(
            table_name=self.table.__class__.__name__, row_count=self.row_count, completed_rows=self.completed_rows,
            completed_chunks=self.completed_chunks, chunk_count=self.chunk_count, running_jobs=self.running_jobs,
            max_jobs=self.max_jobs, status=None if status is None else status.value,
            status_detail=self.status_detail, waiting_rows=self.waiting_rows, rows_per_second=self.speed,
            remaining_seconds=self.time_remaining,
            elapsed_seconds=self.elapsed, finished=self.finished, ram_scale=self.ram_scale,
            reserved=self.reserved, usage=self.host_usage(), nodes=[dict(node) for node in self.nodes],
            summary=self.summary, node_rows=self.node_rows, stored_rows=self.stored_rows,
            batch_rows=self.batch_rows, batch_done=self.batch_done, next_save_seconds=self.next_save_seconds,
            save_period=self.save_period)


# ---------------------------------------------------------------------------------------------------------------------
# Readings of the machine and of the nodes of a cluster

#: Seconds during which the readings of the RAM, swap and disk of the calibration row are reused
_USAGE_CACHE_SECONDS = 1.0


class _Readings:
    """The last readings (class attributes for the reason given in :class:`Reporters`)."""
    usage = {"time": 0.0, "value": None}
    cpu = {"time": 0.0, "value": None}
    #: The last reading of the time that the disks were busy: time (s), per-disk busy milliseconds
    io = {"time": None, "busy": {}}
    #: The ray actor class that samples a node, once created
    node_monitor_class = []


def io_busy(now: float | None = None) -> float | None:
    """Return the fraction (0 to 1) of the time since the previous call that the busiest disk of this machine had I/O in
    progress (what `iostat` calls %util), or None the first time and where it cannot be read. A worker that waits for the
    disk shows as a CPU that is not used while this one is high."""
    now = time.time() if now is None else now
    try:
        import psutil  # pylint: disable=import-outside-toplevel
        counters = psutil.disk_io_counters(perdisk=True)
        busy = {name: counter.busy_time for name, counter in counters.items()
                if not name.startswith(("loop", "ram", "zram", "dm-", "sr")) and hasattr(counter, "busy_time")}
    except Exception:  # pylint: disable=broad-except
        return None
    previous, before = _Readings.io["busy"], _Readings.io["time"]
    _Readings.io.update(time=now, busy=busy)
    if before is None or now <= before:
        return None
    deltas = [(busy[name] - previous[name]) / 1000.0 / (now - before) for name in busy if name in previous]
    return min(1.0, max(0.0, max(deltas))) if deltas else None


def system_usage(project_root: str | None = None, now: float | None = None) -> dict[str, int | None]:
    """Return a dict with the use of the memory and the disk, read at most once per _USAGE_CACHE_SECONDS: cpu_count (the CPUs of the machine, whatever
    limit its workers have), ram_total,
    ram_used (total minus available), swap_total, swap_used (bytes) of the machine (inside a container, the
    host's: /proc/meminfo is not virtualized) and disk_total, disk_used, disk_free (bytes) of the file system of the
    project root. Values that cannot be read are None."""
    now = time.time() if now is None else now
    if _Readings.usage["value"] is not None and now - _Readings.usage["time"] < _USAGE_CACHE_SECONDS:
        return _Readings.usage["value"]
    usage = dict(ram_total=None, ram_used=None, swap_total=None, swap_used=None,
                 disk_total=None, disk_used=None, disk_free=None, cpu_count=os.cpu_count(), io_busy=None)
    try:
        import psutil  # pylint: disable=import-outside-toplevel
        memory, swap = psutil.virtual_memory(), _platform.swap_memory()
        usage.update(ram_total=memory.total, ram_used=memory.total - memory.available,
                     swap_total=swap.total, swap_used=swap.used)
    except Exception:  # pylint: disable=broad-except
        pass
    try:
        disk = shutil.disk_usage(project_root or enb.config.options.project_root)
        usage.update(disk_total=disk.total, disk_used=disk.used, disk_free=disk.free)
    except (OSError, TypeError):
        pass
    usage["io_busy"] = io_busy(now)
    _Readings.usage.update(time=now, value=usage)
    return usage


def cpu_usage(now: float | None = None, on_ray_node: bool = False) -> float | None:
    """Return the fraction (0 to 1) of the CPU capacity of this machine that is in use by all the processes (not only
    enb's workers: a machine that also does other things shows it), measured since the previous call (read at most once
    per _USAGE_CACHE_SECONDS), or None if it cannot be read. Inside a container it is that of the machine, like
    the memory. Remote nodes of a cluster are not included here (see `node_sample`). `on_ray_node` is kept for the callers
    that tell that they run in a ray node: the whole machine is read in any case."""
    now = time.time() if now is None else now
    if _Readings.cpu["value"] is not None and now - _Readings.cpu["time"] < _USAGE_CACHE_SECONDS:
        return _Readings.cpu["value"]
    value = None
    try:
        import psutil  # pylint: disable=import-outside-toplevel
        value = min(1.0, max(0.0, psutil.cpu_percent(None) / 100.0))
    except Exception:  # pylint: disable=broad-except
        pass
    _Readings.cpu.update(time=now, value=value)
    return value


def node_sample(disk_path: str = "/tmp") -> dict[str, Any]:
    """What a ray node reports to the head for the progress panel: the CPU in use in the machine (a fraction of its
    capacity), the usage of the memory and of the disk of `disk_path` (see `system_usage`) and the rows
    that wait for memory."""
    import enb.tables._ram_gate  # pylint: disable=import-outside-toplevel,redefined-outer-name,reimported
    import enb.tables._live  # pylint: disable=import-outside-toplevel,redefined-outer-name,reimported
    return dict(cpu=cpu_usage(on_ray_node=True), usage=system_usage(disk_path),
                waiting=enb.tables._ram_gate.waiting_count(), live=enb.tables._live.read_reports())


def _get_node_monitor_class():
    """The ray actor class that samples a node (created on first use, as ray may not be started before)."""
    if not _Readings.node_monitor_class:
        import ray  # pylint: disable=import-outside-toplevel

        @ray.remote(num_cpus=0)
        class NodeMonitor:
            """Lives in a ray node and tells how busy it is."""

            def sample(self) -> dict[str, Any]:
                import enb._console.reporting  # pylint: disable=import-outside-toplevel,redefined-outer-name,reimported
                return enb._console.reporting.node_sample()

        _Readings.node_monitor_class.append(NodeMonitor)
    return _Readings.node_monitor_class[0]


def merge_nodes(snapshot: list[dict[str, Any]], states: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return one dict per node of the cluster, the head first and then by name, with what ray knows of each
    (`snapshot`, see enb.parallel._ray.nodes_snapshot) and what `enb run` knows (`states`, see
    enb.parallel._ray.cluster_node_states). A node that `enb run` started and ray does not have yet is "joining".
    If the cluster CSV gives some machine a `ram_floor`, every node also has `ram_floor`, the fraction of its RAM
    that is kept free (None: its rows are not held back)."""
    joined = dict(state=enb.parallel._ray.NODE_JOINED, since=None, error=None, next_retry=None)
    head = [dict(node, **joined) for node in snapshot if node["head"]]
    others = {node["ip"]: node for node in snapshot if not node["head"]}
    if not states:
        nodes = [dict(node, **joined) for node in others.values()]
    else:
        nodes = []
        for state in states:
            node = others.get(state["ip"])
            merged = dict(node or dict(node_id=None, ip=state["ip"], hostname=None, head=False, cpus=0, running=0,
                                       cpu=None, usage=None, waiting=0, live=[]), **state)
            if node is None and merged["state"] == enb.parallel._ray.NODE_JOINED:
                merged["state"] = enb.parallel._ray.NODE_JOINING
            nodes.append(merged)
    patterns = {f["node_ip"]: f["pattern"] for f in enb.parallel._ray.cluster_filters()}
    for node in head + nodes:
        node["datasets"] = enb.parallel._ray.normalized_pattern(None if node["head"] else patterns.get(node.get("ip")))
    floors = enb.tables._ram_gate.machine_floors()
    run_floor = enb.tables._ram_gate.floor_fraction(enb.tables._ram_budget.default_memory_limit())
    for node in head + nodes:
        floor = floors.get(node.get("ip"), run_floor)
        node["reserved"] = floor_reserved(floor)
        if floors:
            node["ram_floor"] = floor
    return head + sorted(nodes, key=lambda node: node["name"])


def read_nodes() -> list[dict[str, Any]]:
    """The nodes of the ray cluster now, as in :attr:`TableProgress.nodes` (without the use of their CPU and RAM nor
    rows), or an empty list if ray is not in use."""
    snapshot = enb.parallel._ray.nodes_snapshot()
    if not snapshot:
        return []
    for node in snapshot:
        node.update(cpu=None, usage=None, waiting=0, live=[])
    nodes = merge_nodes(snapshot, enb.parallel._ray.cluster_node_states())
    for node in nodes:
        node.update(rows=0, failed_rows=0, row_seconds=None)
    return nodes


class _NodesThread(threading.Thread):
    """Daemon thread of a TableProgress that, every few seconds while the ray cluster has remote nodes, reads what
    each node is doing (see `enb.parallel._ray.nodes_snapshot`, `node_sample` through one small actor per remote
    node, and the states that `enb run` writes) and sets it in the `nodes` of the progress (the head first), or an
    empty list if there are no remote nodes. It only keeps a weak reference to the tracker, so it does not keep it
    alive."""

    #: Seconds between two readings
    PERIOD = 2.0
    #: Seconds to wait for the answers of the nodes
    TIMEOUT = 1.5

    def __init__(self, tracker: TableProgress) -> None:
        super().__init__(daemon=True, name="enb-progress-nodes")
        self.tracker = weakref.ref(tracker)
        self.stopped = threading.Event()
        self.actors = {}

    def run(self) -> None:
        try:
            while not self.stopped.wait(self.PERIOD):
                tracker = self.tracker()
                if tracker is None:
                    return
                try:
                    tracker.update_nodes(self.poll())
                except Exception as ex:  # pylint: disable=broad-except
                    enb.logger.debug(f"Cannot read the nodes for the progress panel: {ex!r}")
                del tracker
        finally:
            self.kill_actors()

    def poll(self) -> list[dict[str, Any]]:
        """Return the list of nodes of the cluster (dicts, see :attr:`TableProgress.nodes`)."""
        snapshot = enb.parallel._ray.nodes_snapshot()
        states = enb.parallel._ray.cluster_node_states() if snapshot else []
        if not snapshot or (len(snapshot) < 2 and not states):
            return []
        self.forget_actors({self.actor_key(node) for node in snapshot})
        stats = self.remote_stats([node for node in snapshot if not node["head"]])
        for node in snapshot:
            if node["head"]:
                node.update(cpu=cpu_usage(), usage=system_usage(), waiting=enb.tables._ram_gate.waiting_count(),
                            live=[])  # the live fields of its rows are read in this process directly
            else:
                sample = stats.get(node["ip"]) or {}
                node.update(cpu=sample.get("cpu"), usage=sample.get("usage"), waiting=sample.get("waiting", 0),
                            live=sample.get("live") or [])
        return merge_nodes(snapshot, states)

    @staticmethod
    def actor_key(node: Mapping[str, Any]) -> str:
        """What tells apart the ray node: its id, as a node that comes back has a new one (with the same ip)."""
        return node.get("node_id") or node["ip"]

    def forget_actors(self, keys: set[str]) -> None:
        """Kill the actors of the nodes that are not among `keys` (see `actor_key`)."""
        for key in set(self.actors) - keys:
            actor = self.actors.pop(key)
            try:
                import ray  # pylint: disable=import-outside-toplevel
                ray.kill(actor)
            except Exception:  # pylint: disable=broad-except
                pass

    def remote_stats(self, remote_nodes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Return a dict ip -> `node_sample` of the nodes that answered in time."""
        import ray  # pylint: disable=import-outside-toplevel
        references = {}
        for node in remote_nodes:
            key = self.actor_key(node)
            actor = self.actors.get(key)
            if actor is None:
                actor = self.actors[key] = _get_node_monitor_class().options(
                    resources={f"node:{node['ip']}": 0.001}).remote()
            references[node["ip"]] = (key, actor.sample.remote())
        if not references:
            return {}
        ready, _ = ray.wait([reference for _, reference in references.values()], num_returns=len(references),
                            timeout=self.TIMEOUT)
        stats = {}
        for ip, (key, reference) in references.items():
            if reference in ready:
                try:
                    stats[ip] = ray.get(reference)
                except Exception:  # pylint: disable=broad-except
                    self.actors.pop(key, None)  # the actor died: another one is made next time
        return stats

    def kill_actors(self) -> None:
        """Terminate the actors that sample the nodes."""
        try:
            import ray  # pylint: disable=import-outside-toplevel
            for actor in self.actors.values():
                ray.kill(actor)
        except Exception:  # pylint: disable=broad-except
            pass
        self.actors = {}


def floor_reserved(floor: float | None) -> dict[str, float]:
    """The reserved fractions (see `reserved_fractions`) of a machine whose rows are held back to keep `floor` of its
    RAM free: that part of the RAM and all the swap. Empty without a floor."""
    return {"ram": floor, "swap": 1.0} if floor else {}


def ram_reserved_fraction(atable: object) -> float | None:
    """Return the fraction of the RAM of this machine that the rows of `atable` may not use, or None."""
    return reserved_fractions(atable).get("ram")


def reserved_for_fraction(fraction: float, ram_total: float | None, swap_total: float | None) -> dict[str, float]:
    """The reserved fractions (see `reserved_fractions`) of a machine whose rows may use `fraction` of its RAM (more than 1:
    that much of the RAM and then the swap). Empty if there is no limit (0)."""
    if not fraction:
        return {}
    if fraction < 1:
        return {"ram": 1.0 - fraction, **({"swap": 1.0} if swap_total else {})}
    if swap_total and ram_total:
        left = 1.0 - (fraction - 1.0) * ram_total / swap_total
        return {"swap": left} if left > 0 else {}
    return {}


def reserved_fractions(atable: object) -> dict[str, float]:
    """Return the fractions of the RAM ("ram") and of the swap ("swap") of this machine that the rows of `atable` may
    not use, without the keys of what they may use entirely. Without ray, the limit is `ram_fraction` of the RAM (and
    the limit of the cgroup): it falls in the RAM, and then all the swap is beyond it, or, with a `ram_fraction` over
    1, in the swap. With ray, the limit is the floor of the machine (its `ram_floor` in the cluster CSV, else what
    `ram_fraction` leaves free). The limits of the cgroup (e.g., the container) of this process also count."""
    try:
        meter = enb.tables._ram_budget.MemoryMeter()
        swap_total = enb.tables._ram_budget.host_swap_total()
        ram_fraction = getattr(atable, "ram_fraction", 0)
        chosen = enb.parallel._limits.local_memory_fraction()  # set by the user while the stage runs
        if chosen is not None:
            ram_fraction = chosen
        with_ray = enb.parallel._ray.is_ray_enabled()
        floor = enb.tables._ram_gate.machine_floors().get(
            enb.parallel._ray.managed_head_ip(), enb.tables._ram_gate.floor_fraction(ram_fraction)) if with_ray else None
        if ram_fraction and not with_ray:
            limit = meter.target(ram_fraction)
            ram_limit, swap_limit = limit, max(0, limit - meter.host_total)
        else:
            ram_limit, swap_limit = meter.cgroup_limit, meter.cgroup_swap_limit
    except Exception:  # pylint: disable=broad-except
        return {}
    reserved = floor_reserved(floor)
    if ram_limit is not None and ram_limit < meter.host_total:
        reserved["ram"] = max(reserved.get("ram", 0.0), 1.0 - ram_limit / meter.host_total)
    if swap_limit is not None and swap_total and swap_limit < swap_total:
        reserved["swap"] = max(reserved.get("swap", 0.0), 1.0 - swap_limit / swap_total)
    if "ram" in reserved:
        reserved["swap"] = 1.0  # the limit falls in the RAM: all the swap is beyond it, and the RAM bar has the mark
    if not swap_total:
        reserved.pop("swap", None)
    return reserved
