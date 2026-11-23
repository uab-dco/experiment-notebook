#!/usr/bin/env python3
"""Tools to display live progress of ATable instances based on the rich library.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2024/01/01"

import os
import shutil
import time
import math
import inspect
import collections
import contextlib
import threading
import weakref
import rich
import rich.progress
import rich.panel
import rich.layout
import rich.console
import rich.progress_bar
import rich.measure
import rich.table
import rich.text

import enb.experiment
from .config import options
from .config.aini import managed_attributes


def is_progress_enabled():
    """Return True if and only if all conditions for displaying progress are met:
    - verbose being level 1 (verbose) or 2 (info)
    - disable_progress_bar is set to False
    """
    return options.verbose in (1, 2) and not options.disable_progress_bar


class _ClassProperty:
    """Read-only property of the class (`Class.name`). Chaining @classmethod and @property does not work
    in Python 3.13 and later: the attribute would be a bound method instead of the value, and the logger
    would silently stop using the console of the live progress panel, leaving stale panel lines on the screen.
    Instances are not affected: they define their own attribute of the same name.
    """

    def __init__(self, fget):
        self.fget = fget
        self.__doc__ = fget.__doc__

    def __get__(self, instance, owner=None):
        return self.fget(owner if owner is not None else type(instance))


@managed_attributes
class ProgressTracker(rich.live.Live):
    """Keep track of the progress of an ATable's (incl. Experiments') get_df.
    """
    # Style for the panel border surrounding each progress track
    style_border = "#adadad bold"

    # Style for the completed portion of the progress bar while it's being filled
    style_bar_complete = "#9b5ccb bold"
    # Style for the incomplete portion of the progress bar
    style_bar_incomplete = "#252525"
    # Style for the dim line of the CPU, RAM, swap and disk bars, over which their filled part is drawn
    style_bar_track = "#5a5a5a"
    # Style for the bar once the task is finished
    style_bar_finished = "#f3ac05"

    # Style for the panel title when the instance being tracked is an enb.sets.FilePropertiesTable subclass
    style_title_dataset = "#45e193"
    # Style for the panel title when the instance being tracked is an enb.experiment.Experiment subclass
    style_title_experiment = "#13bf00"
    # Style for the panel title when the instance being tracked is an enb.aanalysis.Analyzer subclass
    style_title_analyzer = "#1990ff"
    # Style for the panel title when the instance being tracked is an enb.aanalysis.AnalyzerSummary subclass
    style_title_summary = "#23cfff"
    # Style for the panel title when the instance being tracked is any other type of enb.atable.ATable instance
    style_title_atable = "#9b59ff"
    # Style for the panel title when the instance being tracked is not an enb.atable.ATable subclass
    style_title_other = "#cdabff"

    # Style for the text labels (e.g., "Rows", "Jobs")
    style_text_label = "#787878"
    # Style for the text separators (e.g., ":", "/")
    style_text_separator = "#505050"
    # Style for the text indicating units or scale (e.g., "s", "%")
    style_text_unit = "#707070"
    # Style for the text displaying the number of completed elements
    style_text_completed = "#bcbcbc bold"
    # Style for the text displaying the total number of elements
    style_text_total = "#bcbcbc"
    # Style for the text displaying speed
    style_text_speed = "#bcbcbc"
    # Style for the text displaying completion percentage
    style_text_percentage = "#bcbcbc"
    # Style for text displaying time values (not units)
    style_text_time = "#bcbcbc"

    # Style for the spinner
    style_spinner = "#9b5ccb bold"

    # Keep references to the current ProgressTracker instances in a LIFO
    _current_instance_stack = collections.deque()

    def __init__(self, atable, row_count: int, chunk_size: int):
        """
        :param atable: ATable subclass instance for which the progress is to be tracked
        :param row_count: total number of rows that need to be computed
        :param chunk_size: chunk size (any non-positive number
          is also interpreted as a chunk size equal to row_count). If None, the chunk size is
          adaptive: the number of chunks is not known in advance, only the rows and the number of completed
          chunks are shown, and complete_chunk must be called with the number of rows of the chunk.
        """
        self.atable = atable
        self.row_count = row_count
        self.adaptive = chunk_size is None
        self.chunk_size = None if self.adaptive else min(row_count, chunk_size if chunk_size > 0 else row_count)
        self._rows_in_completed_chunks = 0
        cpu_limit = enb.config.options.cpu_limit
        #: Number of jobs that can run at the same time, and number of jobs currently running (an estimate)
        self.max_jobs = cpu_limit if cpu_limit and cpu_limit > 0 else (os.cpu_count() or 1)
        self._max_jobs_checked_at = 0
        self.running_jobs = 0
        #: Short gerund (e.g. "saving") shown in the jobs bar instead of the running/allowed jobs count while
        #: the main process is known to be busy with something that is not row computation (see :meth:`activity`).
        self.current_activity = None
        #: What is being processed during the current activity (e.g. "1000 rows"), shown next to the CPU use
        self.current_detail = None
        #: With a ray cluster with remote nodes, what each node is doing (see `_NodesThread`), the head first
        self.nodes = []
        #: What the RAM dispatcher knows (see :func:`enb.ram_budget.dispatch_within_budget`), shown at the info level
        self.calibration = {}

        row_progress_column = _RowProgressColumn(self)
        chunk_progress_column = _JobsProgressColumn(self)
        self.row_progress_bar = _RowProgressBar(self)

        # Define the upper and lower progress rows
        self.upper_progress = rich.progress.Progress(
            rich.progress.SpinnerColumn(style=self.style_spinner),
            row_progress_column,
            _SeparatorColumn(self, width=1),
            self.row_progress_bar,
            expand=True,
        )
        self.lower_progress = rich.progress.Progress(
            _SeparatorColumn(self, width=1),
            chunk_progress_column,
            expand=True,
        )

        # Create the tasks that keep track of the completed rows and chunks
        self.row_task_id = self.upper_progress.add_task("Rows", total=self.row_count, pulse=False)
        self.row_task = [t for t in self.upper_progress.tasks if t.id == self.row_task_id][0]
        self.chunk_task_id = self.lower_progress.add_task(f"Chunk", total=None if self.adaptive else math.ceil(
            self.row_count / self.chunk_size) if self.chunk_size else 0)
        self.chunk_task = [t for t in self.lower_progress.tasks if t.id == self.chunk_task_id][0]

        # Fix some column widths for a visually pleasant distribution
        first_column_width = len(rich.text.Text.from_markup(row_progress_column.get_render_str()).plain)
        row_progress_column.width = first_column_width
        self.first_column_width = first_column_width

        # Display the rows bar; with the info level, below it the jobs and CPU row, and the row with the
        # scale of the RAM dispatcher and the use of the RAM, the swap and the disk
        rows = [self.upper_progress]
        if enb.logger.level_active(enb.logger.level_info.name):
            rows.append(self.lower_progress)
            scale_column = _CalibrationColumn(self, width=first_column_width)
            self.calibration_progress = rich.progress.Progress(
                _SeparatorColumn(self, width=1), scale_column, _SeparatorColumn(self, width=1), _UsageBarsColumn(self),
                expand=True)
            self.calibration_progress.add_task("Calibration", total=None)
            rows.append(self.calibration_progress)
            rows.append(_NodeBlocks(self))
        self.group = rich.console.Group(*rows)

        title = (f"[{self._instance_to_title_style(atable)}]"
                 f"{atable.__class__.__name__}"
                 f"[/{self._instance_to_title_style(atable)}]")

        # Display the caller information for info and higher verbose level
        if enb.logger.level_active(enb.logger.level_info.name):
            for record in inspect.stack():
                if os.path.dirname(record.filename).startswith(os.path.dirname(__file__)):
                    continue
                title += (f"[not bold][{enb.logger.style_info}]"
                          f" < {os.path.basename(record.filename)}:{record.lineno}"
                          f"[/{enb.logger.style_info}][/not bold]")
                break

        # Combine all widgets into a single renderable for this progress tracker
        self.panel = _TimedPanel(
            self.group,
            self,
            title=title,
            title_align="left",
            expand=True,
            border_style=self.style_border)

        # Force live progress report if requested via CLI or .ini files
        super().__init__(
            self.panel,
            console=rich.console.Console(
                force_terminal=True,
                force_interactive=True)
            if enb.config.options.force_live_progress else None)

        # Keep track of current instances so that the console of the most recent progress can be employed
        ProgressTracker._current_instance_stack.append(self)

        # With a ray cluster, the nodes are read in the background and shown at the info level
        self._nodes_thread = None
        if enb.logger.level_active(enb.logger.level_info.name) and enb.parallel_ray.is_ray_enabled():
            self._nodes_thread = _NodesThread(self)
            self._nodes_thread.start()

    def stop(self):
        """Stop the live display and the reading of the nodes."""
        if getattr(self, "_nodes_thread", None) is not None:
            self._nodes_thread.stopped.set()
        super().stop()

    def complete_chunk(self, rows=None):
        """Add 1 to the number of completed chunks if a chunk task has been defined.

        :param rows: number of rows of the completed chunk (needed if the chunk size is adaptive).
        """
        if rows is not None:
            self._rows_in_completed_chunks += rows
        if self.chunk_task_id is not None:
            self.lower_progress.advance(self.chunk_task_id)

    def update_calibration(self, calibration):
        """Set what the RAM dispatcher knows (a dict, see `enb.ram_budget.dispatch_within_budget`), shown at the info
        level. Called by the dispatcher, a couple of times per second at most."""
        self.calibration = dict(calibration)

    def jobs_bar_width(self):
        """Width in characters of the jobs bar: that of the completed/total rows count of the row above,
        or more if the label with the number of jobs does not fit in it."""
        return max(2 * len(str(self.row_task.total)) + 1, 2 * len(str(self.max_jobs)) + 7)

    def update_running_jobs(self, running_jobs):
        """Set the number of jobs (rows being computed) that are running at this moment, shown in the
        jobs bar. It is capped to the number of jobs that can run at the same time.
        """
        self._refresh_max_jobs()
        self.running_jobs = max(0, min(self.max_jobs, running_jobs))

    #: Seconds between two queries of the number of CPUs of the ray cluster
    MAX_JOBS_REFRESH_SECONDS = 2

    def _refresh_max_jobs(self):
        """With ray, the number of jobs that can run at the same time is the number of CPUs of the whole cluster
        (the head and the remote nodes, which may join after the table started), not those of this host."""
        now = time.time()
        if now - self._max_jobs_checked_at < self.MAX_JOBS_REFRESH_SECONDS:
            return
        self._max_jobs_checked_at = now
        cluster_cpus = enb.parallel_ray.cluster_cpu_count()
        if cluster_cpus:
            self.max_jobs = cluster_cpus

    @contextlib.contextmanager
    def activity(self, name, detail=None):
        """Context manager: show `name` (a short gerund, e.g. "saving") centered in the jobs bar instead of
        the running/allowed jobs count, for as long as the block runs, and `detail` (e.g. "1000 rows") next to
        the CPU use. Use this around a step that makes the main process busy with something that is not row
        computation (no jobs running, so the bar would otherwise show e.g. "0/12" and look idle), such as
        writing a checkpoint to persistence. Restores the previous activity (usually None) on exit, even if
        the block raises.
        """
        previous = self.current_activity, self.current_detail
        self.current_activity, self.current_detail = name, detail
        try:
            yield
        finally:
            self.current_activity, self.current_detail = previous

    def update_chunk_completed_rows(self, chunk_completed_rows):
        """Set the number of rows completed for the current chunk.
        """
        if self.adaptive:
            previously_completed = self._rows_in_completed_chunks
        else:
            previously_completed = self.chunk_task.completed * self.chunk_size \
                if self.chunk_task is not None else 0
        self.upper_progress.update(
            self.row_task_id,
            completed=previously_completed + chunk_completed_rows)

    @property
    def chunk_count(self):
        """Get the number of chunks defined for this progress tracking stage, or None
        if the chunk size is adaptive (the number is not known in advance).
        """
        if self.adaptive:
            return None
        return math.ceil(self.row_count / self.chunk_size) if self.chunk_size else 0

    @_ClassProperty
    def console(cls):
        """Return the console instance for the current instance (the only live instance) of ProgressTracker,
        or None if none are available. Instances have their own `console` attribute (set by rich.live.Live).
        """
        try:
            return ProgressTracker._current_instance_stack[-1].console
        except IndexError:
            return None

    def _instance_to_title_style(self, instance):
        """Return the current configured title style for the
        type of the instance whose progress is being tracked.
        """
        if isinstance(instance, enb.experiment.Experiment):
            return self.style_title_experiment
        if isinstance(instance, enb.sets.FilePropertiesTable):
            return self.style_title_dataset
        if isinstance(instance, enb.aanalysis.Analyzer):
            return self.style_title_analyzer
        if isinstance(instance, enb.aanalysis.AnalyzerSummary):
            return self.style_title_summary
        if isinstance(instance, enb.atable.ATable):
            return self.style_title_atable
        return self.style_title_other

    def __del__(self):
        last = ProgressTracker._current_instance_stack.pop()
        if last is not self:
            enb.logger.warn(
                "Warning! The ProgressTracker instance stack seems not not be in the right order.")


#: Seconds during which the readings of the RAM, swap and disk of the calibration row are reused
_USAGE_CACHE_SECONDS = 1.0
_usage_cache = {"time": 0.0, "value": None}


def system_usage(project_root=None, now=None):
    """Return a dict with the use of the memory and the disk, read at most once per _USAGE_CACHE_SECONDS: ram_total,
    ram_used (total minus available), swap_total, swap_used (bytes) of the machine (inside a container, the
    host's: /proc/meminfo is not virtualized) and disk_total, disk_used, disk_free (bytes) of the file system of the
    project root. Values that cannot be read are None."""
    now = time.time() if now is None else now
    if _usage_cache["value"] is not None and now - _usage_cache["time"] < _USAGE_CACHE_SECONDS:
        return _usage_cache["value"]
    usage = dict(ram_total=None, ram_used=None, swap_total=None, swap_used=None,
                 disk_total=None, disk_used=None, disk_free=None)
    try:
        import psutil  # pylint: disable=import-outside-toplevel
        memory, swap = psutil.virtual_memory(), psutil.swap_memory()
        usage.update(ram_total=memory.total, ram_used=memory.total - memory.available,
                     swap_total=swap.total, swap_used=swap.used)
    except Exception:  # pylint: disable=broad-except
        pass
    try:
        disk = shutil.disk_usage(project_root or options.project_root)
        usage.update(disk_total=disk.total, disk_used=disk.used, disk_free=disk.free)
    except (OSError, TypeError):
        pass
    _usage_cache.update(time=now, value=usage)
    return usage


def format_bytes(size):
    """Short text of a number of bytes, e.g. '512M', '22G', '3.6T' (binary units)."""
    size = float(size)
    for unit in "BKMGT":
        if abs(size) < 1024 or unit == "T":
            return f"{size:.0f}{unit}" if abs(size) >= 10 or unit == "B" else f"{size:.1f}{unit}"
        size /= 1024


def segmented_bar(width, segments, styles):
    """Return the markup of a bar `width` characters wide: consecutive segments, each filled in proportion to its
    fraction of the whole (a list of fractions in [0, 1] summing up to at most 1) with the style at the same position
    of `styles`, then the empty rest (style `styles[-1]`). A segment that is not zero gets at least one character."""
    cells = []
    for fraction, style in zip(segments, styles):
        count = round(width * min(max(fraction, 0.0), 1.0))
        if fraction > 0 and count == 0:
            count = 1
        cells += [style] * count
    cells = cells[:width] + [styles[-1]] * max(0, width - len(cells))
    return "".join(f"[{style}]{'━' if style != styles[-1] else '─'}[/{style}]" for style in cells)


#: Colors of the "heat" of a bar, from empty to full: (fraction, (r, g, b)), blue, green (half), orange, red
HEAT_STOPS = ((0.0, (63, 127, 255)), (0.5, (47, 208, 79)), (0.75, (255, 159, 28)), (1.0, (255, 59, 48)))


def heat_style(fraction):
    """Return the style (color) of the filled part of a bar that is `fraction` (0 to 1) full: blue when empty,
    green at half, then orange and red when full, interpolated, so that the color tells how hot the resource is."""
    fraction = min(1.0, max(0.0, fraction))
    for (start, color_start), (stop, color_stop) in zip(HEAT_STOPS, HEAT_STOPS[1:]):
        if fraction <= stop:
            t = (fraction - start) / (stop - start)
            red, green, blue = (round(a + t * (b - a)) for a, b in zip(color_start, color_stop))
            return f"#{red:02x}{green:02x}{blue:02x} bold"
    return "#{:02x}{:02x}{:02x} bold".format(*HEAT_STOPS[-1][1])


def labeled_bar(tracker, width, filled, label, fill_style=None, track=False):
    """Return the markup of a bar `width` characters wide with its first `filled` characters in the filled style
    (`fill_style`, by default that of the tracker) and `label` centered in it (e.g. ' 24/36 ' or ' 34% ').
    With `track`, the rest of the bar is a dim thin line, so that the whole width of the bar is visible."""
    fill_style = fill_style or tracker.style_bar_complete
    label = label[:width]
    label_start = (width - len(label)) // 2
    bar_str = ""
    for position in range(width):
        if label_start <= position < label_start + len(label):
            style, char = tracker.style_text_completed, label[position - label_start]
        elif position < filled:
            style, char = fill_style, "━"
        elif track:
            style, char = tracker.style_bar_track, "─"
        else:
            style, char = tracker.style_bar_incomplete, "━"
        bar_str += f"[{style}]{char}[/{style}]"
    return bar_str


def _flex_column():
    """Table column that takes all the width the other columns of the row leave."""
    return rich.table.Column(no_wrap=True, ratio=1)


#: Clock icon shown before the times (one cell wide)
TIME_ICON = "⏱"


class _TimedPanel(rich.panel.Panel):
    """Panel with the time elapsed in the top right corner of its border, as `⏱ 43.0s`."""

    def __init__(self, renderable, progress_tracker, **kwargs):
        super().__init__(renderable, **kwargs)
        self.progress_tracker = progress_tracker
        self.left_title = self.title

    def timed_title(self, width):
        """The title for a panel `width` characters wide: the left title and the elapsed time, with a line between."""
        tracker = self.progress_tracker
        left = rich.text.Text.from_markup(self.left_title)
        elapsed = tracker.chunk_task.elapsed or 0
        right = rich.text.Text(f"{TIME_ICON} {tracker.row_progress_bar.seconds_to_time_str(elapsed, markup=False)}",
                               style=tracker.style_text_time)
        # The border takes 2 characters on each side of the title, and the panel pads the title with 1 on each side
        gap = width - 6 - left.cell_len - right.cell_len
        if gap < 3:
            return left
        line = rich.text.Text(f" {self.box.top * (gap - 2)} ", style=self.border_style)
        return rich.text.Text.assemble(left, line, right)

    def __rich_console__(self, console, options):
        width = options.max_width if self.width is None else min(options.max_width, self.width)
        self.title = self.timed_title(width)
        yield from super().__rich_console__(console, options)


class _FlexRenderable:
    """Renderable that fills the width it is given: its markup is produced by `markup_for_width(width)`."""

    def __init__(self, markup_for_width, minimum=4):
        self.markup_for_width = markup_for_width
        self.minimum = minimum

    def __rich_console__(self, console, options):
        text = rich.text.Text.from_markup(self.markup_for_width(options.max_width))
        text.no_wrap, text.overflow = True, "crop"
        yield text

    def __rich_measure__(self, console, options):
        # The column takes the width that is left over, see FLEX_COLUMN
        return rich.measure.Measurement(self.minimum, self.minimum)


_cpu_state = {"time": 0.0, "value": None, "processes": {}}


def _ray_node_root(psutil):
    """The raylet process above this one (the root of the workers of this ray node), or this process."""
    process = psutil.Process()
    try:
        ancestor = process
        while ancestor is not None:
            if ancestor.name() == "raylet":
                return ancestor
            ancestor = ancestor.parent()
    except psutil.Error:
        pass
    return process


def cpu_usage(now=None, on_ray_node=False):
    """Return the fraction (0 to 1) of the CPU capacity of this machine that this process and all of its descendants
    (the workers) are using, measured since the previous call (read at most once per _USAGE_CACHE_SECONDS), or None
    if it cannot be read. Remote nodes of a cluster are not included here (see `node_sample`). With `on_ray_node`
    (a process started by ray on a node), the workers are those of the raylet that started it."""
    now = time.time() if now is None else now
    if _cpu_state["value"] is not None and now - _cpu_state["time"] < _USAGE_CACHE_SECONDS:
        return _cpu_state["value"]
    value = None
    try:
        import psutil  # pylint: disable=import-outside-toplevel
        known = _cpu_state["processes"]
        me = _ray_node_root(psutil) if on_ray_node else psutil.Process()
        current = {process.pid: process for process in [me] + me.children(recursive=True)}
        total = 0.0
        for pid, process in current.items():
            process = known.setdefault(pid, process)  # the object that has the baseline of the previous reading
            try:
                total += process.cpu_percent(None)
            except psutil.Error:
                pass
        for pid in set(known) - set(current):
            del known[pid]
        value = min(1.0, total / (100.0 * (psutil.cpu_count() or 1)))
    except Exception:  # pylint: disable=broad-except
        pass
    _cpu_state.update(time=now, value=value)
    return value


def node_sample(disk_path="/tmp"):
    """What a ray node reports to the head for the progress panel: the CPU used by the workers (a fraction of the
    capacity of the machine) and the usage of the memory and of the disk of `disk_path` (see `system_usage`)."""
    return dict(cpu=cpu_usage(on_ray_node=True), usage=system_usage(disk_path))


_node_monitor_class = []


def _get_node_monitor_class():
    """The ray actor class that samples a node (created on first use, as ray may not be started before)."""
    if not _node_monitor_class:
        import ray  # pylint: disable=import-outside-toplevel

        @ray.remote(num_cpus=0)
        class NodeMonitor:
            """Lives in a ray node and tells how busy it is."""

            def sample(self):
                import enb.progress  # pylint: disable=import-outside-toplevel,redefined-outer-name,reimported
                return enb.progress.node_sample()

        _node_monitor_class.append(NodeMonitor)
    return _node_monitor_class[0]


class _NodesThread(threading.Thread):
    """Daemon thread of a progress tracker that, every few seconds while the ray cluster has remote nodes, reads what
    each node is doing (see `enb.parallel_ray.nodes_snapshot`, and `node_sample` through one small actor per remote
    node) and sets it in `tracker.nodes` (the head first), or an empty list if there are no remote nodes. It only
    keeps a weak reference to the tracker, so it does not keep it alive."""

    #: Seconds between two readings
    PERIOD = 2.0
    #: Seconds to wait for the answers of the nodes
    TIMEOUT = 1.5

    def __init__(self, tracker):
        super().__init__(daemon=True, name="enb-progress-nodes")
        self.tracker = weakref.ref(tracker)
        self.stopped = threading.Event()
        self.actors = {}

    def run(self):
        try:
            while not self.stopped.wait(self.PERIOD):
                tracker = self.tracker()
                if tracker is None:
                    return
                try:
                    tracker.nodes = self.poll()
                except Exception as ex:  # pylint: disable=broad-except
                    enb.logger.debug(f"Cannot read the nodes for the progress panel: {ex!r}")
                del tracker
        finally:
            self.kill_actors()

    def poll(self):
        """Return the list of nodes (dicts, see `enb.parallel_ray.nodes_snapshot`) with their `cpu` and `usage`."""
        snapshot = enb.parallel_ray.nodes_snapshot()
        if not snapshot or len(snapshot) < 2:
            return []
        stats = self.remote_stats([node for node in snapshot if not node["head"]])
        for node in snapshot:
            if node["head"]:
                node.update(cpu=cpu_usage(), usage=system_usage())
            else:
                sample = stats.get(node["ip"]) or {}
                node.update(cpu=sample.get("cpu"), usage=sample.get("usage"))
        return snapshot

    def remote_stats(self, remote_nodes):
        """Return a dict ip -> `node_sample` of the nodes that answered in time."""
        import ray  # pylint: disable=import-outside-toplevel
        references = {}
        for node in remote_nodes:
            actor = self.actors.get(node["ip"])
            if actor is None:
                actor = self.actors[node["ip"]] = _get_node_monitor_class().options(
                    resources={f"node:{node['ip']}": 0.001}).remote()
            references[node["ip"]] = actor.sample.remote()
        if not references:
            return {}
        ready, _ = ray.wait(list(references.values()), num_returns=len(references), timeout=self.TIMEOUT)
        stats = {}
        for ip, reference in references.items():
            if reference in ready:
                try:
                    stats[ip] = ray.get(reference)
                except Exception:  # pylint: disable=broad-except
                    pass
        return stats

    def kill_actors(self):
        """Terminate the actors that sample the nodes."""
        try:
            import ray  # pylint: disable=import-outside-toplevel
            for actor in self.actors.values():
                ray.kill(actor)
        except Exception:  # pylint: disable=broad-except
            pass
        self.actors = {}


def usage_bars(tracker, usage, width, bars=(("ram", "RAM"), ("swap", "Swap"), ("disk", "Disk"))):
    """Return the markup of bars that share `width` characters with one space between them, for the RAM, the swap and
    the disk used in `usage` (see `system_usage`; values may be None): the label (e.g. "RAM: 18%") is inside each bar,
    which is filled in proportion to the usage with the color of its heat (blue, green, orange, red)."""
    def fraction(used, total):
        return None if used is None or not total else min(1.0, max(0.0, used / total))
    usage = usage or {}
    fractions = dict(ram=fraction(usage.get("ram_used"), usage.get("ram_total")),
                     swap=fraction(usage.get("swap_used"), usage.get("swap_total")),
                     disk=fraction(usage.get("disk_used"), usage.get("disk_total")))
    available = max(len(bars), width - (len(bars) - 1))
    base, extra = divmod(available, len(bars))
    parts = []
    for position, (key, label) in enumerate(bars):
        bar_width = base + (1 if position < extra else 0)
        value = fractions[key]
        percentage = "-" if value is None else f"{100 * value:.0f}%"
        text = f" {label}: {percentage} "
        if len(text) > bar_width:
            text = f" {percentage} "
        filled = 0 if not value else max(1, round(bar_width * value))
        parts.append(labeled_bar(tracker, bar_width, filled, text, None if value is None else heat_style(value),
                                 track=True))
    return " ".join(parts)


#: Visible width of the right-aligned field (percentage, speed) at the end of the rows and jobs lines
_RIGHT_FIELD_WIDTH = 17


def _right_align(markup, width):
    """Pad markup on the left with spaces so that its visible text is width characters wide."""
    visible = len(rich.text.Text.from_markup(markup).plain)
    return " " * max(0, width - visible) + markup


class _ProgressColumn:
    """Base class for progress columns that can consider both the row and the chunk progress.
    """

    def __init__(self, progress_tracker: ProgressTracker):
        super().__init__()
        self.progress_tracker = progress_tracker

    @property
    def chunk_task(self):
        return self.progress_tracker.chunk_task

    @property
    def row_task(self):
        return self.progress_tracker.row_task

    @property
    def chunk_size(self):
        return self.progress_tracker.chunk_size

    @property
    def chunk_count(self):
        return self.progress_tracker.chunk_count


class _ProgressTextColumn(_ProgressColumn, rich.progress.TextColumn):
    """Base class for progress columns that display text.
    """

    def __init__(self, progress_tracker: ProgressTracker, width: int = 0, table_column=None):
        rich.progress.TextColumn.__init__(self, "", table_column=table_column)
        self.progress_tracker = progress_tracker
        self.width = width

    def render(self, task):
        return rich.progress.Text.from_markup(f"{{:{self.width}s}}".format(self.get_render_str()))

    def get_render_str(self) -> str:
        raise NotImplemented

    def seconds_to_time_str(self, seconds: float, decimals=1, markup=True) -> str:
        """Convert the passed number of seconds to an HH:MM:SS format.
        :param seconds: the number of seconds (can be fractional)
        :param decimals: the number of decimals to which the number of seconds
          is rounded to.
        :param markup: if True, the values and units are surrounded by style markup tags.
        """
        seconds = round(seconds, decimals)
        second_fraction = seconds - int(seconds)
        minutes, seconds = divmod(int(seconds), 60)
        hours, minutes = divmod(minutes, 60)

        if markup is True:
            value_tag_start = f"[{self.progress_tracker.style_text_time}]"
            value_tag_end = f"[/{self.progress_tracker.style_text_time}]"
            unit_tag_start = f"[{self.progress_tracker.style_text_unit}]"
            unit_tag_end = f"[/{self.progress_tracker.style_text_unit}]"
        else:
            value_tag_start = ""
            value_tag_end = ""
            unit_tag_start = ""
            unit_tag_end = ""

        second_fraction_formatter = f"{{:.{decimals}f}}"

        return ((f"{value_tag_start}{hours:02d}{value_tag_end}{unit_tag_start}h{unit_tag_end} "
                 if hours else "")
                + (f"{value_tag_start}{minutes:02d}{value_tag_end}{unit_tag_start}m{unit_tag_end} "
                   if minutes else "")
                + (f"{value_tag_start}{seconds:02d}{value_tag_end}{unit_tag_start}s{unit_tag_end}"
                   if minutes or hours else
                   (f"{value_tag_start}{seconds}{value_tag_end}"
                    + (f"{unit_tag_start}s{unit_tag_end}" if decimals <= 0 else "")
                    + ((f"{value_tag_start}."
                        f"{second_fraction_formatter.format(second_fraction)[2:]}"
                        f"{value_tag_end}"
                        f"{unit_tag_start}s{unit_tag_end}")
                       if decimals > 0 else "")
                    ))
                )


class _RowProgressColumn(_ProgressTextColumn):
    """Display the completed and total rows and the completion percentage.
    """

    def get_render_str(self) -> str:
        # Add the completed and total number of rows
        total_row_digits = len(str(self.row_task.total))
        row_count_formatter = f"{{:0{total_row_digits}d}}"
        render_str = (f"[{self.progress_tracker.style_text_label}]"
                      f"Rows[/{self.progress_tracker.style_text_label}]"
                      f"  [{self.progress_tracker.style_text_separator}]"
                      f":[/{self.progress_tracker.style_text_separator}] "
                      f"[{self.progress_tracker.style_text_completed}]"
                      f"{row_count_formatter.format(self.row_task.completed)}"
                      f"[/{self.progress_tracker.style_text_completed}]"
                      f"[{self.progress_tracker.style_text_separator}]"
                      f"/[/{self.progress_tracker.style_text_separator}]"
                      f"[{self.progress_tracker.style_text_total}]"
                      f"{self.row_task.total}[/{self.progress_tracker.style_text_total}]"
                      f" ")

        # Add extra spaces so that any row count up to 5 digits generates the same width,
        # and so that the jobs bar below (which may be wider than the count) has the same width
        render_str += " " * 2 * (5 - total_row_digits)
        render_str += " " * (self.progress_tracker.jobs_bar_width() - (2 * total_row_digits + 1))

        # Add a fixed-width, right-aligned completion percentage
        percentage = 100 * self.row_task.completed / self.row_task.total if self.row_task.total else 0
        render_str += _right_align(
            f"[{self.progress_tracker.style_text_percentage}]{percentage:.1f}"
            f"[/{self.progress_tracker.style_text_percentage}]"
            f"[{self.progress_tracker.style_text_unit}]%[/{self.progress_tracker.style_text_unit}]",
            _RIGHT_FIELD_WIDTH)
        return render_str


class _CalibrationColumn(_ProgressTextColumn):
    """First cell of the scale row of the info level: `MScale:` and a bar with the effective RAM scale of the
    dispatcher (the larger of min_ram_scale and what is measured) in its center, as wide as the first column of
    the rows above. The bar grows logarithmically: 1x (the default) fills half of it, each doubling adds 1/8 of
    it, and it is full at 16x. Its color is the heat of its fill: green at 1x, blue below, orange and red above.
    """

    #: Number of doublings from 1x to a full bar (and from an empty bar to 1x)
    DOUBLINGS = 4
    #: Width of "MScale: ", before the bar
    LABEL_WIDTH = 8

    def effective_scale(self):
        """The larger of min_ram_scale, what is measured and what is assumed for a big row that did not finish."""
        calibration = self.progress_tracker.calibration
        minimum = getattr(self.progress_tracker.atable, "min_ram_scale", 1.0) or 0.0
        measured = minimum * calibration.get("factor", 1.0)
        assumed = enb.ram_budget.UNMEASURED_BIG_ROW_SCALE * minimum if calibration.get("big_running") \
            and not calibration.get("big_completed") else 0.0
        return max(minimum, measured, assumed)

    @classmethod
    def scale_fraction(cls, scale):
        """Fraction of the bar filled by a scale: logarithmic, 0.5 at 1x."""
        if scale <= 0:
            return 0.0
        return min(1.0, max(0.0, 0.5 + math.log2(scale) / (2 * cls.DOUBLINGS)))

    def get_render_str(self, width=None) -> str:
        tracker = self.progress_tracker
        width = width or self.width or 40
        bar_width = max(4, width - self.LABEL_WIDTH)
        scale = self.effective_scale()
        fraction = self.scale_fraction(scale)
        bar = labeled_bar(tracker, bar_width, round(bar_width * fraction), f" {round(scale, 1):g}x ",
                          heat_style(fraction))
        return (f"[{tracker.style_text_label}]MScale[/{tracker.style_text_label}]"
                f"[{tracker.style_text_separator}]:[/{tracker.style_text_separator}] {bar}")


class _UsageBarsColumn(_ProgressTextColumn):
    """Rest of the scale row: three bars that share the width, one space between them, for the RAM, the swap and
    the disk (of the project root) used. The label (e.g. "RAM: 18%") is inside each bar, which is filled in
    proportion to the usage with the color of its heat (blue, green, orange, red)."""

    #: Bars: key of the usage, label
    BARS = (("ram", "RAM"), ("swap", "Swap"), ("disk", "Disk"))
    DEFAULT_WIDTH = 80

    def __init__(self, progress_tracker, width=0):
        super().__init__(progress_tracker, width, table_column=_flex_column())

    def render(self, task):
        return _FlexRenderable(self.get_render_str, minimum=len(self.BARS) * 4)

    @staticmethod
    def fractions(usage):
        """The used fraction (0 to 1) of the RAM, the swap and the disk, None if unknown (or no swap)."""
        def fraction(used, total):
            return None if used is None or not total else min(1.0, max(0.0, used / total))
        return dict(ram=fraction(usage["ram_used"], usage["ram_total"]),
                    swap=fraction(usage["swap_used"], usage["swap_total"]),
                    disk=fraction(usage["disk_used"], usage["disk_total"]))

    def get_render_str(self, width=None) -> str:
        return usage_bars(self.progress_tracker, system_usage(), width or self.DEFAULT_WIDTH, self.BARS)


class _JobsProgressColumn(_ProgressTextColumn):
    """The jobs row of the info level: `Jobs  :` and a small bar with the fraction of the jobs that can run at the
    same time (the allowed CPUs) that are running now, with the label "running/allowed" in its center, as wide as
    the completed/total row count of the row above (or wider if the label does not fit); then, to the end of the
    row, a bar with the fraction of the CPU capacity of this machine that the experiment is using (this process and
    its workers), with the percentage in its center and the color of its heat. While the tracker has a
    `current_activity` (see :meth:`ProgressTracker.activity`), that short gerund is shown centered in the jobs bar
    instead of the running/allowed count, and its detail (e.g. "saving 1000 rows") next to the CPU percentage,
    so a step with no running jobs (e.g. writing a checkpoint) does not look idle.
    """

    DEFAULT_WIDTH = 80

    def __init__(self, progress_tracker, width=0):
        super().__init__(progress_tracker, width, table_column=_flex_column())

    def render(self, task):
        return _FlexRenderable(self.get_render_str)

    def get_render_str(self, width=None) -> str:
        tracker = self.progress_tracker
        width = width or self.DEFAULT_WIDTH
        bar_width = tracker.jobs_bar_width()
        # With remote nodes, this row is that of the head (the jobs and CPUs of the head), the others are below
        head = next((node for node in tracker.nodes if node["head"]), None) if len(tracker.nodes) > 1 else None
        running, allowed = (head["running"], head["cpus"]) if head else (tracker.running_jobs, tracker.max_jobs)
        if tracker.current_activity:
            filled = 0
            label = f" {tracker.current_activity} "[:bar_width]
        else:
            filled = round(bar_width * running / allowed) if allowed else 0
            if running > 0:
                filled = max(1, filled)
            # The bar, with the "running/allowed" label in its center
            label = f" {running}/{allowed} "
        bar_str = labeled_bar(tracker, bar_width, filled, label)
        render_str = (f"[{tracker.style_text_label}]{'head' if head else 'Jobs'}"
                      f"[/{tracker.style_text_label}]  "
                      f"[{tracker.style_text_separator}]"
                      f":[/{tracker.style_text_separator}] "
                      f"{bar_str} ")

        # The CPU bar takes the rest of the row
        cpu_width = width - (len("Jobs  : ") + bar_width + 1)
        if cpu_width >= 6:
            cpu = cpu_usage()
            label = f" CPU: {'-' if cpu is None else f'{100 * cpu:.0f}%'} "
            if tracker.current_activity and tracker.current_detail:
                with_detail = f" CPU: {'-' if cpu is None else f'{100 * cpu:.0f}%'} | " \
                              f"{tracker.current_activity} {tracker.current_detail} "
                if len(with_detail) <= cpu_width:
                    label = with_detail
            render_str += labeled_bar(tracker, cpu_width, 0 if not cpu else max(1, round(cpu_width * cpu)), label,
                                      None if cpu is None else heat_style(cpu), track=True)
        return render_str


class _RowProgressBar(_ProgressTextColumn):
    """The bar of the rows completed (to the end of the row), with the speed and the expected remaining time
    centered in it, e.g. `44029.73 rows/s  +⏱ 1m 02s` (the elapsed time is in the top right corner of the box)."""

    DEFAULT_WIDTH = 60

    def __init__(self, progress_tracker, width=0):
        super().__init__(progress_tracker, width, table_column=_flex_column())

    def render(self, task):
        return _FlexRenderable(self.get_render_str)

    def label(self):
        """The text in the center of the bar: speed (if known) and time expected to finish (if known)."""
        parts = []
        if self.row_task.speed:
            parts.append(f"{self.row_task.speed:.2f} rows/s")
        if self.row_task.time_remaining:
            parts.append(f"+{TIME_ICON} {self.seconds_to_time_str(self.row_task.time_remaining, markup=False)}")
        return " " + "  ".join(parts) + " " if parts else ""

    def get_render_str(self, width=None) -> str:
        tracker = self.progress_tracker
        width = width or self.DEFAULT_WIDTH
        task = self.row_task
        filled = round(width * task.completed / task.total) if task.total else 0
        if task.completed:
            filled = max(1, filled)
        return labeled_bar(tracker, width, filled, self.label(),
                           tracker.style_bar_finished if task.finished else None)


class _NodeBlocks:
    """The rows of the remote nodes of a ray cluster, below those of the head, two per node: its name, a jobs bar (the
    CPUs in use over those it has) and a CPU bar (what the workers of the node use of its capacity), and below, aligned
    with the bars of the scale row, its RAM, swap and disk bars. Nothing is shown until there are remote nodes."""

    def __init__(self, progress_tracker):
        self.progress_tracker = progress_tracker

    def lines(self, width):
        """The markup of the rows, for a panel `width` characters wide."""
        tracker = self.progress_tracker
        if len(tracker.nodes) < 2:
            return []
        lines = []
        indent = 2  # the leading separator column and the padding, as in the jobs and scale rows
        bar_width = tracker.jobs_bar_width()
        bars_start = tracker.first_column_width + 5  # where the bars of the scale row begin
        for node in (node for node in tracker.nodes if not node["head"]):
            label = f"{node['name'][:6]:<6}"
            allowed, running = node["cpus"], node["running"]
            filled = round(bar_width * running / allowed) if allowed else 0
            if running > 0:
                filled = max(1, filled)
            line = (f"{' ' * indent}[{tracker.style_text_label}]{label}[/{tracker.style_text_label}]"
                    f"[{tracker.style_text_separator}]:[/{tracker.style_text_separator}] "
                    + labeled_bar(tracker, bar_width, filled, f" {running}/{allowed} ") + " ")
            cpu_width = width - (indent + len("Jobs  : ") + bar_width + 1)
            if cpu_width >= 6:
                cpu = node.get("cpu")
                line += labeled_bar(tracker, cpu_width, 0 if not cpu else max(1, round(cpu_width * cpu)),
                                    f" CPU: {'-' if cpu is None else f'{100 * cpu:.0f}%'} ",
                                    None if cpu is None else heat_style(cpu), track=True)
            lines.append(line)
            if width - bars_start >= 12:
                lines.append(" " * bars_start + usage_bars(tracker, node.get("usage"), width - bars_start))
        return lines

    def __rich_console__(self, console, options):
        for line in self.lines(options.max_width):
            text = rich.text.Text.from_markup(line)
            text.no_wrap, text.overflow = True, "crop"
            yield text


class _SeparatorColumn(_ProgressTextColumn):
    """Display an empty string.
    """

    def get_render_str(self) -> str:
        return ""
