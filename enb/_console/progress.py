#!/usr/bin/env python3
"""The live box of the console that shows the progress of the get_df calls of the tables, based on the rich
library. It is a reporter of :mod:`enb._console.reporting`, where what it shows comes from.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2024/01/01"

from typing import TYPE_CHECKING
import math
import os
import shutil
import time
import inspect
import collections
import contextlib
import rich
import rich.progress
import rich.panel
import rich.layout
import rich.console
import rich.progress_bar
import rich.markup
import rich.measure
import rich.table
import rich.text

import enb.experiments
from . import reporting
from ..config import options
from ..config.aini import managed_attributes

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from typing import Any


def is_progress_enabled() -> bool:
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

    def __init__(self, fget: Callable[[type], Any]) -> None:
        self.fget = fget
        self.__doc__ = fget.__doc__

    def __get__(self, instance: object, owner: type | None = None):
        return self.fget(owner if owner is not None else type(instance))


class _RowView:
    """The rows of a TableProgress, as read by the columns of the box."""

    def __init__(self, progress: reporting.TableProgress) -> None:
        self.progress = progress

    completed = property(lambda self: self.progress.completed_rows)
    total = property(lambda self: self.progress.row_count)
    speed = property(lambda self: self.progress.speed)
    finished = property(lambda self: self.progress.finished)
    time_remaining = property(lambda self: self.progress.time_remaining)
    elapsed = property(lambda self: self.progress.elapsed)


@managed_attributes
class ConsoleReporter(rich.live.Live, reporting.Reporter):
    """The live box of the console with the progress of the get_df call of a table."""

    _ini_section = "enb.progress"

    # Style for the panel border surrounding each progress track
    style_border = "#adadad bold"

    # Style for the completed portion of the progress bar while it's being filled
    style_bar_complete = "#9b5ccb bold"
    # Style for the incomplete portion of the progress bar
    style_bar_incomplete = "#252525"
    # Style for the dim line of the CPU, RAM, swap and disk bars, over which their filled part is drawn
    # Style of the part of a bar that may not be used (reserved), and of the mark where it begins
    style_bar_reserved = "#b98a5e"
    style_bar_reserved_mark = "#e0ab78 bold"
    style_bar_track = "#5a5a5a"
    # Style for the bar once the task is finished
    style_bar_finished = "#f3ac05"

    # Style for the panel title when the instance being tracked is an enb.datasets.files.FilePropertiesTable subclass
    style_title_dataset = "#45e193"
    # Style for the panel title when the instance being tracked is an enb.experiments.Experiment subclass
    style_title_experiment = "#13bf00"
    # Style for the panel title when the instance being tracked is an enb.analysis.Analyzer subclass
    style_title_analyzer = "#1990ff"
    # Style for the panel title when the instance being tracked is an enb.analysis.AnalyzerSummary subclass
    style_title_summary = "#23cfff"
    # Style for the panel title when the instance being tracked is any other type of enb.tables.Table instance
    style_title_atable = "#9b59ff"
    # Style for the panel title when the instance being tracked is not an enb.tables.Table subclass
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

    # Keep references to the current ConsoleReporter instances in a LIFO
    _current_instance_stack = collections.deque()

    def __init__(self, progress: reporting.TableProgress) -> None:
        """
        :param progress: the :class:`enb._console.reporting.TableProgress` to show
        """
        #: The model with what is shown
        self.progress = progress
        self.row_task = _RowView(progress)
        atable = progress.table
        self._shown_rows = 0

        row_progress_column = _RowProgressColumn(self)
        chunk_progress_column = _JobsProgressColumn(self)
        self.row_progress_bar = _RowProgressBar(self)

        # Define the upper and lower progress rows
        self.upper_progress = rich.progress.Progress(
            rich.progress.SpinnerColumn(style=self.style_spinner),
            row_progress_column,
            self.row_progress_bar,
            expand=True,
        )
        self.lower_progress = rich.progress.Progress(
            _SeparatorColumn(self, width=1),
            chunk_progress_column,
            expand=True,
        )

        # The tasks that rich needs (what is shown is read from the model)
        self.row_task_id = self.upper_progress.add_task("Rows", total=progress.row_count, pulse=False)
        self.lower_progress.add_task("Chunk", total=None)

        # Display the rows bar and, below it, one line per host (this machine, and the remote nodes of a ray cluster)
        # with (with several hosts, its name and) all its bars: jobs, CPU, RAM, swap and disk. Once done, these lines
        # have the average jobs and CPU and the peak RAM of each host. With only one host, its line needs the info level
        lower = self.lower_progress
        if not enb.logger.level_active(enb.logger.level_info.name):
            lower = _WithSeveralHosts(progress, lower)
        self.group = rich.console.Group(self.upper_progress, lower, _NodeBlocks(self))

        title = (f"[{self._instance_to_title_style(atable)}]"
                 f"{atable.__class__.__name__}"
                 f"[/{self._instance_to_title_style(atable)}]")

        # Display the caller information for info and higher verbose level
        if enb.logger.level_active(enb.logger.level_info.name):
            for record in inspect.stack():
                if os.path.dirname(record.filename).startswith(enb.enb_installation_dir):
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
        ConsoleReporter._current_instance_stack.append(self)

    def on_start(self, progress: reporting.TableProgress) -> None:
        """Show the box: also what the nodes of a ray cluster do and, once it is done, the summary of what each host
        did."""
        progress.watch_nodes()
        progress.watch_summary()
        self.start()

    def on_change(self, progress: reporting.TableProgress) -> None:
        """The box reads the model when it is refreshed; rich only needs to know the rows (to stop the spinner)."""
        if progress.completed_rows != self._shown_rows:
            self._shown_rows = progress.completed_rows
            self.upper_progress.update(self.row_task_id, completed=progress.completed_rows)

    def on_stop(self, progress: reporting.TableProgress) -> None:
        """Stop the live display."""
        self.stop()
        if not self.console.is_terminal and not self.console.is_jupyter:
            self.console.line()  # rich leaves the line of the bottom border open: what follows must not join it

    def shows_host_names(self) -> bool:
        """True if the lines of the hosts start with the name of the host (several hosts)."""
        progress = self.progress
        if progress.stopped and progress.summary:
            return len(progress.summary) > 1 or len(progress.nodes) > 1
        return len(progress.nodes) > 1

    def row_counts(self, name: str | None = None, head: bool = True) -> tuple[int, int] | None:
        """(rows computed by a host, rows computed by all of them): that of the remote node `name`, or of this machine
        with `head` (all of them if `head` and there are no lines for remote nodes). None if rows are not counted."""
        progress = self.progress
        if not progress.counts_rows:
            return None
        hosts = progress.node_rows
        total = sum(host["rows"] for host in hosts)
        nodes = progress.nodes
        if len(nodes) < 2:
            return None  # a single computer: the count of the table says it all
        return next((node["rows"] for node in nodes if (node["head"] if head else node["name"] == name)), 0), total

    def summary_rows_labels(self, entry: Mapping[str, Any]) -> list[str] | None:
        """The labels of the rows of a host in the summary, the longest one first: rows computed there, their share of
        those of all the hosts and the failed ones. None with a single host, or if no row was computed or failed."""
        summary = self.progress.summary
        total = sum(other["rows"] for other in summary)
        if len(summary) < 2 or (not total and not any(other["failed_rows"] for other in summary)):
            return None
        rows = entry["rows"]
        share = f"{100 * rows / total if total else 0:.0f}%"
        failed = f" | {entry['failed_rows']} failed" if entry["failed_rows"] else ""
        return [f" Rows: {rows} ({share}){failed} ", f" {rows} ({share}){failed} ", f" {rows} {share}{failed} ",
                f" {rows} "]

    def summary_rows_width(self) -> int:
        """Width of the rows bar of the summary, the same for all the hosts, so that their bars line up."""
        labels = [self.summary_rows_labels(entry) for entry in self.progress.summary]
        return max((fitted_width(label[0]) for label in labels if label), default=0)

    def jobs_bar_width(self) -> int:
        """Width in characters of the jobs bar: it fits its label with up to 999/999 jobs (more digits if there can be
        more jobs)."""
        digits = max(3, len(str(self.progress.max_jobs)))
        return fitted_width(f" Jobs: {'9' * digits}/{'9' * digits} ")

    @_ClassProperty
    def console(cls) -> rich.console.Console | None:
        """Return the console instance for the current instance (the only live instance) of ConsoleReporter,
        or None if none are available. Instances have their own `console` attribute (set by rich.live.Live).
        """
        try:
            return ConsoleReporter._current_instance_stack[-1].console
        except IndexError:
            return None

    def _instance_to_title_style(self, instance: object) -> str:
        """Return the current configured title style for the
        type of the instance whose progress is being tracked.
        """
        if isinstance(instance, enb.experiments.Experiment):
            return self.style_title_experiment
        if isinstance(instance, enb.datasets.files.FilePropertiesTable):
            return self.style_title_dataset
        if isinstance(instance, enb.analysis.Analyzer):
            return self.style_title_analyzer
        if isinstance(instance, enb.analysis.AnalyzerSummary):
            return self.style_title_summary
        if isinstance(instance, enb.tables.Table):
            return self.style_title_atable
        return self.style_title_other

    def __del__(self) -> None:
        last = ConsoleReporter._current_instance_stack.pop()
        if last is not self:
            enb.logger.warn(
                "Warning! The ConsoleReporter instance stack seems not not be in the right order.")


def format_bytes(size: float) -> str:
    """Short text of a number of bytes, e.g. '512M', '22G', '3.6T' (binary units)."""
    size = float(size)
    for unit in "BKMGT":
        if abs(size) < 1024 or unit == "T":
            return f"{size:.0f}{unit}" if abs(size) >= 10 or unit == "B" else f"{size:.1f}{unit}"
        size /= 1024


def format_duration(seconds: float) -> str:
    """Short text of a time, e.g. '0.4ms', '85ms', '1.2s', '45s', '3m05s', '2h10m'."""
    if seconds < 0.9995:
        milliseconds = 1000 * seconds
        return f"{milliseconds:.0f}ms" if milliseconds >= 9.95 else f"{milliseconds:.1f}ms"
    if seconds < 59.5:
        return f"{seconds:.0f}s" if seconds >= 9.95 else f"{seconds:.1f}s"
    minutes, seconds = divmod(round(seconds), 60)
    if minutes < 60:
        return f"{minutes}m{seconds:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"


def segmented_bar(width: int, segments: Iterable[float], styles: Sequence[str]) -> str:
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


def heat_style(fraction: float) -> str:
    """Return the style (color) of the filled part of a bar that is `fraction` (0 to 1) full: blue when empty,
    green at half, then orange and red when full, interpolated, so that the color tells how hot the resource is."""
    fraction = min(1.0, max(0.0, fraction))
    for (start, color_start), (stop, color_stop) in zip(HEAT_STOPS, HEAT_STOPS[1:]):
        if fraction <= stop:
            t = (fraction - start) / (stop - start)
            red, green, blue = (round(a + t * (b - a)) for a, b in zip(color_start, color_stop))
            return f"#{red:02x}{green:02x}{blue:02x} bold"
    return "#{:02x}{:02x}{:02x} bold".format(*HEAT_STOPS[-1][1])


def labeled_bar(tracker: ConsoleReporter, width: int, filled: int, label: str, fill_style: str | None = None,
                reserved: int = 0) -> str:
    """Return the markup of a bar `width` characters wide: a dim thin outline (the track) whose first `filled`
    characters are a thick line in the filled style (`fill_style`, by default that of the tracker), with `label`
    centered in it (e.g. ' 24/36 ' or ' 34% '). The letters of the label follow the bar: they have the color of the
    fill where they are over the filled part and the color of the text labels where they are over the track.
    The last `reserved` characters are a part that may not be used (e.g., the RAM above the limit of the rows): where
    not filled, it is pale orange, and a `|` marks where it begins unless that would cover the label or its padding."""
    fill_style = fill_style or tracker.style_bar_complete
    label = label[:width]
    label_start = (width - len(label)) // 2
    limit = width - max(0, min(width, reserved))
    bar_str = ""
    for position in range(width):
        in_label = label_start <= position < label_start + len(label)
        if position < filled:
            style, char = fill_style, label[position - label_start] if in_label else "━"
        elif position >= limit:
            style, char = tracker.style_bar_reserved, label[position - label_start] if in_label else "─"
        else:
            style, char = (tracker.style_text_label, label[position - label_start]) if in_label \
                else (tracker.style_bar_track, "─")
        if position == limit and not in_label:
            style, char = tracker.style_bar_reserved_mark, "|"
        bar_str += f"[{style}]{char}[/{style}]"
    return bar_str


def _flex_column() -> rich.table.Column:
    """Table column that takes all the width the other columns of the row leave."""
    return rich.table.Column(no_wrap=True, ratio=1)


#: Clock icon shown before the times (one cell wide)
TIME_ICON = "⏱"


class _TimedPanel(rich.panel.Panel):
    """Panel with the time elapsed in the top right corner of its border, as `⏱ 43.0s`."""

    def __init__(self, renderable: rich.console.RenderableType, progress_tracker: ConsoleReporter, **kwargs) -> None:
        super().__init__(renderable, **kwargs)
        self.progress_tracker = progress_tracker
        self.left_title = self.title

    def timed_title(self, width: int) -> rich.text.Text:
        """The title for a panel `width` characters wide: the left title and the elapsed time, with a line between."""
        tracker = self.progress_tracker
        left = rich.text.Text.from_markup(self.left_title)
        elapsed = tracker.progress.elapsed
        right = rich.text.Text(f"{TIME_ICON} {tracker.row_progress_bar.seconds_to_time_str(elapsed, markup=False)}",
                               style=tracker.style_text_time)
        # The border takes 2 characters on each side of the title, and the panel pads the title with 1 on each side
        gap = width - 6 - left.cell_len - right.cell_len
        if gap < 3:
            return left
        line = rich.text.Text(f" {self.box.top * (gap - 2)} ", style=self.border_style)
        return rich.text.Text.assemble(left, line, right)

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        width = options.max_width if self.width is None else min(options.max_width, self.width)
        self.title = self.timed_title(width)
        yield from super().__rich_console__(console, options)


class _FlexRenderable:
    """Renderable that fills the width it is given: its markup is produced by `markup_for_width(width)`."""

    def __init__(self, markup_for_width: Callable[[int], str], minimum: int = 4) -> None:
        self.markup_for_width = markup_for_width
        self.minimum = minimum

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        text = rich.text.Text.from_markup(self.markup_for_width(options.max_width))
        text.no_wrap, text.overflow = True, "crop"
        yield text

    def __rich_measure__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.measure.Measurement:
        # The column takes the width that is left over, see FLEX_COLUMN
        return rich.measure.Measurement(self.minimum, self.minimum)


#: Bars of a host: key, label
HOST_BARS = (("jobs", "Jobs"), ("cpu", "CPU"), ("ram", "RAM"), ("swap", "Swap"), ("disk", "Disk"))
#: Bars of the summary of a host, shown once the computation is done: key, label
SUMMARY_BARS = (("jobs", "Avg. Jobs"), ("cpu", "Avg. CPU"), ("ram", "Peak RAM"))
#: Bar of the rows computed by a host, after the others (when rows are counted): filled with its share of all of them
ROWS_BAR = ("rows", "Rows")
#: The bars whose width fits their label; the others share the rest of the line
FITTED_BARS = ("jobs", "swap", "disk", "rows")
#: The bars that are dropped, in this order, from a line where they do not all fit
DROPPED_BARS = ("disk", "swap", "ram", "rows", "cpu")
#: Figure that the fitted bars (swap, disk) are as wide as: 100% still fits, with less padding
WIDEST_FIGURE = "99%"
#: Narrowest bar that shares the rest of the line; if the bars of a host do not fit, some are dropped (see
#: DROPPED_BARS)
MIN_BAR_WIDTH = 10
#: Width of the name of the host, shown before its bars with several hosts
HOST_NAME_WIDTH = 16


def fitted_width(label: str) -> int:
    """Width of a bar that fits `label`, with a little of the bar visible at each side."""
    return len(label) + 2


def usage_bars(tracker: ConsoleReporter, usage: Mapping[str, Any] | None, width: int,
               bars: Sequence[tuple[str, str]] = HOST_BARS, labels: Mapping[str, str | list[str]] | None = None,
               reserved: Mapping[str, float] | None = None, host: str | None = None) -> str:
    """Return the markup of bars that share `width` characters with one space between them, for the jobs and the CPU,
    RAM, swap and disk used in `usage` (see `enb._console.reporting.system_usage`, plus the keys `cpu`, a fraction, and `jobs`,
    a tuple (running, allowed); values may be None). The label (e.g. "RAM: 18%" or "Jobs: 7/24") is inside each bar,
    which is filled in proportion to the usage, with the color of its heat (blue, green, orange, red) except the jobs
    bar, which has the color of the rows bar. The jobs bar fits its longest label, and the swap and disk bars a label
    with a two-digit figure, the same whatever their value, so that the bars of every host line up (see `FITTED_BARS`);
    the others share the rest. `labels` maps keys to a preferred label, or a list of them in order of preference: the
    first one that fits is used. `reserved` maps keys to the fraction at the right end of that bar that may not be used
    (see `labeled_bar`), e.g. {"ram": 0.1}. `host` is markup of HOST_NAME_WIDTH characters (the name of a host)
    placed before the bars. The "rows" bar shows `usage["rows"]`, a tuple (rows of the host, rows of all the hosts)."""
    def fraction(used: float | None, total: float | None) -> float | None:
        return None if used is None or not total else min(1.0, max(0.0, used / total))
    usage = usage or {}
    cpu = usage.get("cpu")
    running, allowed = usage.get("jobs") or (0, 0)
    rows, all_rows = usage.get("rows") or (0, 0)
    fractions = dict(jobs=min(1.0, max(0.0, running / allowed)) if allowed and running is not None else None,
                     rows=fraction(rows, all_rows),
                     cpu=None if cpu is None else min(1.0, max(0.0, cpu)),
                     ram=fraction(usage.get("ram_used"), usage.get("ram_total")),
                     swap=fraction(usage.get("swap_used"), usage.get("swap_total")),
                     disk=fraction(usage.get("disk_used"), usage.get("disk_total")))
    def figure_of(key: str) -> str:
        if key == "jobs":
            return "-" if running is None else f"{running}/{allowed}"
        if key == "rows":
            return str(rows)
        return "-" if fractions[key] is None else f"{100 * fractions[key]:.0f}%"

    def preferred_labels(key: str) -> list[str]:
        preferred = (labels or {}).get(key) or []
        return [preferred] if isinstance(preferred, str) else list(preferred)

    # The width of swap and disk does not depend on their current value (neither over time nor between hosts): it fits
    # a two-digit figure, so that the bars of all the hosts start at the same column
    fitted = {key: fitted_width((preferred_labels(key) or [f" {label}: {WIDEST_FIGURE} "])[0])
              for key, label in bars if key in FITTED_BARS}
    if "rows" in fitted and not preferred_labels("rows"):
        # the same width for every count up to the number of rows of the table
        fitted["rows"] = fitted_width(f" Rows: {'9' * len(str(tracker.progress.row_count))} ")
    elif "rows" in fitted:
        fitted["rows"] = tracker.summary_rows_width()
    if "jobs" in fitted:
        # the same width whatever the count, with room for a longer name than "Jobs"
        fitted["jobs"] = tracker.jobs_bar_width() + len(dict(bars)["jobs"]) - len("Jobs")
    name_width = 0 if host is None else HOST_NAME_WIDTH + 1

    def needed(chosen: Sequence[tuple[str, str]]) -> int:
        return sum(fitted.get(key, MIN_BAR_WIDTH) for key, _ in chosen) + len(chosen) - 1 + name_width

    bars = list(bars)
    for dropped in DROPPED_BARS:
        if len(bars) > 1 and needed(bars) > width:
            bars = [bar for bar in bars if bar[0] != dropped]
    shared = [key for key, _ in bars if key not in FITTED_BARS]
    left = width - (len(bars) - 1) - name_width - sum(fitted[key] for key, _ in bars if key in FITTED_BARS)
    base, extra = divmod(max(0, left), len(shared)) if shared else (0, 0)
    widths = {key: base + (1 if position < extra else 0) for position, key in enumerate(shared)}
    parts = [] if host is None else [host]
    for key, label in bars:
        bar_width = widths[key] if key in widths else min(fitted[key], max(1, width - name_width))
        value = fractions[key]
        figure = figure_of(key)
        text = f" {label}: {figure} "
        fitting = [t for t in preferred_labels(key) if len(t) <= bar_width]
        if fitting:
            text = fitting[0]
        elif len(text) > bar_width:
            text = f" {figure} "
        filled = 0 if not value else max(1, round(bar_width * value))
        style = None if value is None or key in ("jobs", "rows") else heat_style(value)
        share = (reserved or {}).get(key) or 0.0
        parts.append(labeled_bar(tracker, bar_width, filled, text, style,
                                 reserved=max(1, round(bar_width * share)) if share > 0 else 0))
    return " ".join(parts)


class _ProgressColumn:
    """Base class for progress columns that can consider both the row and the chunk progress.
    """

    def __init__(self, progress_tracker: ConsoleReporter) -> None:
        super().__init__()
        self.progress_tracker = progress_tracker

    @property
    def row_task(self) -> _RowView:
        return self.progress_tracker.row_task


class _ProgressTextColumn(_ProgressColumn, rich.progress.TextColumn):
    """Base class for progress columns that display text.
    """

    def __init__(self, progress_tracker: ConsoleReporter, width: int = 0,
                 table_column: rich.table.Column | None = None) -> None:
        rich.progress.TextColumn.__init__(self, "", table_column=table_column)
        self.progress_tracker = progress_tracker
        self.width = width

    def render(self, task: rich.progress.Task) -> rich.text.Text:
        return rich.progress.Text.from_markup(f"{{:{self.width}s}}".format(self.get_render_str()))

    def get_render_str(self) -> str:
        raise NotImplemented

    def seconds_to_time_str(self, seconds: float, decimals: int = 1, markup: bool = True) -> str:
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
    """Display the completed and total rows, `Rows: x/y`, at least as wide as the first bar of the lines below (the jobs
    bar). The completion percentage is in the rows bar."""

    def get_render_str(self) -> str:
        tracker = self.progress_tracker
        digits = len(str(self.row_task.total))
        completed = f"{self.row_task.completed:0{digits}d}"
        total = str(self.row_task.total)
        # With the names of the hosts shown, the first bar of their lines starts one character before that of
        # the rows (the separator between table columns), so the text is one character shorter to line them up
        width = tracker.jobs_bar_width() - (1 if tracker.shows_host_names() else 0)
        padding = " " * max(0, width - len(f"Rows: {completed}/{total}"))
        return (f"[{tracker.style_text_label}]Rows[/{tracker.style_text_label}]"
                f"[{tracker.style_text_separator}]:[/{tracker.style_text_separator}] "
                f"[{tracker.style_text_completed}]{completed}[/{tracker.style_text_completed}]"
                f"[{tracker.style_text_separator}]/[/{tracker.style_text_separator}]"
                f"[{tracker.style_text_total}]{total}[/{tracker.style_text_total}]{padding}")

    def render(self, task: rich.progress.Task) -> rich.text.Text:
        return rich.progress.Text.from_markup(self.get_render_str())


def host_name_markup(tracker: ConsoleReporter, name: str | None) -> str | None:
    """The name of a host as shown before its bars, or None if `name` is None."""
    if name is None:
        return None
    return f"[{tracker.style_text_label}]{name[:HOST_NAME_WIDTH]:<{HOST_NAME_WIDTH}}[/{tracker.style_text_label}]"


def summary_line(tracker: ConsoleReporter, name: str | None, entry: Mapping[str, Any], width: int, indent: int = 0,
                 ram_reserved: float | None = None) -> str:
    """The line of a host once the computation is done: bars like those of `host_line` with the average jobs and CPU and
    the peak RAM of the `entry` of :attr:`enb._console.reporting.TableProgress.summary`. `name` as in `host_line`.
    If rows were computed, a last bar tells how many by this host, their share and the average time of one (see
    `ConsoleReporter.summary_rows_labels`); where it does not fit at the end of the line, it goes in a second line,
    under the other bars."""
    line = " " * indent
    rest = width - indent
    if rest >= 6:
        labels = tracker.summary_rows_labels(entry)
        jobs = None if entry["jobs"] is None else int(round(entry["jobs"]))
        usage = dict(jobs=(jobs, entry["cpus"]), cpu=entry["cpu"],
                     ram_used=entry["ram_peak"], ram_total=entry["ram_total"],
                     swap_used=entry["swap_peak"], swap_total=entry["swap_total"])
        bars, below = SUMMARY_BARS, False
        if labels:
            usage["rows"] = entry["rows"], sum(other["rows"] for other in tracker.progress.summary)
            name_width = 0 if name is None else HOST_NAME_WIDTH + 1
            jobs_width = tracker.jobs_bar_width() + len(SUMMARY_BARS[0][1]) - len("Jobs")
            # The other bars with their names, e.g. " Avg. CPU: 100% "
            others = sum(len(f" {label}: 100% ") for _, label in SUMMARY_BARS[1:])
            below = name_width + jobs_width + others + tracker.summary_rows_width() + len(SUMMARY_BARS) > rest
            if not below:
                bars = SUMMARY_BARS + (ROWS_BAR,)
        line += usage_bars(tracker, usage, rest, bars=bars, host=host_name_markup(tracker, name),
                           labels={"rows": labels} if labels else None,
                           reserved={"ram": ram_reserved} if ram_reserved else None)
        if below:
            line += "\n" + " " * indent + usage_bars(
                tracker, usage, rest, bars=(ROWS_BAR,), labels={"rows": labels},
                host=host_name_markup(tracker, None if name is None else ""))
    return line


def host_line(tracker: ConsoleReporter, name: str | None, running: int, allowed: int, usage: Mapping[str, Any] | None,
              width: int, indent: int = 0, status: reporting.Status | None = None, detail: str | None = None,
              ram_reserved: float | None = None, ram_scale: float | None = None,
              rows: tuple[int, int] | None = None, waiting: int = 0) -> str:
    """The line of a host: the bars of its jobs (the CPUs in use over the CPUs it has), CPU, RAM, swap and disk (see
    `usage_bars`; the last ones are dropped if the line is narrow). With several hosts (`name` is not None), the line
    starts with the name of the host. With a `status` (see :class:`enb._console.reporting.Status`) its text takes the place of the
    jobs count (the bar stays filled by the running jobs), and its `detail` (e.g. "1000 rows") is shown in the CPU bar.
    RAM_FULL and RAM_LOW are not written: the count is kept, to show how many jobs the RAM allows.
    `ram_scale` is the RAM scale of the dispatcher, shown in the label of the RAM bar as `RAM (x4.4): 40%`.
    `ram_reserved` is the fraction of the RAM that may not be used, tinted at the right end of the RAM bar.
    `rows` is (rows computed by the host, by all the hosts), shown in a last bar, or None for no such bar.
    `waiting` is the number of rows that wait until the memory of the host allows them to start (not part of
    `running`): if there are any, the CPU bar says so."""
    line = " " * indent
    rest = width - indent
    if rest >= 6:
        cpu = (usage or {}).get("cpu")
        labels = {}
        if status and status not in (reporting.Status.RAM_FULL, reporting.Status.RAM_LOW):
            labels["jobs"] = f" {status} "
            if detail:
                labels["cpu"] = f" CPU: {'-' if cpu is None else f'{100 * cpu:.0f}%'} | {status} {detail} "
        if waiting and "cpu" not in labels:
            figure = "-" if cpu is None else f"{100 * cpu:.0f}%"
            labels["cpu"] = [f" CPU: {figure} | {waiting} waiting for RAM ", f" CPU: {figure} | {waiting} waiting ",
                             f" {waiting} waiting "]
        total, used = (usage or {}).get("ram_total"), (usage or {}).get("ram_used")
        if ram_scale is not None:
            figure = "-" if used is None or not total else f"{100 * min(1.0, used / total):.0f}%"
            labels["ram"] = f" RAM (x{round(ram_scale, 1):g}): {figure} "
        line += usage_bars(tracker, dict(usage or {}, jobs=(running, allowed), rows=rows), rest, labels=labels,
                           bars=HOST_BARS if rows is None else HOST_BARS + (ROWS_BAR,),
                           reserved={"ram": ram_reserved} if ram_reserved else None,
                           host=host_name_markup(tracker, name))
    return line


class _JobsProgressColumn(_ProgressTextColumn):
    """The line of the info level of this machine (the head, with a ray cluster): see `host_line`. With remote nodes,
    it shows the jobs and CPUs of the head, the other hosts are in the lines below (see `_NodeBlocks`)."""

    DEFAULT_WIDTH = 80

    def __init__(self, progress_tracker: ConsoleReporter, width: int = 0) -> None:
        super().__init__(progress_tracker, width, table_column=_flex_column())

    def render(self, task: rich.progress.Task):
        return _FlexRenderable(self.get_render_str)

    def get_render_str(self, width: int | None = None) -> str:
        tracker = self.progress_tracker
        progress = tracker.progress
        width = width or self.DEFAULT_WIDTH
        progress.sample_summary()  # this is called each time the box is refreshed
        summary = progress.summary if progress.stopped else []
        if summary:
            return summary_line(tracker, summary[0]["name"] if len(summary) > 1 else None, summary[0], width,
                                ram_reserved=progress.ram_reserved)
        # With remote nodes, this line is that of the head (the jobs and CPUs of the head), the others are below
        head = next((node for node in progress.nodes if node["head"]), None) if len(progress.nodes) > 1 else None
        running, allowed = (head["running"], head["cpus"]) if head else (progress.running_jobs, progress.max_jobs)
        usage = dict(head.get("usage") or {}, cpu=head.get("cpu")) if head else progress.host_usage()
        if head:
            waiting = head.get("waiting") or 0
            running = max(0, running - waiting)
        else:
            waiting = progress.waiting_rows
        return host_line(tracker, head["name"] if head else None, running, allowed, usage, width,
                         status=progress.status, detail=progress.status_detail,
                         ram_reserved=progress.ram_reserved, ram_scale=None if head else progress.ram_scale,
                         rows=tracker.row_counts(), waiting=waiting)


class _RowProgressBar(_ProgressTextColumn):
    """The bar of the rows completed (to the end of the row), with the percentage, the speed and the expected remaining
    time centered in it, e.g. `25.0%  44029.73 rows/s  +⏱ 1m 02s` (the elapsed time is in the top right corner)."""

    DEFAULT_WIDTH = 60

    def __init__(self, progress_tracker: ConsoleReporter, width: int = 0) -> None:
        super().__init__(progress_tracker, width, table_column=_flex_column())

    def render(self, task: rich.progress.Task):
        return _FlexRenderable(self.get_render_str)

    def label(self) -> str:
        """The text in the center of the bar: completion percentage, speed (if known) and time expected to finish (if
        known)."""
        task = self.row_task
        parts = [f"{100 * task.completed / task.total if task.total else 0:.1f}%"]
        if self.row_task.speed:
            parts.append(f"{self.row_task.speed:.2f} rows/s")
        if self.row_task.time_remaining:
            parts.append(f"+{TIME_ICON} {self.seconds_to_time_str(self.row_task.time_remaining, markup=False)}")
        return " " + "  ".join(parts) + " "

    def get_render_str(self, width: int | None = None) -> str:
        tracker = self.progress_tracker
        width = width or self.DEFAULT_WIDTH
        task = self.row_task
        filled = round(width * task.completed / task.total) if task.total else 0
        if task.completed:
            filled = max(1, filled)
        return labeled_bar(tracker, width, filled, self.label(),
                           tracker.style_bar_finished if task.finished else None)


#: Color of the state of a node that is not as it should, in its note
NODE_STATE_STYLES = {"connecting": "#3f7fff", "joining": "#3f7fff", "down": "#ff9f1c", "error": "#ff3b30",
                     "joined": "#ff3b30"}


def _short_wait(seconds: float) -> str:
    """The time of a note about a node, in whole seconds while it is below a minute."""
    return f"{seconds:.0f}s" if seconds < 59.5 else format_duration(seconds)


def node_note(tracker: ConsoleReporter, node: Mapping[str, Any], width: int, indent: int, name: str | None,
              now: float, stopped: bool = False) -> str:
    """The line about a node that is not as it should (see `TableProgress.nodes`): its state and for how long, the rows
    it computed (without bars above, `name` not None), when it is tried again (not once `stopped`) and the last error,
    e.g. `down 3m05s, retry in 42s: No route to host`, cut to `width`. A node that joined only has a note if something
    does not work in it (its error)."""
    state = node.get("state", "joined")
    parts = []
    if state != "joined":
        since = node.get("since")
        parts.append(state if since is None else f"{state} {_short_wait(max(0, now - since))}")
        if name is not None and node.get("rows"):
            parts.append(f"{node['rows']} rows")
        due = node.get("next_retry")
        if due is not None and not stopped:
            parts.append(f"retry in {_short_wait(math.ceil(due - now))}" if due > now else "retrying")
    status = ", ".join(parts)
    error = node.get("error") or ""
    prefix = " " * indent + " " * HOST_NAME_WIDTH + " "
    if name is not None:
        prefix = " " * indent + f"{name[:HOST_NAME_WIDTH]:<{HOST_NAME_WIDTH}} "
    text = f"{status}: {error}" if status and error else status or error
    rest = max(0, width - len(prefix))
    if len(text) > rest:
        text = text[:max(0, rest - 1)] + "…"
    shown_status, shown_error = text[:len(status)], text[len(status):]
    style = NODE_STATE_STYLES.get(state, tracker.style_text_label)
    if not status:
        shown_status, shown_error = shown_error, ""
    return (f"[{tracker.style_text_label}]{rich.markup.escape(prefix)}[/{tracker.style_text_label}]"
            f"[{style}]{rich.markup.escape(shown_status)}[/{style}]"
            f"[{tracker.style_text_label}]{rich.markup.escape(shown_error)}[/{tracker.style_text_label}]")


class _WithSeveralHosts:
    """Show `renderable` only while there are lines for several hosts (the nodes of a ray cluster), or while rows wait
    for memory (which that line tells)."""

    def __init__(self, progress: reporting.TableProgress, renderable: rich.console.RenderableType) -> None:
        self.progress = progress
        self.renderable = renderable

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        if len(self.progress.nodes) > 1 or (self.progress.waiting_rows and not self.progress.stopped):
            yield self.renderable


class _NodeBlocks:
    """The lines of the remote nodes of a ray cluster, below that of the head, one per node, with the same bars (see
    `host_line`), and for those that are not as they should, their state (see `node_note`): instead of the bars if
    ray does not have the node, below them if it does. Nothing is
    shown until there are remote nodes. All about a node is read from its dict in `TableProgress.nodes`."""

    def __init__(self, progress_tracker: ConsoleReporter) -> None:
        self.progress_tracker = progress_tracker

    def lines(self, width: int, now: float | None = None) -> list[str]:
        """The markup of the lines, for a panel `width` characters wide."""
        tracker = self.progress_tracker
        progress = tracker.progress
        now = time.time() if now is None else now
        indent = 2  # the leading separator column and the padding, as in the line of the head
        summary = progress.summary if progress.stopped else []
        entries = {entry["name"]: entry for entry in summary[1:]}
        nodes = progress.nodes
        lines = []
        for node in nodes if len(nodes) > 1 else []:
            if node["head"]:
                continue
            entry = entries.pop(node["name"], None)
            bars = None
            if entry is not None:
                bars = summary_line(tracker, entry["name"], entry, width, indent=indent)
            elif node["cpus"] or node.get("state", "joined") == "joined":
                waiting = node.get("waiting") or 0
                bars = host_line(tracker, node["name"], max(0, node["running"] - waiting), node["cpus"],
                                 dict(node.get("usage") or {}, cpu=node.get("cpu")), width, indent=indent,
                                 rows=tracker.row_counts(node["name"], head=False), waiting=waiting)
            if bars is not None:
                lines += bars.split("\n")
            if node.get("state", "joined") != "joined" or node.get("error"):
                lines.append(node_note(tracker, node, width, indent, None if bars else node["name"], now,
                                       stopped=progress.stopped))
        for entry in entries.values():
            lines += summary_line(tracker, entry["name"], entry, width, indent=indent).split("\n")
        return lines

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        for line in self.lines(options.max_width):
            text = rich.text.Text.from_markup(line)
            text.no_wrap, text.overflow = True, "crop"
            yield text


class _SeparatorColumn(_ProgressTextColumn):
    """Display an empty string.
    """

    def get_render_str(self) -> str:
        return ""


def console_reporter(progress: reporting.TableProgress) -> ConsoleReporter | None:
    """The reporter of the console for `progress` (an :class:`enb._console.reporting.TableProgress`), or None if the console is not
    to show progress (see `is_progress_enabled`)."""
    return ConsoleReporter(progress) if is_progress_enabled() else None


reporting.Reporters.progress_factories.append(console_reporter)
