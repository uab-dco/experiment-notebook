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
import rich
import rich.progress
import rich.panel
import rich.layout
import rich.console
import rich.progress_bar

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
        #: What the RAM dispatcher knows (see :func:`enb.ram_budget.dispatch_within_budget`), shown at the info level
        self.calibration = {}

        row_progress_column = _RowProgressColumn(self)
        elapsed_and_expected_column = _ElapsedAndExpectedColumn(self)
        chunk_progress_column = _JobsProgressColumn(self)
        self.row_progress_bar = _RowProgressBar(self)

        # Define the upper and lower progress rows
        self.upper_progress = rich.progress.Progress(
            rich.progress.SpinnerColumn(style=self.style_spinner),
            row_progress_column,
            _SeparatorColumn(self, width=1),
            self.row_progress_bar,
        )
        self.lower_progress = rich.progress.Progress(
            _SeparatorColumn(self, width=1),
            chunk_progress_column,
            _SeparatorColumn(self, width=1),
            elapsed_and_expected_column,
        )

        # Create the tasks that keep track of the completed rows and chunks
        self.row_task_id = self.upper_progress.add_task("Rows", total=self.row_count, pulse=False)
        self.row_task = [t for t in self.upper_progress.tasks if t.id == self.row_task_id][0]
        self.chunk_task_id = self.lower_progress.add_task(f"Chunk", total=None if self.adaptive else math.ceil(
            self.row_count / self.chunk_size) if self.chunk_size else 0)
        self.chunk_task = [t for t in self.lower_progress.tasks if t.id == self.chunk_task_id][0]

        # Fix some column widths for a visually pleasant distribution
        first_column_width = max(
            len(rich.text.Text.from_markup(row_progress_column.get_render_str()).plain),
            len(rich.text.Text.from_markup(chunk_progress_column.get_render_str()).plain))
        row_progress_column.width = first_column_width
        chunk_progress_column.width = first_column_width

        # Display the progress rows one above the other; with the info level, a third one with the calibration
        # of the RAM dispatcher and the use of the RAM and the disk
        rows = [self.upper_progress, self.lower_progress]
        if enb.logger.level_active(enb.logger.level_info.name):
            self.calibration_progress = rich.progress.Progress(_SeparatorColumn(self, width=1),
                                                               _CalibrationColumn(self))
            self.calibration_progress.add_task("Calibration", total=None)
            rows.append(self.calibration_progress)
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
        self.panel = rich.panel.Panel(
            self.group,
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
    def activity(self, name):
        """Context manager: show `name` (a short gerund, e.g. "saving") centered in the jobs bar instead of
        the running/allowed jobs count, for as long as the block runs. Use this around a step that makes the
        main process busy with something that is not row computation (no jobs running, so the bar would
        otherwise show e.g. "0/12" and look idle), such as writing a checkpoint to persistence. Restores the
        previous activity (usually None) on exit, even if the block raises.
        """
        previous = self.current_activity
        self.current_activity = name
        try:
            yield
        finally:
            self.current_activity = previous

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
        self.row_progress_bar.total = self.row_count
        self.row_progress_bar.completed = self.row_task.completed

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


def labeled_bar(tracker, width, filled, label):
    """Return the markup of a bar `width` characters wide with its first `filled` characters in the filled style
    and `label` in its center (e.g. ' 24/36 ' or ' 34% ')."""
    label = label[:width]
    label_start = (width - len(label)) // 2
    bar_str = ""
    for position in range(width):
        if label_start <= position < label_start + len(label):
            style, char = tracker.style_text_completed, label[position - label_start]
        else:
            style = tracker.style_bar_complete if position < filled else tracker.style_bar_incomplete
            char = "━"
        bar_str += f"[{style}]{char}[/{style}]"
    return bar_str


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

    def __init__(self, progress_tracker: ProgressTracker, width: int = 0):
        rich.progress.TextColumn.__init__(self, "")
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
    """The extra row of the info level: `Scale : xN` (the effective RAM scale of the dispatcher), aligned with the
    first column of the rows above, followed by three bars as wide as the jobs bar, with the percentage inside them
    like the jobs count: the RAM used, the swap used and the disk used (of the file system of the project root).
    If the terminal is too narrow, the scale text is shortened, then the bars become numbers."""

    #: Bars with a label to the left, in this order: key of the usage, label
    BARS = (("ram", "RAM:"), ("swap", "Swap:"), ("disk", "Disk:"))

    def scale_text(self, short=False):
        """Text with the effective scale: the larger of min_ram_scale and what is measured."""
        calibration = self.progress_tracker.calibration
        minimum = getattr(self.progress_tracker.atable, "min_ram_scale", 1.0) or 0.0
        factor = calibration.get("factor", 1.0)
        measured = minimum * factor
        assumed = enb.ram_budget.UNMEASURED_BIG_ROW_SCALE * minimum if calibration.get("big_running") \
            and not calibration.get("big_completed") else 0.0
        effective = max(minimum, measured, assumed)
        # "Scale :" has the colon of the "Rows  :" and "Jobs  :" labels of the rows above
        label = "Scale :"
        if not calibration:
            return f"{label} x{minimum:g} (min)"
        if short:
            return f"{label} x{effective:.1f}"
        text = f"{label} x{effective:.1f} = max(min {minimum:g}, measured "
        text += f"{measured:.1f}" if factor > 1 else "-"
        if assumed:
            text += f", assumed {assumed:.1f}"
        text += ")"
        if calibration.get("row_overhead", 0) >= enb.ram_budget.MIN_ROW_OVERHEAD_BYTES:
            text += f" +{format_bytes(calibration['row_overhead'])}/row"
        text += f", {calibration.get('big_running', 0)} big rows"
        text += f", {calibration.get('started', 0)} started"
        if calibration.get("held"):
            text += ", holding"
        return text

    @staticmethod
    def fractions(usage):
        """The used fraction (0 to 1) of the RAM, the swap and the disk, None if unknown (or no swap)."""
        def fraction(used, total):
            return None if used is None or not total else min(1.0, max(0.0, used / total))
        return dict(ram=fraction(usage["ram_used"], usage["ram_total"]),
                    swap=fraction(usage["swap_used"], usage["swap_total"]),
                    disk=fraction(usage["disk_used"], usage["disk_total"]))

    def bars_text(self, usage, bars):
        """Text with the RAM, swap and disk used: bars with the percentage inside (or, if bars is False, only the
        percentages)."""
        tracker = self.progress_tracker
        fractions = self.fractions(usage)
        parts = []
        for key, label in self.BARS:
            value = fractions[key]
            percentage = "-" if value is None else f"{100 * value:.0f}%"
            if bars:
                width = tracker.jobs_bar_width()
                bar = labeled_bar(tracker, width, round(width * (value or 0)), f" {percentage} ")
                parts.append(f"[{tracker.style_text_label}]{label}[/{tracker.style_text_label}] {bar}")
            else:
                parts.append(f"{label} {percentage}")
        separator = f" [{tracker.style_text_separator}]|[/{tracker.style_text_separator}] "
        return separator.join(parts)

    def candidates(self, usage):
        """The texts that can be shown, from the fullest to the shortest."""
        separator = f" [{self.progress_tracker.style_text_separator}]|[/{self.progress_tracker.style_text_separator}] "
        return [
            separator.join([self.scale_text(), self.bars_text(usage, True)]),
            separator.join([self.scale_text(short=True), self.bars_text(usage, True)]),
            separator.join([self.scale_text(short=True), self.bars_text(usage, False)]),
            self.scale_text(short=True)]

    def get_render_str(self) -> str:
        usage = system_usage()
        try:
            width = max(10, self.progress_tracker.console.width - 6)
        except AttributeError:
            width = 80
        chosen = None
        for chosen in self.candidates(usage):
            if len(rich.text.Text.from_markup(chosen).plain) <= width:
                break
        return f"[{self.progress_tracker.style_text_label}]{chosen}[/{self.progress_tracker.style_text_label}]"


class _ElapsedAndExpectedColumn(_ProgressTextColumn):
    """Display the total elapsed and expected times.
    """

    def get_render_str(self) -> str:
        render_str = (f"[{self.progress_tracker.style_text_total}]"
                      f"{self.seconds_to_time_str(self.chunk_task.elapsed, markup=True)}"
                      f"[/{self.progress_tracker.style_text_total}]")
        if self.row_task.time_remaining:
            render_str += (f" [{self.progress_tracker.style_text_separator}]"
                           f"+~[/{self.progress_tracker.style_text_separator}] "
                           f"[{self.progress_tracker.style_text_total}]"
                           f"{self.seconds_to_time_str(self.row_task.time_remaining, markup=True)}"
                           f"[/{self.progress_tracker.style_text_total}]")
        return render_str


class _JobsProgressColumn(_ProgressTextColumn):
    """Displays a small bar with the fraction of the jobs that can run at the same time (the allowed CPUs)
    that are running now, with the label "running/allowed" in its center, as wide as the completed/total
    row count of the row above (or wider if the label does not fit), and the speed in rows per second,
    if available. While the tracker has a `current_activity` (see :meth:`ProgressTracker.activity`), that
    short gerund is shown centered instead of the running/allowed count, so a step with no running jobs
    (e.g. writing a checkpoint) does not look idle.
    """

    def get_render_str(self) -> str:
        tracker = self.progress_tracker
        bar_width = tracker.jobs_bar_width()
        if tracker.current_activity:
            filled = 0
            label = f" {tracker.current_activity} "[:bar_width]
        else:
            filled = round(bar_width * tracker.running_jobs / tracker.max_jobs)
            if tracker.running_jobs > 0:
                filled = max(1, filled)
            # The bar, with the "running/allowed" label in its center
            label = f" {tracker.running_jobs}/{tracker.max_jobs} "
        bar_str = labeled_bar(tracker, bar_width, filled, label)
        render_str = (f"[{tracker.style_text_label}]Jobs"
                      f"[/{tracker.style_text_label}]  "
                      f"[{tracker.style_text_separator}]"
                      f":[/{tracker.style_text_separator}] "
                      f"{bar_str} ")

        # Add extra spaces so that any row count up to 5 digits generates the same width as the row above
        render_str += " " * 2 * (5 - len(str(self.row_task.total)))

        # Add the speed, if available, in a fixed-width, right-aligned field
        speed_str = ""
        if self.row_task.speed:
            speed_str = ((f"[{tracker.style_text_unit}]+[/{tracker.style_text_unit}]"
                          if not self.row_task.finished else "") +
                         f"[{tracker.style_text_speed}]{self.row_task.speed:.2f}[/{tracker.style_text_speed}]"
                         f"[{tracker.style_text_unit}] rows/s[/{tracker.style_text_unit}]")
        render_str += _right_align(speed_str, _RIGHT_FIELD_WIDTH)
        return render_str


class _RowProgressBar(rich.progress.BarColumn):
    """Display a progress bar based on the current row completion and total row count.
    """

    def __init__(self, progress_tracker: ProgressTracker):
        super().__init__(bar_width=None)
        self.progress_tracker = progress_tracker
        self.complete_style = progress_tracker.style_bar_complete
        self.finished_style = progress_tracker.style_bar_finished
        self.style = progress_tracker.style_bar_incomplete
        self.pulse_style = "#0000ff"

    def render(self, task):
        return super().render(self.progress_tracker.row_task)


class _SeparatorColumn(_ProgressTextColumn):
    """Display an empty string.
    """

    def get_render_str(self) -> str:
        return ""
