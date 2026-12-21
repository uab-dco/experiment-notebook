#!/usr/bin/env python3
"""The live box of the console that shows the progress of the get_df calls of the tables, based on the rich
library. It is a reporter of :mod:`enb._console.reporting`, where what it shows comes from.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2024/01/01"

from typing import TYPE_CHECKING, NamedTuple
import math
import os
import shutil
import time
import types
import inspect
import collections
import contextlib
import re
import socket
import rich
import rich.progress
import rich.spinner
import rich.panel
import rich.layout
import rich.cells
import rich.console
import rich.progress_bar
import rich.markup
import rich.measure
import rich.table
import rich.text

import enb.experiments
from . import reporting, terminal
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


#: Most characters of the names of the cohorts that a machine runs, in its line, and their style
COHORT_NAMES_WIDTH, COHORT_STYLE = 16, "#9b5ccb"
#: The style of the part of the names of the cohorts of a machine that is not done yet: the names are the bar of the
#: fraction of those cohorts that is (COHORT_STYLE) the part that is done
COHORT_PENDING_STYLE = "#4a3a63"


class HostColumns(NamedTuple):
    """What goes before the bars of the lines of the hosts, when there are several (see
    `ConsoleReporter.host_columns`): the name of the host and, next to it, the rows it computed."""
    #: Width of the names
    name_width: int
    #: Width of the rows, 0 if they are not shown
    figure_width: int
    #: Name of each host -> the text of its rows
    figures: dict
    #: Width of the names of the dataset entries (cohorts) that each host runs, 0 if they are not shown (all the hosts run all)
    cohort_width: int = 0
    #: Name of each host -> the names of its cohorts
    cohorts: dict = {}
    #: Name of each host -> the fraction of the rows of its cohorts that is done (None or missing if not known)
    fractions: dict = {}

    @property
    def width(self) -> int:
        """Width of the columns and the spaces between them."""
        return self.name_width + (self.cohort_width + 1 if self.cohort_width else 0) \
            + (self.figure_width + 1 if self.figure_width else 0)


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
    style_bar_reserved = "#6e5846"
    style_bar_reserved_mark = "bold #8f7055"
    # Mark of the batch bar where the next store of the results is expected
    style_bar_save_mark = "#e6c15c bold"
    # Fill of the batch bar while the table is doing something else than computing rows (saving, loading, ...)
    style_bar_status = "#3f7fff bold"
    #: The time elapsed of the period until the next store, in the bar of the batch
    style_bar_batch = "#e6c15c"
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
    style_spinner = "#3fb950 bold"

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
            _SeparatorColumn(self, width=1),  # where the spinner was: the rows align with the lines of the hosts
            row_progress_column,
            _BlankFlexColumn(self),  # the rows bar and the save bar are in the row of the table (see `progress_cell`)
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
        #: True if the line of this machine is shown also without remote nodes
        self.shows_jobs_line = enb.logger.level_active(enb.logger.level_info.name)
        if not self.shows_jobs_line:
            lower = _WithSeveralHosts(progress, lower)
        self.group = rich.console.Group(self.upper_progress, lower, _NodeBlocks(self), _Statistics(self))

        # The name of the table (or analyzer, ...) with its own color; the spinner goes before it (see `_TimedPanel`)
        title = (f"[{self._instance_to_title_style(atable)}]"
                 f"{atable.__class__.__name__}"
                 f"[/{self._instance_to_title_style(atable)}]")
        self.spinner = rich.spinner.Spinner("dots", style=self.style_spinner)

        # With the information level, where in the code the table is run: the file and the line, between brackets
        if enb.logger.level_active(enb.logger.level_info.name):
            for record in inspect.stack():
                if os.path.dirname(record.filename).startswith(enb.enb_installation_dir):
                    continue
                shown = os.path.relpath(record.filename) if os.path.abspath(record.filename).startswith(os.getcwd()) \
                    else record.filename
                title += f" [not bold][{enb.logger.style_info}]\\[{rich.markup.escape(shown)}:{record.lineno}][/{enb.logger.style_info}][/not bold]"
                break

        # Combine all widgets into a single renderable for this progress tracker
        self.panel = _TimedPanel(
            self.group,
            self,
            title=title,
            title_align="left",
            expand=True,
            border_style=self.style_border)
        #: What the table does, when the panel is inside the box above: the first thing in it
        self.embedded_description = None

        #: Set when the table is done: the final box that stays in the terminal has no settings below it
        self.configuration_hidden = False
        #: The width of the progress box when it is drawn inside the box above, in its `current stage` column, else None
        self.embedded_width = None
        #: True while the box above has the progress box in it (see `_ConfigurationAbove`)
        self.panel_embedded = False
        #: True if the live display is the screen of the process (see :mod:`enb._console.screen`)
        self.in_screen = False
        #: Rows that the box above has at most (the height of the console if None)
        self.available_height = None
        # Force live progress report if requested via CLI or .ini files
        super().__init__(
            rich.console.Group(_ConfigurationAbove(self), _PanelBelow(self)),
            console=terminal.console(
                force_terminal=True,
                force_interactive=True, color_system=terminal.color_system())
            if enb.config.options.force_live_progress else
            (terminal.shared_console() if terminal.glyphs() != "full" else None),
            # With the checklist of steps above, a finished table is not left behind: the checklist keeps its trace
            transient=enb._console.settings.live_box_is_shown())

        # Keep track of current instances so that the console of the most recent progress can be employed
        ConsoleReporter._current_instance_stack.append(self)

    def start(self, refresh: bool = False) -> None:
        """Start the live display: in the screen of the process if it is used (the box stays up between the tables),
        else of its own."""
        from enb._console import screen  # pylint: disable=import-outside-toplevel
        enb._console.estimate.start_checks()
        self.in_screen = screen.Screen.wanted() or screen.current().active
        if self.in_screen:
            screen.current().attach(self)
            self.console = screen.current().console
        else:
            super().start(refresh)

    def stop(self) -> None:
        """Stop the live display (the screen of the process, if it is used, goes on until the stage ends)."""
        if self.in_screen:
            return
        super().stop()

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
        try:  # what each machine did goes to the summary at the end of the stage
            enb._console.settings.add_summary(progress.summary, progress.elapsed)
        except Exception as ex:  # pylint: disable=broad-except
            enb.logger.debug(f"Cannot summarize what the machines did: {ex!r}")
        if self.in_screen:
            return  # the box stays on the screen, with the table as it ended, until the next table
        self.configuration_hidden = True
        if not self.console.is_terminal and not self.console.is_jupyter:
            self.console.line()  # rich leaves the line of the bottom border open: what follows must not join it

    @property
    def split_bars(self) -> bool:
        """True if the CPU, RAM, swap and disk of each machine are in the box above (see `_ConfigurationAbove`), and the
        lines of the hosts here only have their jobs."""
        from enb._console import settings  # pylint: disable=import-outside-toplevel
        return settings.live_box_is_shown()

    @property
    def host_bars(self) -> Sequence[tuple[str, str]]:
        """The bars of the lines of the hosts of the progress box: none if the box above has the workers and resources of the
        machines (the lines only have the host, its rows and its speed)."""
        return () if self.split_bars else HOST_BARS

    @property
    def summary_bars(self) -> Sequence[tuple[str, str]]:
        """The bars of the summary of the hosts, once done."""
        return SUMMARY_JOB_BARS if self.split_bars else SUMMARY_BARS

    def panel_width(self) -> int:
        """The width of the progress box: that of the space that the box above gives it, else of the console."""
        return self.embedded_width or self.console.width

    def shows_host_names(self) -> bool:
        """True if the lines of the hosts start with the name of the host (several hosts)."""
        progress = self.progress
        if progress.stopped and progress.summary:
            return len(progress.summary) > 1 or len(progress.nodes) > 1
        return len(progress.nodes) > 1

    def host_rows_figures(self) -> list[dict[str, str]]:
        """The rows of each host, as written after its name when there are several: dicts name -> text, all texts of
        the same width. In the running box, the rows that it computed so far. Once done, also its share of the
        computed rows of all the hosts and its failed ones; the second dict is then a shorter form, without the share.
        Empty if rows are not shown: with a single host, or if they are not counted."""
        progress = self.progress
        if progress.stopped and progress.summary:
            summary = progress.summary
            total = sum(entry["rows"] for entry in summary)
            if len(summary) < 2 or (not total and not any(entry["failed_rows"] for entry in summary)):
                return []
            count_width = len(str(max(entry["rows"] for entry in summary)))
            shares = {entry["name"]: f"({100 * entry['rows'] / total if total else 0:.0f}%)" for entry in summary}
            share_width = max(map(len, shares.values()))
            failed = {entry["name"]: f" | {entry['failed_rows']} failed" if entry["failed_rows"] else ""
                      for entry in summary}
            failed_width = max(map(len, failed.values()))
            return [{entry["name"]: f"{entry['rows']:>{count_width}}"
                     + (f" {shares[entry['name']]:>{share_width}}" if with_share else "")
                     + f"{failed[entry['name']]:<{failed_width}}" for entry in summary}
                    for with_share in (True, False)]
        nodes = progress.nodes
        if not progress.counts_rows or len(nodes) < 2:
            return []  # a single computer: the count of the table says it all
        width = len(str(max(progress.row_count, *(node.get("rows", 0) for node in nodes))))
        return [{node["name"]: f"{node.get('rows', 0):>{width}}" for node in nodes}]

    def times_text(self) -> rich.text.Text:
        """The time that the table has been computing and, while it is known, the time expected to finish, as
        `43.0s ⏱+ 01m 02s`, never shorter than it was so far (so that it does not move while the digits change)."""
        times = self.row_progress_bar
        text = f"{times.seconds_to_time_str(self.progress.elapsed, markup=False)} {TIME_ICON}"
        remaining = self.row_task.time_remaining
        if remaining:
            text += f"+ {times.seconds_to_time_str(remaining, decimals=0, markup=False)}"
        self._times_width = max(getattr(self, "_times_width", 0), rich.cells.cell_len(text))
        return rich.text.Text(text + " " * (self._times_width - rich.cells.cell_len(text)), style=self.style_text_time,
                              no_wrap=True)

    def content_lines(self, console: rich.console.Console, width: int) -> list[rich.text.Text]:
        """The lines before the progress of the table: what it does (if it is told: the table is in the box above), its
        dataset (one bar per cohort) and the fields that its rows report, with a blank row between them. `width` is that of
        the text."""
        description = self.embedded_description if self.embedded_width is not None else None
        cohorts = self.cohort_markup(max(1, width))
        live = self.progress.live_lines()
        lines = []
        if description:
            text = rich.text.Text(description, style=self.style_text_unit)
            lines = text.wrap(console, max(1, width))
            if len(lines) > DESCRIPTION_MAX_ROWS:
                lines = lines[:DESCRIPTION_MAX_ROWS]
                lines[-1].truncate(max(1, width - 1), overflow="ellipsis")
                lines[-1].append("…")
        if live:  # after a blank row, what the rows report while they run (see enb.tables.report), a few rows at most
            if lines:
                lines.append(rich.text.Text(""))
            fields = rich.text.Text(no_wrap=False)
            for position, (name, value) in enumerate(live):
                fields.append("  " if position else "")
                fields.append(f"{name} ", style=self.style_text_label)
                fields.append(value, style=self.style_text_completed)
            lines.extend(fields.wrap(console, max(1, width))[:LIVE_MAX_ROWS])
        if cohorts:  # after a blank row, the dataset: one bar per cohort, each filling as its rows are done; the lines of the nodes follow it
            if lines:
                lines.append(rich.text.Text(""))
            row = rich.text.Text.from_markup(cohorts)
            row.no_wrap, row.overflow = True, "ellipsis"
            lines.append(row)
        elif live:  # what the rows report is set apart from what follows
            lines.append(rich.text.Text(""))
        return lines

    def progress_cell(self, room: int) -> rich.text.Text:
        """What the row of the table has in the checklist after its name, in `room` characters: the bar of its progress
        (`Progress: 50/96 rows (52%)`); the times are in the columns at the right end of the list."""
        status = self.progress.status  # what the table does if it is not computing rows (measuring, loading, saving...)
        side = f" {status[:1].upper()}{status[1:]} " if status else ""
        return rich.text.Text.from_markup(self.row_progress_bar.get_render_str(max(1, room), side=side))

    def save_cell(self, width: int | None = None) -> rich.text.Text | None:
        """The bar of the time to the next store of the results (`Save in 4m12s`), at the right end of the title of the current
        stage, `width` characters wide; None when it does not apply (no table runs, it is doing something else, or the time is
        not known) or the box is too narrow for it."""
        progress = self.progress
        if self.panel_width() < BATCH_BAR_MIN_PANEL_WIDTH or progress.finished or progress.status is not None \
                or progress.batch_rows is None or progress.next_save_seconds is None:
            return None
        return rich.text.Text.from_markup(_BatchBarColumn(self).get_render_str(width or BATCH_BAR_WIDTH))

    def cohort_markup(self, width: int = 100) -> str | None:
        """The row of the dataset of the table: the label `Dataset` and one bar per cohort that this computation has rows of
        (all of them if the rows of each are not known), in `width` characters. Each bar fills as the rows of its cohort
        are done, says `name (samples · size)` of the whole cohort (the name alone if it does not fit), and is as wide as the
        samples of its cohort weigh among the others, but not narrower than its name (or what is left of the line). None
        if the table has no dataset."""
        from enb._console import boxes  # pylint: disable=import-outside-toplevel
        totals = boxes.table_cohort_totals(self.progress.table)
        if not totals:
            return None
        progress = self.progress.cohort_progress()
        names = [name for name in progress if name in totals] if progress else []
        names = names or list(totals)
        word = "Datasets" if len(names) > 1 else "Dataset"
        label = f"[{self.style_text_total}]{word}[/{self.style_text_total}] "
        room = width - len(word) - 1 - (len(names) - 1)  # the label and a blank between bars
        minimum = {name: min(len(name) + 2, max(3, room // len(names))) for name in names}
        if room < sum(minimum.values()):
            return label + " ".join(f"[{COHORT_STYLE}]{rich.markup.escape(name)}[/{COHORT_STYLE}]" for name in names)
        weights = {name: max(1, totals[name][0]) for name in names}
        widths = {name: max(minimum[name], round(room * weights[name] / sum(weights.values()))) for name in names}
        while sum(widths.values()) > room:  # the minimums made it too wide: the widest give way
            widest = max((name for name in names if widths[name] > minimum[name]), key=widths.get)
            widths[widest] -= 1
        while sum(widths.values()) < room:  # the rounding left some room: the heaviest takes it
            widths[max(names, key=weights.get)] += 1
        bars = []
        for name in names:
            count, size = totals[name]
            if name in progress:
                rows, done = progress[name]
                fraction = done / rows if rows else 0.0
            elif not progress and self.progress.row_count:
                fraction = min(1.0, self.progress.completed_rows / self.progress.row_count)
            else:
                fraction = 0.0
            detail = f"{count:,} sampl" + (f" · {boxes.format_bytes(size)}" if size else "")
            text = next((candidate for candidate in (f" {name} ({detail}) ", f" {name} ") if len(candidate) <= widths[name]),
                        name[:widths[name]])
            bars.append(labeled_bar(self, widths[name], round(widths[name] * fraction) if fraction < 1 else widths[name],
                                    text, None))
        return label + " ".join(bars)

    def dataset_text(self) -> str | None:
        """The dataset of the table that this box shows (see `enb._console.boxes.table_dataset_text`), or None."""
        from enb._console import boxes  # pylint: disable=import-outside-toplevel
        return boxes.table_dataset_text(self.progress.table)

    def host_cohorts(self) -> dict[str, str]:
        """The names of the dataset entries that each machine runs (its `datasets` filter: the names of its cohorts, of its
        named expression, `custom`, or `all`), by the name of the machine, or empty if every machine runs all of them."""
        nodes = self.progress.nodes
        if not nodes or all(enb.parallel._ray.default_pattern(node.get("datasets")) for node in nodes):
            return {}
        return {node["name"]: enb.parallel._ray.filter_label(node.get("datasets")) for node in nodes}

    def host_columns(self, width: int | None = None) -> HostColumns:
        """The columns before the bars of the lines of the hosts, for lines `width` characters wide (by default, those
        of the box in the console). Names longer than HOST_NAME_WIDTH are cut. In narrow lines, the shorter form of the
        rows is used and then names are cut further (down to SHORT_HOST_NAME_WIDTH), so that the jobs bar fits; once
        done, so that as many of the three bars as possible fit."""
        width = width or self.panel_width() - 6  # the border and padding of the box, and the separator column
        progress = self.progress
        names = [entry["name"] for entry in (progress.summary if progress.stopped else [])] \
            + [node["name"] for node in progress.nodes]
        longest = min(HOST_NAME_WIDTH, max(map(len, names), default=0))
        shortest = min(longest, SHORT_HOST_NAME_WIDTH)
        # Width of the bars that should fit: the jobs bar, which is never dropped, and once done as many of the others
        jobs_width = self.jobs_bar_width()
        targets = [jobs_width]
        if progress.stopped:
            jobs_width += len(SUMMARY_BARS[0][1]) - len("Jobs")  # its label is "Avg. Jobs"
            targets = [jobs_width + others * (MIN_BAR_WIDTH + 1)
                       for others in range(len(self.summary_bars) - 1, -1, -1)]
        variants = self.host_rows_figures() or [{}]
        cohorts = self.host_cohorts()
        cohort_width = min(COHORT_NAMES_WIDTH, max(map(len, cohorts.values()), default=0))
        # the total of rows is over the column of the cohorts, which has room for it in the running box (its lines are
        # blank for the hosts that have none)
        if not progress.stopped and self.shows_host_names() and any(variants):
            cohort_width = max(cohort_width, len(str(progress.row_count)))
        cohort_part = cohort_width + 1 if cohort_width else 0
        for bars_width in targets:
            for figures in variants:
                figure_width = max(map(len, figures.values()), default=0)
                room = width - bars_width - (figure_width + 1 if figure_width else 0) - cohort_part - 1
                if room >= longest:
                    break
            if room >= shortest:
                break
        name_width = max(shortest, min(longest, room))
        # The bar of the rows, above, starts where the first bar of these lines does (see _RowProgressColumn)
        needed = len("Rows:")  # its colon is in the last column of the names, which are right-aligned
        if figure_width and self.shows_host_names() and needed <= max(name_width, room):
            name_width = max(name_width, needed)
        else:  # no room for that: `Rows: 14/80`, over the names and the rows of the hosts together
            rows_text_width = len("Rows: /") + 2 * len(str(progress.row_count))
            name_width = max(name_width, rows_text_width - (figure_width + 1 if figure_width else 0))
        fractions = {node["name"]: progress.cohort_fraction(node.get("datasets")) for node in progress.nodes} \
            if cohorts else {}
        return HostColumns(name_width, figure_width, figures, cohort_width, cohorts, fractions)

    def speed_width(self) -> int:
        """Width of the speed column of all the lines of the box (see `speed_cell`), 0 if the box is too narrow."""
        width = self.panel_width()
        if self.split_bars:  # the lines of the hosts have little else: the speed has room in narrower boxes
            width += SPLIT_SPEED_EXTRA_WIDTH
        if width >= SPEED_PLOT_MIN_WIDTH:
            return SPEED_TEXT_WIDTH + 1 + SPEED_PLOT_WIDTH + SPEED_SCALE_SLOT
        return SPEED_TEXT_WIDTH if width >= SPEED_TEXT_MIN_WIDTH else 0

    def speed_fills_line(self) -> bool:
        """True if there is a single machine, and so a single speed: it has a line of its own, with its plot in all the width
        (see `speed_markup`), and the line of the machine has none."""
        return not self.shows_host_names() and self.speed_width() > 0

    def machine_speed_markup(self, name: str | None = None, line_width: int | None = None,
                             first: bool = False) -> str | None:
        """The speed in the line of a machine (see `speed_markup`). None with a single machine: its speed has a line of its
        own, and is not written again."""
        return None if self.speed_fills_line() else self.speed_markup(name, line_width, first=first)

    def speed_markup(self, name: str | None = None, line_width: int | None = None, first: bool = False,
                     fill_width: int | None = None) -> str | None:
        """Markup of the speed column (see `speed_cell`) of the line of the host `name`, or of the whole computation if
        `name` is None. All the plots are on the scale of the fastest moment of the whole computation, and each character
        of them is the same time (the round time of the plot over its width, see :mod:`enb._console.controls`). None if the box is too narrow for the speed, and for the whole computation
        with several hosts (the sum of their speeds is not shown). With the box above and several hosts, the line of each host
        (`line_width` characters wide) has the plot of its speed in all the width that its name, rows and speed text leave.
        With `first`, the time that the plot spans is written after it (only in one line)."""
        from enb._console import controls  # pylint: disable=import-outside-toplevel
        width = self.speed_width()
        if not width:
            return None
        progress = self.progress
        if name is None and self.shows_host_names():
            return None  # the speed of each host is in its own line: there is no line with the total of them
        per_host = self.split_bars and self.shows_host_names()
        if fill_width and not per_host and name is None:
            # a single machine: the plot of the speed has all the width of the line, before its text
            width = fill_width
        if per_host and line_width:
            width = max(SPEED_TEXT_WIDTH, line_width - self.host_columns(line_width).width - 1)
        points = max(SPEED_PLOT_WIDTH, width - SPEED_TEXT_WIDTH - 1 - SPEED_SCALE_SLOT)
        span = controls.speed_span()
        resolution = span / points if span else None  # each character is the same time, over all the experiment (None: all the run)
        total = progress.speed_history(points, resolution)
        if name is None:
            speed, history = progress.speed, total
        else:
            speed, history = progress.host_speed(name), progress.host_speed_history(name, points, resolution)
        scale = controls.span_text(span) if first or name is None else ""
        return speed_cell(self, speed, history, max(max(total, default=0), max(history, default=0)), width,
                          plot_after=bool(per_host and line_width), scale=scale)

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
    """Short text of a time, e.g. '0.4ms', '85ms', '1.2s', '45s', '3m05s', '2h10m', '1d02h' (days from 24 hours; the
    minutes are not shown from the day on)."""
    if seconds < 0.9995:
        milliseconds = 1000 * seconds
        return f"{milliseconds:.0f}ms" if milliseconds >= 9.95 else f"{milliseconds:.1f}ms"
    if seconds < 59.5:
        return f"{seconds:.0f}s" if seconds >= 9.95 else f"{seconds:.1f}s"
    minutes, seconds = divmod(round(seconds), 60)
    if minutes < 60:
        return f"{minutes}m{seconds:02d}s"
    hours, minutes = divmod(minutes, 60)
    if hours >= 24:
        days, hours = divmod(hours, 24)
        return f"{days}d{hours:02d}h"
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


#: Style of the filled part of the CPU bar: a neutral gray, as the use of the CPU is not hot or cold
CPU_STYLE = "#9a9a9a bold"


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


#: Character of the part of the rows bar that was loaded from persistence (a dotted line instead of the thick one)
STORED_CHAR = "┅"


#: Seconds that the mark of the memory limit takes to blink once (it is drawn half of them) in the live box
LIMIT_BLINK_PERIOD = 3.0


def limit_mark_visible() -> bool:
    """True during the first half of each `LIMIT_BLINK_PERIOD`."""
    return time.time() % LIMIT_BLINK_PERIOD < LIMIT_BLINK_PERIOD / 2


def labeled_bar(tracker: ConsoleReporter, width: int, filled: int, label: str, fill_style: str | None = None,
                reserved: int = 0, stored: int = 0, mark: int | None = None, block: int = 0, blink: bool = False,
                side: str = "") -> str:
    """Return the markup of a bar `width` characters wide: a dim thin outline (the track) whose first `filled`
    characters are a thick line in the filled style (`fill_style`, by default that of the tracker), with `label`
    centered in it (e.g. ' 24/36 ' or ' 34% '). The letters of the label follow the bar: they have the color of the
    fill where they are over the filled part and the color of the text labels where they are over the track.
    The last `reserved` characters are a part that may not be used (e.g., the RAM above the limit of the rows): where
    not filled, it is a faint dotted line, and a `|` marks where it begins, in its exact position, replacing what is there (but not the label: it is drawn next to it then),
    or the whole bar is reserved (then it is the bar where the limit falls that has the mark, and only that one).
    The first `stored` characters of the filled part are a dotted line (the rows that were loaded from persistence).
    `mark` is the position of a `|` (e.g., where the next save of the results is expected), unless it is over the label
    or the bar. With `block` (the width of the widest label), the label starts where it would if it were that wide and
    centered, so that it does not move when its figure has more or fewer digits. With `blink`, the `|` of the limit is
    only drawn half of each period (see `limit_mark_visible`): in a box that is drawn again and again.
    `side` is another text (e.g., ` Measuring `) at the left of the bar, in the same style as the label, if there is room for it
    before the label."""
    fill_style = fill_style or tracker.style_bar_complete
    label = label[:width]
    label_start = (width - max(len(label), min(block, width))) // 2
    side_start = 1
    if not side or side_start + len(side) + 1 > label_start:
        side = ""
    limit = width - max(0, min(width, reserved))
    # the mark of the limit never covers the label: if it falls on it, it is drawn next to it, on the side that is nearer
    mark_at = limit
    if label and label_start <= limit < label_start + len(label):
        after = label_start + len(label)
        mark_at = label_start - 1 if (limit - label_start < len(label) / 2 or after >= width) and label_start > 0 else after
    bar_str = ""
    for position in range(width):
        in_label = label_start <= position < label_start + len(label)
        letter = label[position - label_start] if in_label else \
            side[position - side_start] if side_start <= position < side_start + len(side) else None
        if position < filled:
            style, char = fill_style, letter if letter is not None else (STORED_CHAR if position < stored else "━")
        elif position >= limit:
            style, char = tracker.style_bar_reserved, letter if letter is not None else "┈"
        else:
            style, char = (tracker.style_text_label, letter) if letter is not None else (tracker.style_bar_track, "─")
        if position == mark_at and limit > 0 and mark_at < width and (not blink or limit_mark_visible()):
            style, char = tracker.style_bar_reserved_mark, "|"
        elif position == mark and letter is None:
            style, char = tracker.style_bar_save_mark, "|"
        bar_str += f"[{style}]{char}[/{style}]"
    return bar_str


def _flex_column() -> rich.table.Column:
    """Table column that takes all the width the other columns of the row leave."""
    return rich.table.Column(no_wrap=True, ratio=1)


#: Clock icon shown before the times (one cell wide)
TIME_ICON = "⏱"
#: Most rows that the description of the table takes in its progress box when it is in the box above
DESCRIPTION_MAX_ROWS = 3
#: Most rows that the live fields of the table take there
LIVE_MAX_ROWS = 3


class _TimedPanel(rich.panel.Panel):
    """Panel with the time elapsed in the top right corner of its border and, while it is known, the time expected to
    finish, as `43.0s ⏱+ 01m 02s`."""

    def __init__(self, renderable: rich.console.RenderableType, progress_tracker: ConsoleReporter, **kwargs) -> None:
        super().__init__(renderable, **kwargs)
        self.progress_tracker = progress_tracker
        self.left_title = self.title
        #: Width of the longest text of the times so far: the text is not shorter than that later, so that it does not
        #: move or flicker while the digits change or the expected time appears and goes
        self.times_width = 0

    def timed_title(self, width: int) -> rich.text.Text:
        """The title for a panel `width` characters wide: the left title and the elapsed time, with a line between."""
        tracker = self.progress_tracker
        left = rich.text.Text.from_markup(self.left_title)
        if not tracker.progress.finished:  # the spinner of the rows, before the name
            frame = tracker.spinner.render(time.monotonic())
            left = rich.text.Text.assemble(frame, " ", left)
        right = tracker.times_text()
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
        lines = self.progress_tracker.content_lines(console, width - 4)
        if not lines:
            yield from super().__rich_console__(console, options)
            return
        original = self.renderable
        self.renderable = rich.console.Group(*lines, original)
        try:
            yield from super().__rich_console__(console, options)
        finally:
            self.renderable = original


class _TableBody:
    """What the box of the table has, without its border or title: what the table does, its dataset and live fields, a blank row
    and the speed and the lines of the machines. It is in the current stage under the row of the table in the checklist."""

    def __init__(self, progress_tracker: ConsoleReporter) -> None:
        self.progress_tracker = progress_tracker

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        tracker = self.progress_tracker
        lines = tracker.content_lines(console, options.max_width)
        rest = tracker.group.renderables  # the lines of the nodes come right after the dataset
        if tracker.speed_fills_line():
            # the plot of the speed begins at the left edge, where the rest of the lines do (not after the columns of the progress)
            rest = [_FlexRenderable(lambda width: tracker.speed_markup(fill_width=width) or " " * width), *rest[1:]]
        yield rich.console.Group(*lines, *rest)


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
#: The bars of a host that stay in the progress box when the live box has the others (see `ConsoleReporter.split_bars`),
#: and those that go in the line of the machine, in the upper part of the box
JOB_BARS = (("jobs", "Jobs"),)
RESOURCE_BARS = (("cpu", "CPU"), ("ram", "RAM"), ("swap", "Swap"), ("disk", "Disk"))
SUMMARY_JOB_BARS = (("jobs", "Avg. Jobs"),)
SUMMARY_RESOURCE_BARS = (("cpu", "Avg. CPU"), ("ram", "Peak RAM"))
#: The bars whose width fits their label; the others share the rest of the line
FITTED_BARS = ("jobs", "swap", "disk")
#: The bars that are dropped, in this order, from a line where they do not all fit
DROPPED_BARS = ("disk", "swap", "io", "cpu", "ram")
#: Figure that the fitted bars (swap, disk) are as wide as: all the figures of the percentages have its width
WIDEST_FIGURE = "100%"
#: Characters added to the swap and disk bars on top of what their label needs
FITTED_EXTRA_WIDTH = 2
#: Lines of the swap and disk bars at each side of their label, and the layouts (lines at each side, short names) that are
#: tried in order when the bars of a host are in a line that may be narrow
FITTED_PADDING = 1
FITTED_LAYOUTS = ((FITTED_PADDING, False), (FITTED_PADDING, True))
#: The short names of the bars in the narrowest lines
COMPACT_NAMES = {"swap": "Swp", "disk": "Dsk"}
#: The bars of resources with the width of their label and some lines at each side: the RAM is the one that takes all
#: the rest of the line
FITTED_RESOURCES = ("cpu", "swap", "disk")
#: Narrowest bar that shares the rest of the line; if the bars of a host do not fit, some are dropped (see
#: DROPPED_BARS)
MIN_BAR_WIDTH = 10
#: Longest part shown of the name of a host, before its bars with several hosts
HOST_NAME_WIDTH = 16
#: Width that those names may be cut to in narrow lines
SHORT_HOST_NAME_WIDTH = 8


def fitted_width(label: str) -> int:
    """Width of a bar that fits `label`, with a little of the bar visible at each side."""
    return len(label) + 2


#: Characters of the plot of the speed (a line of blocks of eight heights, one sample per character) and of its text,
#: `12.35 rows/s` (the unit says what it is)
SPEED_PLOT_WIDTH = 14
#: The heights of the plot, from the lowest: blocks of seven heights (not the full block, so that the plots of two rows do not touch)
PLOT_LEVELS = "▁▂▃▄▅▆▇"
SPEED_VALUE_WIDTH = 12
SPEED_TEXT_WIDTH = SPEED_VALUE_WIDTH
#: After the plot of the speed, a blank and the time that it spans after a double arrow (e.g. `↔10m00s`, in the first line
#: only: the others keep the room)
SPAN_MARK = "↔"
SPEED_SCALE_WIDTH = 0  # the time that the plot spans is in the bottom line of the screen (F7)
SPEED_SCALE_SLOT = 0
#: Panel widths from which the speed has its text and the plot after it
SPEED_TEXT_MIN_WIDTH = 100
SPEED_PLOT_MIN_WIDTH = 120
#: Characters that the panel widths count for more for the speed when the lines of the hosts only have the jobs
SPLIT_SPEED_EXTRA_WIDTH = 45


def speed_text(speed: float | None) -> str:
    """Short text of a speed in rows per second, e.g. '12.35 rows/s', or the time per row of slow ones, e.g. '3m10s/row'.
    Empty if it is not known."""
    if not speed:
        return ""
    if speed < 0.1:
        return f"{format_duration(1 / speed)}/row"
    for decimals in (2, 1, 0):
        text = f"{speed:.{decimals}f} rows/s"
        if len(text) <= SPEED_VALUE_WIDTH:
            return text
    return f"{speed:.0f}/s"


def speed_plot(values: Sequence[float | None], top: float, width: int = SPEED_PLOT_WIDTH) -> str:
    """A plot of `width` characters of seven heights (blocks) that follows `values` (the rows per second, in equal periods,
    at most `width` of them): the higher the block, the faster, up to `top` at the top. The last value is at the right
    end: with fewer values than characters, the first characters (the time before the computation began) are blank, so
    that the plot grows to the left. Zero has no block. Blank if there are no values."""
    if not values or not top:
        return " " * width
    values = list(values)[-width:]
    top_level = len(PLOT_LEVELS) - 1
    line = "".join(" " if not value or value <= 0 else
                   PLOT_LEVELS[min(top_level, max(0, int(len(PLOT_LEVELS) * value / top)))] for value in values)
    return " " * (width - len(line)) + line


def speed_cell(tracker: ConsoleReporter, speed: float | None, history: Sequence[float], top: float, width: int,
               plot_after: bool = False, scale: str | None = None) -> str:
    """Markup of the speed column, exactly `width` cells wide: a plot of the rows per second so far, scaled to
    `top` (the same for all the lines of the box), and `12.35 rows/s` after it, or before it with `plot_after`. Narrower
    than the plot and text, only the text is shown, if it fits; 0 gives an empty string. The plot is all the width that the
    text and the room of the time scale leave; the underline of its bottom is the axis of the time, in all its width, also where
    there is no data. `scale` (None for none) is the time that the plot spans, written after it."""
    if width < SPEED_TEXT_WIDTH:
        return ""
    value = tracker.style_text_speed
    text = f"[{value}]{speed_text(speed) or '- rows/s':>{SPEED_VALUE_WIDTH}}[/{value}]"
    if width < SPEED_TEXT_WIDTH + 1 + SPEED_PLOT_WIDTH:
        return text + " " * (width - SPEED_TEXT_WIDTH)
    plot_width = width - SPEED_TEXT_WIDTH - 1 - SPEED_SCALE_SLOT
    line = speed_plot(history, top, plot_width)
    # the underline of its bottom is the axis of the time, in all the width: the extent of the plot is known even where there is no data
    plot = f"[{tracker.style_bar_complete} underline]{line}[/]"
    label = ""  # the time that the plot spans is in the bottom line of the screen (F7)
    if plot_after:
        return f"{text} {plot}{label}"
    return f"{plot} {text}{label}"


def percent_text(fraction: float | None) -> str:
    """A fraction as a percentage, always 4 characters wide (e.g. '  5%', ' 45%', '100%'), '-' if not known."""
    return "-".rjust(len(WIDEST_FIGURE)) if fraction is None else f"{100 * fraction:.0f}%".rjust(len(WIDEST_FIGURE))


def close_figure(text: str) -> str:
    """The label of a bar with the figure right after its name and no blanks around it other than one at each end, e.g.
    ` CPU:  5% ` is ` CPU:5% ` (the bar centers it, and the blanks that made the figures as wide as their longest value
    are not needed)."""
    return " " + re.sub(r":\s+", ":", text.strip()) + " "


def usage_bars(tracker: ConsoleReporter, usage: Mapping[str, Any] | None, width: int,
               bars: Sequence[tuple[str, str]] = HOST_BARS, labels: Mapping[str, str | list[str]] | None = None,
               reserved: Mapping[str, float] | None = None, host: str | None = None,
               speed: str | None = None, blink: bool = False) -> str:
    """Return the markup of bars that share `width` characters with one space between them, for the jobs and the CPU,
    RAM, swap and disk used in `usage` (see `enb._console.reporting.system_usage`, plus the keys `cpu`, a fraction, and `jobs`,
    a tuple (running, allowed); values may be None). The label (e.g. "RAM: 18%" or "Jobs: 7/24") is inside each bar,
    which is filled in proportion to the usage, with the color of its heat (blue, green, orange, red) except the jobs
    bar, which has the color of the rows bar. The jobs bar fits its longest label, and the swap and disk bars a label
    with a two-digit figure, the same whatever their value, so that the bars of every host line up (see `FITTED_BARS`);
    the others share the rest. `labels` maps keys to a preferred label, or a list of them in order of preference: the
    first one that fits is used. `reserved` maps keys to the fraction at the right end of that bar that may not be used
    (see `labeled_bar`), e.g. {"ram": 0.1}. `host` is the markup of what is placed before the bars (see
    `host_prefix`). `speed` is the markup of the speed column placed between that and the bars (see `speed_cell`; the
    width of the markup is that of the column), or None for no column. With `blink`, the mark of the memory limit blinks
    (see `labeled_bar`)."""
    def fraction(used: float | None, total: float | None) -> float | None:
        return None if used is None or not total else min(1.0, max(0.0, used / total))
    usage = usage or {}
    cpu = usage.get("cpu")
    running, allowed = usage.get("jobs") or (0, 0)
    fractions = dict(jobs=min(1.0, max(0.0, running / allowed)) if allowed and running is not None else None,
                     cpu=None if cpu is None else min(1.0, max(0.0, cpu)),
                     ram=fraction(usage.get("ram_used"), usage.get("ram_total")),
                     swap=fraction(usage.get("swap_used"), usage.get("swap_total")),
                     disk=fraction(usage.get("disk_used"), usage.get("disk_total")))
    def figure_of(key: str) -> str:
        # always as wide as its longest value, so that the labels of the bars of all the lines align
        if key == "jobs":
            digits = len(str(allowed))
            return "-".rjust(2 * digits + 1) if running is None else f"{running:>{digits}}/{allowed}"
        return percent_text(fractions[key])

    def preferred_labels(key: str) -> list[str]:
        preferred = (labels or {}).get(key) or []
        return [preferred] if isinstance(preferred, str) else list(preferred)

    # The width of swap and disk does not depend on their current value (neither over time nor between hosts): their label
    # with a two-digit figure and FITTED_PADDING lines at each side, so that the bars of all the hosts start at the same
    # column. If the line is narrow they have less padding and then the shorter names (see COMPACT_NAMES) before any
    # bar is dropped
    bars = list(bars)
    if speed:
        bars.insert(0, ("speed", ""))
    name_width = 0 if host is None else rich.text.Text.from_markup(host).cell_len + 1

    def layout(padding: int, compact: bool) -> tuple[list[tuple[str, str]], dict[str, int]]:
        chosen = [(key, COMPACT_NAMES.get(key, label) if compact else label) for key, label in bars]
        fitted = {}
        for key, label in chosen:
            if key in FITTED_RESOURCES and not label.startswith("Avg."):  # the summary has them share the line
                # the label is as wide as the widest (0 to 100%) and does not move; a line character at each side of
                # it, never more
                fitted[key] = len(f" {label}:100% ") + 2 * padding
        if any(key == "jobs" for key, _ in chosen):
            # the same width whatever the count, with room for a longer name than "Jobs"
            fitted["jobs"] = tracker.jobs_bar_width() + len(dict(chosen)["jobs"]) - len("Jobs")
        if speed:
            fitted["speed"] = rich.text.Text.from_markup(speed).cell_len
        return chosen, fitted

    def needed(chosen: Sequence[tuple[str, str]], fitted: Mapping[str, int]) -> int:
        return sum(fitted.get(key, MIN_BAR_WIDTH) for key, _ in chosen) + len(chosen) - 1 + name_width

    for padding, compact in FITTED_LAYOUTS:
        bars_now, fitted = layout(padding, compact)
        if needed(bars_now, fitted) <= width:
            break
    bars = bars_now
    for dropped in DROPPED_BARS:
        if len(bars) > 1 and needed(bars, fitted) > width:
            bars = [bar for bar in bars if bar[0] != dropped]
    shared = [key for key, _ in bars if key not in fitted]
    left = width - (len(bars) - 1) - name_width - sum(fitted[key] for key, _ in bars if key in fitted)
    base, extra = divmod(max(0, left), len(shared)) if shared else (0, 0)
    widths = {key: base + (1 if rank < extra else 0) for rank, key in enumerate(shared)}
    parts = [] if host is None else [host]
    for key, label in bars:
        if key == "speed":
            parts.append(speed)
            continue
        bar_width = widths[key] if key in widths else min(fitted[key], max(1, width - name_width))
        value = fractions[key]
        figure = figure_of(key)
        # the figure of the CPU, swap and disk keeps its width (the `%` does not move, the number has the blanks)
        text = f" {label}:{figure} " if key in ("cpu", "swap", "disk") else close_figure(f" {label}: {figure} ")
        fitting = [close_figure(t) for t in preferred_labels(key) if len(close_figure(t)) <= bar_width]
        if fitting:
            text = fitting[0]
        elif len(text) > bar_width:
            text = f" {figure.strip()} "
        filled = 0 if not value else max(1, round(bar_width * value))
        style = None if value is None or key == "jobs" else CPU_STYLE if key == "cpu" else heat_style(value)
        share = ((reserved or {}).get(key) or 0.0) if value is not None else 0.0  # nothing on a bar without data
        parts.append(labeled_bar(tracker, bar_width, filled, text, style,
                                 reserved=max(1, round(bar_width * share)) if share > 0 else 0, blink=blink))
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
        days, hours = divmod(hours, 24)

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

        return ((f"{value_tag_start}{days}{value_tag_end}{unit_tag_start}d{unit_tag_end} " if days else "")
                + (f"{value_tag_start}{hours:02d}{value_tag_end}{unit_tag_start}h{unit_tag_end} "
                   if hours or days else "")
                + (f"{value_tag_start}{minutes:02d}{value_tag_end}{unit_tag_start}m{unit_tag_end} "
                   if minutes or days else "")
                + (f"{value_tag_start}{seconds:02d}{value_tag_end}{unit_tag_start}s{unit_tag_end}"
                   if minutes or hours or days else
                   (f"{value_tag_start}{seconds}{value_tag_end}"
                    + (f"{unit_tag_start}s{unit_tag_end}" if decimals <= 0 else "")
                    + ((f"{value_tag_start}."
                        f"{second_fraction_formatter.format(second_fraction)[2:]}"
                        f"{value_tag_end}"
                        f"{unit_tag_start}s{unit_tag_end}")
                       if decimals > 0 else "")
                    ))
                )


def _with_remaining(steps: list[dict[str, Any]], reporter: ConsoleReporter) -> list[dict[str, Any]]:
    """The steps, with the time expected to remain (`remaining`) in the table that is running now, if it is known."""
    remaining = reporter.row_task.time_remaining if reporter.row_task is not None else None
    running = [step for step in steps if step["kind"] == "table" and step["state"] == "running"]
    if remaining and running:
        running[-1]["remaining"] = remaining
    for step in steps:
        if step["kind"] != "table":
            continue
        if step["state"] == "done":
            step["fraction"] = 1.0
        elif step["state"] == "running" and reporter.row_task is not None and reporter.row_task.total:
            step["fraction"] = min(1.0, reporter.row_task.completed / reporter.row_task.total)
        else:
            step["fraction"] = enb._console.estimate.table_fraction(step["label"])
    return steps


def _with_stage_progress(stages: Sequence[Mapping[str, Any]], steps: Sequence[Mapping[str, Any]]
                         ) -> list[dict[str, Any]]:
    """The stages, with the progress of the one that runs (`fraction`) that of its tables so far: the mean of the fractions of
    those that are done (1), the one that runs and the ones to come whose stored part is known. It is the estimate of the
    stages if none of its tables has one."""
    stages = [dict(stage) for stage in stages]
    fractions = [step["fraction"] for step in steps if step["kind"] == "table" and step.get("fraction") is not None]
    if fractions:
        for stage in stages:
            if stage["state"] == "current":
                stage["fraction"] = sum(fractions) / len(fractions)
    return stages


#: Narrowest the progress box can be to be drawn in the current stage column (else it goes below the box)
EMBEDDED_MIN_WIDTH = 72


#: The bars of a machine in the box above, with the label of their column: key, label. Each is a line that fills, with the
#: figure of the percentage centered inside
MACHINE_BARS = (("cpu", "CPU"), ("ram", "RAM"), ("swap", "Swap"), ("io", "IO"), ("disk", "Space"))
#: Width of the bars of the CPU, swap and disk (the memory takes what the others leave, at least `MACHINE_MEM_MIN_WIDTH`)
#: What joins the RAM and the swap bars of a machine (the other bars are separated by a blank)
RAM_SWAP_JOINT = "+"
MACHINE_BAR_WIDTH = 10
MACHINE_MEM_MIN_WIDTH = 10
#: The least that the blocks of the CPUs take, and what replaces the last ones if not all of them fit
MACHINE_BLOCKS_MIN_WIDTH = 8
CPUS_CUT = "···"
#: Style of the labels of the columns of the machines
COLUMN_LABEL_STYLE = "#8a8a8a"


def machine_columns(width: int, label_width: int, most: int) -> tuple[int, list[str], dict[str, int]]:
    """How a line of a machine of `width` characters is divided: the width of the blocks of the CPUs (`most` of them
    if they fit, never fewer than MACHINE_BLOCKS_MIN_WIDTH), the keys of the bars that are shown and their widths.
    If the line is narrow the bars are dropped, in the order of DROPPED_BARS (the memory is the last one). The memory bar
    takes all that is left."""
    keys = [key for key, _ in MACHINE_BARS]

    # with `-v` the RAM column has room for the model of the RAM in its title (see `statistics_line`)
    ram_minimum = max(MACHINE_MEM_MIN_WIDTH, MODEL_TITLE_WIDTH if enb.config.options.verbose else 0)

    def minimum(shown: Sequence[str]) -> int:
        return sum(ram_minimum if key == "ram" else MACHINE_BAR_WIDTH for key in shown) + len(shown)

    base = label_width + 1 + MACHINE_BLOCKS_MIN_WIDTH + 2  # the count, the blocks and a gap
    for dropped in DROPPED_BARS:
        if len(keys) > 1 and base + minimum(keys) > width:
            keys = [key for key in keys if key != dropped]
    blocks = min(most, max(MACHINE_BLOCKS_MIN_WIDTH, width - label_width - 1 - 2 - minimum(keys)))
    left = width - (label_width + 1 + blocks + 2) - (len(keys) - 1)
    widths = {key: MACHINE_BAR_WIDTH for key in keys if key != "ram"}
    widths["ram"] = max(0, left - sum(widths.values())) if "ram" in keys else 0
    return blocks, keys, widths


def machine_bar(tracker: ConsoleReporter, width: int, fraction: float | None, key: str, share: float = 0.0) -> str:
    """The markup of the bar of a resource of a machine: a line that fills in proportion to `fraction`, with the
    percentage centered in it (see `labeled_bar`). `share` is the part at the right end that may not be used, where the
    single mark of the limit is (which does not blink)."""
    figure = percent_text(fraction).strip()
    filled = 0 if not fraction else max(1, round(width * fraction))
    style = None if fraction is None else CPU_STYLE if key in ("cpu", "io") else heat_style(fraction)
    # no `block`: the figure is centered like the label of its column (the header), whatever its digits
    return labeled_bar(tracker, width, filled, f" {figure} ", style,
                       reserved=max(1, round(width * share)) if share > 0 and fraction is not None else 0)


def machine_nodes(reporter: ConsoleReporter) -> list[dict[str, Any]]:
    """The machines of the box above, each with `bars`: a function of the width that gives the markup of its CPUs, as
    blocks, and its CPU, memory, swap and disk bars; and, in the first one, `header`: the same for the labels of the
    columns. The machines of the ray cluster, or this one if there is no cluster."""
    progress = reporter.progress
    if progress.nodes:
        machines = [dict(name=node["name"], head=node.get("head"), cpus=node.get("cpus"), state=node.get("state"),
                         running=max(0, (node.get("running") or 0) - (node.get("waiting") or 0)),
                         waiting=node.get("waiting") or 0,
                         # the CPUs of the machine (blocks left out by the limit are shown too), not only those of ray
                         total_cpus=max(node.get("total_cpus") or 0, (node.get("usage") or {}).get("cpu_count") or 0,
                                        node.get("cpus") or 0) or None,
                         usable_cpus=node.get("cpus"),
                         usage=dict(node.get("usage") or {}, cpu=node.get("cpu")), reserved=node.get("reserved"),
                         ram_scale=None) for node in progress.nodes]
    else:
        machines = [dict(name=socket.gethostname(), head=True, cpus=progress.max_jobs, state="joined",
                         running=progress.running_jobs, waiting=progress.waiting_rows,
                         total_cpus=max(os.cpu_count() or 1, progress.max_jobs or 0),
                         max_cpus=enb.parallel._limits.local_ceiling(progress.max_jobs), usage=progress.host_usage(),
                         reserved=progress.reserved,
                         ram_scale=progress.ram_scale)]

    for machine in machines:  # the limits that the user set while the stage runs (see enb.parallel._limits)
        # The most that the limit can be: all the CPUs of this machine (the local pool grows), or those that ray has in
        # the node
        machine.setdefault("max_cpus", machine["cpus"] or machine["total_cpus"])
        chosen = enb.parallel._limits.effective("cpu", machine["name"])
        if chosen is not None:
            machine["cpus"] = max(1, min(int(chosen), machine["max_cpus"] or int(chosen)))
        memory = enb.parallel._limits.effective("memory", machine["name"])
        if memory is not None:
            usage = machine["usage"] or {}
            machine["reserved"] = reporting.reserved_for_fraction(float(memory), usage.get("ram_total"),
                                                                  usage.get("swap_total"))
    most = max([machine["total_cpus"] or machine["cpus"] or 0 for machine in machines] + [1])
    most_allowed = max([machine["cpus"] or 0 for machine in machines] + [1])
    most_left_out = max([max(0, (machine["total_cpus"] or 0) - (machine["cpus"] or 0)) for machine in machines] + [0])
    digits, left_digits = len(str(most_allowed)), len(str(most_left_out))
    label_width = 2 * digits + left_digits + 2

    def fractions_of(usage: Mapping[str, Any]) -> dict[str, float | None]:
        def fraction(used: float | None, total: float | None) -> float | None:
            return None if used is None or not total else min(1.0, max(0.0, used / total))
        cpu = usage.get("cpu")
        return dict(cpu=None if cpu is None else min(1.0, max(0.0, cpu)),
                    ram=fraction(usage.get("ram_used"), usage.get("ram_total")),
                    swap=fraction(usage.get("swap_used"), usage.get("swap_total")),
                    io=usage.get("io_busy") if usage.get("io_busy") is None else min(1.0, max(0.0, usage["io_busy"])),
                    disk=fraction(usage.get("disk_used"), usage.get("disk_total")))

    def bars_of(machine: Mapping[str, Any]) -> Callable[[int], str]:
        def bars(width: int) -> str:
            # running/idle/left out by the limit, in the colors of the blocks, with the slashes in columns (the numbers right
            # aligned), then all the CPUs of the machine as blocks (the same scale in all the machines): green and filled the
            # ones in use, purple and filled the ones that may be used, outlined and dim the ones that the limit leaves
            # out, with the mark of the CPU limit between those, and after them the bars of the resources
            cpus = machine["cpus"] or 0
            total = max(cpus, machine["total_cpus"] or 0)
            idle, left_out = max(0, cpus - machine["running"]), max(0, total - cpus)
            label = (f"[bold {BLOCK_USED_STYLE}]{machine['running']:>{digits}}[/]/"
                     f"[{BLOCK_ALLOWED_STYLE}]{idle:>{digits}}[/{BLOCK_ALLOWED_STYLE}]/"
                     f"[{BLOCK_LIMITED_STYLE}]{left_out:>{left_digits}}[/{BLOCK_LIMITED_STYLE}]")
            blocks, keys, widths = machine_columns(width, label_width, most + 1)  # + the mark of the limit
            workers = f"{label} " + worker_blocks(reporter, machine["running"], cpus, total, 1, machine["waiting"],
                                                  limit=blocks, mark=left_out > 0)
            workers += " " * max(0, blocks - rich.text.Text.from_markup(workers).cell_len + label_width + 1)
            fractions, reserved = fractions_of(machine["usage"]), machine["reserved"] or {}
            shown = [key for key in keys if widths[key] > 0]
            parts = [machine_bar(reporter, widths[key], fractions[key], key, reserved.get(key) or 0.0) for key in shown]
            if not parts:
                return workers
            out = workers + " " + parts[0]
            for key, part in zip(shown[1:], parts[1:]):  # the swap goes after the RAM that it adds to: a `+` joins them
                out += (RAM_SWAP_JOINT if key == "swap" and "ram" in shown else " ") + part
            return out
        return bars

    def header(width: int) -> str:
        """The labels of the columns, over the blocks and bars of `bars`."""
        blocks, keys, widths = machine_columns(width, label_width, most + 1)
        names = dict(MACHINE_BARS)
        parts = [f"{'Workers':^{label_width + 1 + blocks}}"]  # over the count and the blocks together
        for key in keys:
            if widths[key] <= 0:
                continue
            title = f"[{COLUMN_LABEL_STYLE}]{names[key]}[/{COLUMN_LABEL_STYLE}]"
            if key == "ram" and enb.config.options.verbose:
                # the model of the RAM of the rows after the title of the column, if it fits; its place stays blank when it is not
                # known (the table is done), so that the title does not move
                model = statistics_line(reporter.progress, widths[key]) if not reporter.progress.stopped else None
                shown = f"{title} {model if model is not None else ' ' * MODEL_TEXT_WIDTH}"
                if rich.text.Text.from_markup(shown).cell_len <= widths[key]:
                    title = shown
            padding = max(0, widths[key] - rich.text.Text.from_markup(title).cell_len)
            parts.append(" " * (padding // 2) + title + " " * (padding - padding // 2))
        head = f"{parts[0]}"
        return f"[{COLUMN_LABEL_STYLE}]{head}[/{COLUMN_LABEL_STYLE}]" + " " + " ".join(parts[1:])

    result = [dict(machine, bars=bars_of(machine)) for machine in machines]
    result[0]["header"] = header
    return result


class _PanelBelow:
    """The progress box of the table, drawn below the box above, unless the box above has it in its current stage."""

    def __init__(self, reporter: ConsoleReporter) -> None:
        self.reporter = reporter

    def __rich_console__(self, console: rich.console.Console,
                         console_options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        if not self.reporter.panel_embedded:
            yield self.reporter.panel


class _ConfigurationAbove:
    """The box of the machines (with the CPU, RAM, swap and disk of each), the settings and the stages, drawn above the
    box of the table while it is live. When the terminal has the height, the progress box of the table is in the
    `current stage` column of the stages, at its bottom, narrower because it only has the jobs of each host; else it is
    below. It is read every time that it is drawn, so that it follows `enb.config.options` and the nodes. It is not
    in the final box of the table, which stays in the terminal: the next one has its own below it."""

    def __init__(self, reporter: ConsoleReporter) -> None:
        self.reporter = reporter

    def __rich_console__(self, console: rich.console.Console,
                         console_options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        reporter = self.reporter
        reporter.panel_embedded, reporter.embedded_width = False, None
        if reporter.configuration_hidden:
            return
        from enb._console import boxes, plan, settings  # pylint: disable=import-outside-toplevel
        if not settings.live_box_is_shown():
            return
        try:
            nodes = machine_nodes(reporter)
            settings.last_nodes[:] = [{key: value for key, value in node.items() if key not in ("bars", "header", "footer")}
                                      for node in nodes]
            steps = _with_remaining(enb._console.steps.steps(), reporter)
            data = dict(kind="startup", settings=settings.current_dict(),
                        stages=_with_stage_progress(plan.stage_plan(), steps),
                        project_path=plan.project_path(), scroll=True, steps=steps, nodes=nodes)

            def progress(width: int, description: str | None = None, body: bool = False) -> rich.console.RenderableType:
                reporter.embedded_width, reporter.embedded_description = width, description
                return _TableBody(reporter) if body else reporter.panel

            # One checkbox per row, with the progress box in the current stage, if the terminal has the height for it
            expanded = boxes.box(dict(data, expanded=True, progress=progress,
                                      table_row=reporter.progress_cell, save_bar=reporter.save_cell,
                                      table_times=lambda: (reporter.progress.elapsed, reporter.row_task.time_remaining or None),
                                      table_name=None if reporter.progress.finished else (
                                          reporter.panel.left_title and rich.text.Text.from_markup(reporter.panel.left_title).plain)))
            lines = len(console.render_lines(expanded, console_options, pad=False))
            if lines <= (reporter.available_height or console.size.height - 1) \
                    and (reporter.embedded_width is None or reporter.embedded_width >= EMBEDDED_MIN_WIDTH):
                reporter.panel_embedded = reporter.embedded_width is not None  # else the progress goes below
                yield expanded
            else:
                # The stages compacted (one row), with the table that runs in a section of the box if it fits
                reporter.embedded_width = None
                compact = boxes.box(dict(data, progress=progress))
                lines = len(console.render_lines(compact, console_options, pad=False))
                if lines <= (reporter.available_height or console.size.height - 1) \
                        and reporter.embedded_width is not None and reporter.embedded_width >= EMBEDDED_MIN_WIDTH:
                    reporter.panel_embedded = True
                    yield compact
                else:
                    reporter.embedded_width = None
                    yield boxes.box(data)
        except Exception as ex:  # pylint: disable=broad-except
            reporter.panel_embedded, reporter.embedded_width = False, None
            enb.logger.debug(f"Cannot draw the settings above the progress: {ex!r}")

    def __rich_measure__(self, console: rich.console.Console,
                         console_options: rich.console.ConsoleOptions) -> rich.measure.Measurement:
        return rich.measure.Measurement(console_options.max_width, console_options.max_width)


class _RowProgressColumn(_ProgressTextColumn):
    """Display the completed and total rows, `Rows: x/y`, and the speed of the whole computation after it (see
    `ConsoleReporter.speed_markup`), above the names, rows and speed of the hosts of the lines below. The completion
    percentage is in the rows bar."""

    def get_render_str(self) -> str:
        tracker = self.progress_tracker
        digits = len(str(self.row_task.total))
        completed = f"{self.row_task.completed:0{digits}d}"
        total = str(self.row_task.total)
        # The speed column of the lines of the hosts comes after their names and rows: as wide as those, so that the
        # speed of the whole computation starts where it does (and the bar of the rows, where their bars do). Without
        # the speed, with a single host, the first bar of its line is under the rows
        if tracker.speed_fills_line():
            return ""  # the plot has the line (see `_BlankFlexColumn`)
        speed = tracker.speed_markup()
        columns = tracker.host_columns() if tracker.shows_host_names() else None
        if columns is not None and columns.figure_width and columns.name_width >= len("Rows:") \
                and columns.cohort_width >= len(total):
            # With the lines of the hosts below: `Rows:` right-aligned with their names (its colon in their last column), the
            # total over the cohorts (or where they would be) and the rows done so far right-aligned with the sum of their rows
            blank = columns.name_width + 1 + columns.cohort_width + 1 + columns.figure_width
            return " " * blank + (f" {speed}" if speed else "")
        width = tracker.host_columns().width if speed or tracker.shows_host_names() else tracker.jobs_bar_width()
        return " " * max(width, len(f"Rows: {completed}/{total}")) + (f" {speed}" if speed else "")


def cohort_bar(names: str, fraction: float | None, width: int) -> str:
    """The markup of the names of the cohorts of a machine, padded to `width`, as a bar: the part of the text that is the
    `fraction` of the rows of its cohorts that is done in COHORT_STYLE and the rest in COHORT_PENDING_STYLE (all in
    COHORT_STYLE if it is not known). It is complete only when the fraction is 1."""
    padding = " " * max(0, width - len(names))
    if fraction is None:
        done = len(names)
    else:
        done = len(names) if fraction >= 1 else int(max(0.0, fraction) * len(names))
    parts = [(names[:done], COHORT_STYLE), (names[done:], COHORT_PENDING_STYLE)]
    return "".join(f"[{style}]{rich.markup.escape(text)}[/{style}]" for text, style in parts if text) + padding


def host_prefix(tracker: ConsoleReporter, columns: HostColumns, name: str) -> str:
    """Markup of what goes before the bars of the line of a host: its name and its rows. With `name` "", blank."""
    text = rich.markup.escape(f"{name[:columns.name_width]:>{columns.name_width}}")
    markup = f"[{tracker.style_text_label}]{text}[/{tracker.style_text_label}]"
    if columns.cohort_width:  # what the machine runs of the dataset, after its name
        markup += f" {cohort_bar(columns.cohorts.get(name, '')[:columns.cohort_width], columns.fractions.get(name), columns.cohort_width)}"
    if columns.figure_width:
        figure = f"{columns.figures.get(name, ''):>{columns.figure_width}}"
        padding, count, rest = re.match(r"( *)(\d*)(.*)", figure).groups()
        markup += f" {padding}"
        if count:
            markup += f"[{tracker.style_text_completed}]{count}[/{tracker.style_text_completed}]"
        if rest:
            markup += f"[{tracker.style_text_total}]{rest}[/{tracker.style_text_total}]"
    return markup


def summary_line(tracker: ConsoleReporter, name: str | None, entry: Mapping[str, Any], width: int, indent: int = 0,
                 reserved: Mapping[str, float] | None = None, speed: str | None = None,
                 bars: Sequence[tuple[str, str]] = SUMMARY_BARS) -> str:
    """The line of a host once the computation is done: bars like those of `host_line` with the average jobs and CPU and
    the peak RAM of the `entry` of :attr:`enb._console.reporting.TableProgress.summary`. `name` as in `host_line`; next
    to it, if rows were computed, how many by this host, their share and the failed ones (see
    `ConsoleReporter.host_rows_figures`)."""
    line = " " * indent
    rest = width - indent
    if rest >= 6:
        jobs = None if entry["jobs"] is None else int(round(entry["jobs"]))
        usage = dict(jobs=(jobs, entry["cpus"]), cpu=entry["cpu"],
                     ram_used=entry["ram_peak"], ram_total=entry["ram_total"],
                     swap_used=entry["swap_peak"], swap_total=entry["swap_total"])
        host = None if name is None and not speed else host_prefix(tracker, tracker.host_columns(rest), name or "")
        line += usage_bars(tracker, usage, rest, bars=bars, host=host,
                           reserved=reserved, speed=speed)
    return line


#: Characters of a block of the jobs of a machine: running, waiting for memory and idle, all the same glyph (fonts draw filled
#: and outlined squares in different sizes, and some of them not as the same row of a terminal); the state is its color. And
#: the heights of a group of CPUs that are drawn as one character, from none to all running
BLOCK_RUNNING = BLOCK_WAITING = BLOCK_IDLE = "■"
#: In the table of the machines, a worker that is available but has no row is a line, not a fill (in purple)
BLOCK_AVAILABLE = "□"
BLOCK_LEVELS = "▁▂▃▄▅▆▇█"
#: Characters that the count of jobs after the blocks takes (` 12/24`)
BLOCK_COUNT_WIDTH = 8


def job_blocks(tracker: ConsoleReporter, running: int, allowed: int, per_char: int = 1, waiting: int = 0) -> str:
    """The markup of the jobs of a machine as blocks, one per CPU (`allowed`): full for the ones running, with a mark
    for the ones that wait for memory (they have a CPU but do not run) and empty for the idle ones. When there are more
    CPUs than characters, `per_char` CPUs share a character, drawn as a column as high as the share of them that run
    (so that the scale is the same in all the machines: one character is always `per_char` CPUs)."""
    styles = (tracker.style_bar_complete, tracker.style_bar_status.split()[0], tracker.style_bar_track)
    if per_char <= 1:
        glyphs = [(BLOCK_RUNNING, styles[0])] * running + [(BLOCK_WAITING, "#e6c15c")] * waiting
        glyphs = glyphs[:allowed] + [(BLOCK_IDLE, styles[2])] * max(0, allowed - len(glyphs))
    else:
        glyphs = []
        for start in range(0, allowed, per_char):
            members = min(per_char, allowed - start)
            active = max(0, min(members, running - start))
            level = round(len(BLOCK_LEVELS) * active / members)
            if level:
                glyphs.append((BLOCK_LEVELS[level - 1], styles[0]))
            elif waiting and start < running + waiting:
                glyphs.append((BLOCK_LEVELS[0], "#e6c15c"))
            else:
                glyphs.append((BLOCK_LEVELS[0], styles[2]))
    return "".join(f"[{style}]{glyph}[/{style}]" for glyph, style in glyphs)


#: The CPUs that run (a green block), the ones that may be used but do not (a purple block) and the ones that the limit
#: leaves out (a dark gray block): the same glyph, only its color tells
BLOCK_USED_STYLE = BLOCK_ALLOWED_STYLE = "#3fb950"  # the same green: bold for the CPUs that work, regular for those that may
BLOCK_LIMITED, BLOCK_LIMITED_STYLE = "□", "#5c5c5c"  # an outline, as the workers that are available but idle


def worker_blocks(tracker: ConsoleReporter, running: int, allowed: int, total: int, per_char: int = 1,
                  waiting: int = 0, limit: int | None = None, mark: bool = False) -> str:
    """The markup of all the CPUs (`total`) of a machine as blocks, the same glyph for all: bold green the ones that are running, regular
    green (an outline) the ones that may run (`allowed`) but are not, dark gray the ones that the limit leaves out. As in
    `job_blocks`, `per_char` CPUs can share a character, drawn as a column as high as the share of them that run (green)
    or, if none runs, that may run (regular green); `waiting` is how many of the running ones wait for memory (yellow). If there are more
    characters than `limit`, the last ones are `CPUS_CUT`. With `mark`, the mark of the CPU limit (which does not blink) is between the CPUs that
    may run and those that the limit leaves out."""
    wait = "#e6c15c"
    glyphs = []
    for start in range(0, max(total, allowed), per_char):
        members = min(per_char, max(total, allowed) - start)
        active = max(0, min(members, running - start))
        usable = max(0, min(members, allowed - start))
        if active:
            glyphs.append((BLOCK_LEVELS[round(len(BLOCK_LEVELS) * active / members) - 1] if per_char > 1
                           else BLOCK_RUNNING, f"bold {BLOCK_USED_STYLE}"))
        elif waiting and start < running + waiting:
            glyphs.append((BLOCK_WAITING, wait))
        elif usable:
            glyphs.append((BLOCK_LEVELS[max(0, round(len(BLOCK_LEVELS) * usable / members) - 1)] if per_char > 1
                           else BLOCK_AVAILABLE, BLOCK_ALLOWED_STYLE))
        else:
            glyphs.append((BLOCK_LIMITED if per_char == 1 else BLOCK_LEVELS[0], BLOCK_LIMITED_STYLE))
    if mark and 0 < allowed < len(glyphs):
        glyphs.insert(allowed, ("|", tracker.style_bar_reserved_mark))
    if limit is not None and len(glyphs) > limit:  # not all fit: the last displayable ones are replaced by dots
        cut = min(len(CPUS_CUT), limit)
        glyphs = glyphs[:limit - cut] + [(dot, BLOCK_LIMITED_STYLE) for dot in CPUS_CUT[:cut]]
    return "".join(f"[{style}]{glyph}[/{style}]" for glyph, style in glyphs)


def blocks_per_char(tracker: ConsoleReporter, room: int) -> int:
    """How many CPUs share a character in the blocks of the jobs so that the machine with the most CPUs fits in `room`
    characters: the same for all the lines of the box."""
    progress = tracker.progress
    most = max([node.get("cpus") or 0 for node in progress.nodes] + [progress.max_jobs or 0, 1])
    return max(1, math.ceil(most / max(1, room)))


def host_line(tracker: ConsoleReporter, name: str | None, running: int, allowed: int, usage: Mapping[str, Any] | None,
              width: int, indent: int = 0, reserved: Mapping[str, float] | None = None, ram_scale: float | None = None,
              speed: str | None = None, bars: Sequence[tuple[str, str]] = HOST_BARS, waiting: int = 0,
              blink: bool = False) -> str:
    """The line of a host: the bars of its jobs (the CPUs in use over the CPUs it has), CPU, RAM, swap and disk (see
    `usage_bars`; the last ones are dropped if the line is narrow). With several hosts (`name` is not None), the line
    starts with the name of the host and the rows it computed (see `ConsoleReporter.host_columns`). What the
    table is doing (saving, loading, ...) is not here but in the bar of the batch (see `batch_label`): the count of
    jobs is kept, to show how many the RAM allows.
    `ram_scale` is the RAM scale of the dispatcher, shown in the label of the RAM bar as `RAM (x4.4):  40%`. `speed` is
    the markup of the speed column (see `usage_bars`); with it and without `name`, the host name column is blank, so
    that all the columns of the line are those of the line of the rows.
    `reserved` maps "ram" and "swap" to the fraction of each that may not be used, drawn at the right end of its bar.
    With only the jobs in `bars` (JOB_BARS), they are not a bar but blocks, one per CPU (see `job_blocks`), and their
    count; `waiting` is how many of the CPUs wait for memory."""
    line = " " * indent
    rest = width - indent
    if rest >= 6 and bars is JOB_BARS:
        host = None if name is None and not speed else host_prefix(tracker, tracker.host_columns(rest), name or "")
        taken = (rich.text.Text.from_markup(host).cell_len + 1 if host else 0) \
            + (rich.text.Text.from_markup(speed).cell_len + 1 if speed else 0)
        per_char = blocks_per_char(tracker, rest - taken - BLOCK_COUNT_WIDTH)
        most = max([node.get("cpus") or 0 for node in tracker.progress.nodes] + [tracker.progress.max_jobs or 0, allowed])
        digits = len(str(most))
        padding = " " * (math.ceil(most / per_char) - math.ceil(allowed / per_char))  # the counts are in a column
        count = f" [{tracker.style_text_unit}]{running:>{digits}}/{allowed:<{digits}}[/{tracker.style_text_unit}]"
        line += " ".join(part for part in (host, speed) if part) + (" " if host or speed else "") \
            + job_blocks(tracker, running, allowed, per_char, waiting) + padding + count
    elif rest >= 6:
        labels = {}
        total, used = (usage or {}).get("ram_total"), (usage or {}).get("ram_used")
        if ram_scale is not None:
            figure = percent_text(None if used is None or not total else min(1.0, used / total))
            labels["ram"] = f" RAM (x{round(ram_scale, 1):g}): {figure} "
        host = None if name is None and not speed else host_prefix(tracker, tracker.host_columns(rest), name or "")
        line += usage_bars(tracker, dict(usage or {}, jobs=(running, allowed)), rest, bars=bars, labels=labels,
                           reserved=reserved, host=host, speed=speed, blink=blink)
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
            name = summary[0]["name"] if tracker.shows_host_names() else None
            return summary_line(tracker, name, summary[0], width, reserved=progress.reserved,
                                speed=tracker.machine_speed_markup(name), bars=tracker.summary_bars)
        # With remote nodes, this line is that of the head (the jobs and CPUs of the head), the others are below
        head = next((node for node in progress.nodes if node["head"]), None) if len(progress.nodes) > 1 else None
        running, allowed = (head["running"], head["cpus"]) if head else (progress.running_jobs, progress.jobs_allowed())
        usage = dict(head.get("usage") or {}, cpu=head.get("cpu")) if head else progress.host_usage()
        if head:  # without it, the rows that wait for memory are already not among the running ones
            running = max(0, running - (head.get("waiting") or 0))
        name = head["name"] if head else None
        return host_line(tracker, name, running, allowed, usage, width,
                         reserved=progress.reserved, ram_scale=None if head else progress.ram_scale,
                         speed=tracker.machine_speed_markup(name, width, first=True), bars=tracker.host_bars,
                         waiting=(head.get("waiting") or 0) if head else 0)


def batch_label(progress: reporting.TableProgress) -> str:
    """The text in the bar of the batch: what the table is doing if it is not computing rows (saving, loading, ...),
    else the time until the results are stored again."""
    status = progress.status
    if status is not None:
        return f" {status[:1].upper()}{status[1:]} "
    seconds = progress.next_save_seconds
    if progress.batch_rows is None:
        return " - "
    return " " if seconds is None else f" Save in {_short_wait(seconds)} "


class _BlankFlexColumn(_ProgressTextColumn):
    """Blank column that takes the width that the others leave (the bar of the rows is in the checklist: see
    :meth:`ConsoleReporter.progress_cell`)."""

    def __init__(self, progress_tracker: ConsoleReporter) -> None:
        super().__init__(progress_tracker, 0, table_column=_flex_column())

    def render(self, task: rich.progress.Task):
        tracker = self.progress_tracker
        if tracker.speed_fills_line():
            return _FlexRenderable(lambda width: tracker.speed_markup(fill_width=width) or " " * width)
        return _FlexRenderable(lambda width: " " * width)


class _RowProgressBar(_ProgressTextColumn):
    """The bar of the rows completed (to the end of the row), with `Progress: 50/96 rows (52%)` centered in it. The part
    of the rows that were loaded from persistence is a dotted line. The speed is in the column before it and the times
    are in the top right corner."""

    DEFAULT_WIDTH = 60

    def __init__(self, progress_tracker: ConsoleReporter, width: int = 0) -> None:
        super().__init__(progress_tracker, width, table_column=_flex_column())

    def render(self, task: rich.progress.Task):
        return _FlexRenderable(self.get_render_str)

    def label(self) -> str:
        """The text in the center of the bar: `Progress: 50/96 rows (52%)`."""
        task = self.row_task
        percent = 100 if task.finished else int(100 * task.completed / task.total) if task.total else 0
        digits = len(str(task.total))
        return f" Progress: {task.completed:0{digits}d}/{task.total} rows ({percent}%) "

    def get_render_str(self, width: int | None = None, side: str = "") -> str:
        tracker = self.progress_tracker
        width = width or self.DEFAULT_WIDTH
        task = self.row_task
        filled = round(width * task.completed / task.total) if task.total else 0
        if task.completed:
            filled = max(1, filled)
        stored = round(width * tracker.progress.stored_rows / task.total) if task.total else 0
        return labeled_bar(tracker, width, filled, self.label(),
                           tracker.style_bar_finished if task.finished else None, stored=stored, side=side)


#: Width of the bar of the batch: that of the bars of the disk and swap of the lines of the hosts, which it is over
BATCH_BAR_WIDTH = fitted_width(f" Disk: {WIDEST_FIGURE} ") + FITTED_EXTRA_WIDTH + 2
#: Narrowest panel (characters) that has the bar of the batch
BATCH_BAR_MIN_PANEL_WIDTH = 70


class _BatchBarColumn(_ProgressTextColumn):
    """The small bar of its own at the end of the line of the rows, over the last bar of the lines of the hosts, after a
    space that sets it apart from the bar of the rows: the text is the time until the results are stored (`Save in 4m12s`), or what the table is doing instead if it is not computing rows (saving, loading, ...), and the filled part
    is the fraction of that time that has elapsed since the last store."""

    def __init__(self, progress_tracker: ConsoleReporter) -> None:
        super().__init__(progress_tracker, BATCH_BAR_WIDTH + 1, table_column=rich.table.Column(no_wrap=True))

    def render(self, task: rich.progress.Task) -> rich.text.Text:
        if self.progress_tracker.panel_width() < BATCH_BAR_MIN_PANEL_WIDTH:
            return rich.text.Text("")
        return rich.progress.Text.from_markup(" " + self.get_render_str())

    def get_render_str(self, width: int | None = None) -> str:
        tracker = self.progress_tracker
        progress = tracker.progress
        width = width or BATCH_BAR_WIDTH
        seconds, period = progress.next_save_seconds, getattr(progress, "save_period", None)
        filled = 0
        if progress.batch_rows is not None and seconds is not None and period:
            elapsed = min(1.0, max(0.0, 1 - seconds / period))  # the part of the time until the store that has passed
            filled = min(width, round(width * elapsed))
            if elapsed > 0:
                filled = max(1, filled)
        label = batch_label(progress)
        if len(label) > width - 2:  # a line of the bar is always left at each side of the label
            label = label[:max(0, width - 3)].rstrip() + "…" if width > 3 else ""
        style = tracker.style_bar_batch if progress.status is None else tracker.style_bar_status
        return labeled_bar(tracker, width, filled, label, style)


#: Color of the state of a node that is not as it should, in its note
NODE_STATE_STYLES = {"connecting": "#3f7fff", "building": "#3f7fff", "joining": "#3f7fff", "down": "#ff9f1c", "error": "#b3261e",
                     "joined": "#b3261e"}


def _short_wait(seconds: float) -> str:
    """The time of a note about a node, in whole seconds while it is below a minute."""
    return f"{seconds:.0f}s" if seconds < 59.5 else format_duration(seconds)


def node_note(tracker: ConsoleReporter, node: Mapping[str, Any], width: int, indent: int, name: str | None,
              now: float, stopped: bool = False) -> str:
    """The line about a node that is not as it should (see `TableProgress.nodes`): its state and for how long, when it
    is tried again (not once `stopped`) and the last error, e.g. `down 3m05s, retry in 42s: No route to host`, cut to
    `width`. It starts where the bars of the other lines do, after the name of the node and its rows (blank below the
    bars of that node, with `name` None). A node that joined only has a note if something does not work in it (its
    error)."""
    state = node.get("state", "joined")
    parts = []
    if state != "joined":
        since = node.get("since")
        parts.append(state if since is None else f"{state} {_short_wait(max(0, now - since))}")
        due = node.get("next_retry")
        if due is not None and not stopped:
            parts.append(f"retry in {_short_wait(math.ceil(due - now))}" if due > now else "retrying")
    status = ", ".join(parts)
    error = node.get("error") or ""
    columns = tracker.host_columns(width - indent)
    text = f"{status}: {error}" if status and error else status or error
    rest = max(0, width - indent - columns.width - 1)
    if len(text) > rest:
        text = text[:max(0, rest - 1)] + "…"
    shown_status, shown_error = text[:len(status)], text[len(status):]
    style = NODE_STATE_STYLES.get(state, tracker.style_text_label)
    if not status:
        shown_status, shown_error = shown_error, ""
    return (f"{' ' * indent}{host_prefix(tracker, columns, name or '')} "
            f"[{style}]{rich.markup.escape(shown_status)}[/{style}]"
            f"[{tracker.style_text_label}]{rich.markup.escape(shown_error)}[/{tracker.style_text_label}]")


class _WithSeveralHosts:
    """Show `renderable` only while there are lines for several hosts (the nodes of a ray cluster)."""

    def __init__(self, progress: reporting.TableProgress, renderable: rich.console.RenderableType) -> None:
        self.progress = progress
        self.renderable = renderable

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        if len(self.progress.nodes) > 1:
            yield self.renderable


#: Styles of the parts of the equation of the model of the RAM of the rows (`RAM ≈ A + B·x`): the constant, the slope and, for a
#: few seconds after a part changes, the style that marks it


def _bytes_text(count: float) -> str:
    """A size with one decimal in the unit that has at most 3 digits before the point: `1.2GB`, `512.0MB`."""
    for unit in ("B", "kB", "MB", "GB"):
        if count < 1000 or unit == "GB":
            return f"{count:.1f}{unit}"
        count /= 1000
    return f"{count:.1f}GB"


#: Width of the figures of the model in the title of the RAM column (A in bytes, B) and of the count of other kinds of row: the
#: title is as wide whatever they are, so that it does not move
MODEL_A_WIDTH, MODEL_B_WIDTH, MODEL_EXTRA_WIDTH = 7, 7, 3
#: What B multiplies, in the title of the RAM column
MODEL_UNIT = "w"
#: Width of the whole text of the model, `(≈A+B·w)` and the count of the other kinds, and of the title of the column with it
MODEL_TEXT_WIDTH = len(f"(≈+{MODEL_UNIT})") + MODEL_A_WIDTH + MODEL_B_WIDTH + MODEL_EXTRA_WIDTH
MODEL_TITLE_WIDTH = len("RAM ") + MODEL_TEXT_WIDTH


def statistics_line(progress: TableProgress, width: int, now: float | None = None) -> str | None:
    """The markup of the model of the RAM that the rows need, as compact as it gets, for the title of the RAM column of the
    machines: `(≈A+Bx)`, with the A and B that the head has fitted (the RAM of a row of an input of x bytes), in the style
    of the title (no colors of its own) and in fixed widths (see MODEL_A_WIDTH), so that the title is always as wide. The
    kind of row with the most finished rows; `+N` if there are others. The defaults (`0B+1.00x`) until some rows finish. None
    once the table is done."""
    if progress.stopped:
        return None
    import enb.tables._ram_gate  # pylint: disable=import-outside-toplevel
    models = enb.tables._ram_gate.model_summary()
    if not models:  # nothing measured yet: the defaults, which is what the rows are assumed to need
        a, b, others = "0B", f"{getattr(progress, 'ram_scale', None) or enb.tables._ram_budget.tuning.min_ram_scale:.2f}", 0
    else:
        best = models[0]
        a, b, others = _bytes_text(best["a"]), f"{best['b']:.2f}" if not best["flat"] else "0", len(models) - 1
    extra = f"+{others}" if others else ""
    text = f"(≈{a:>{MODEL_A_WIDTH}}+{b:>{MODEL_B_WIDTH}}{MODEL_UNIT}){extra:<{MODEL_EXTRA_WIDTH}}"
    return f"[{COLUMN_LABEL_STYLE}]{text}[/{COLUMN_LABEL_STYLE}]"


def failed_rows_line(progress: TableProgress) -> str | None:
    """The markup that tells how many rows of the table failed so far, or None if none did."""
    failed = getattr(progress, "failed_rows_seen", 0)
    return f"[bold #ff5555]{failed} rows failed[/]" if failed else None


class _Statistics:
    """One line in the box of the table that tells how many rows failed so far, when some did (see `failed_rows_line`)."""

    def __init__(self, progress_tracker: ConsoleReporter) -> None:
        self.progress_tracker = progress_tracker

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        try:
            line = failed_rows_line(self.progress_tracker.progress)
        except Exception as ex:  # pylint: disable=broad-except
            enb.logger.debug(f"Cannot write the statistics line: {ex!r}")
            return
        if line:
            text = rich.text.Text.from_markup(line)
            text.no_wrap, text.overflow = True, "ellipsis"
            yield text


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
        reserved = {node["name"]: node.get("reserved") for node in nodes}
        lines = []
        for node in nodes if len(nodes) > 1 else []:
            if node["head"]:
                continue
            entry = entries.pop(node["name"], None)
            bars = None
            if entry is not None:
                bars = summary_line(tracker, entry["name"], entry, width, indent=indent,
                                    reserved=reserved[node["name"]], speed=tracker.speed_markup(node["name"]),
                                    bars=tracker.summary_bars)
            elif node["cpus"] or node.get("state", "joined") == "joined":
                # the rows that wait for memory have a CPU, but are not running
                bars = host_line(tracker, node["name"], max(0, node["running"] - (node.get("waiting") or 0)),
                                 node["cpus"], dict(node.get("usage") or {}, cpu=node.get("cpu")), width,
                                 indent=indent, reserved=node.get("reserved"), speed=tracker.speed_markup(node["name"], width - indent),
                                 bars=tracker.host_bars, waiting=node.get("waiting") or 0)
            if bars is not None:
                lines.append(bars)
            if node.get("state", "joined") != "joined" or node.get("error"):
                lines.append(node_note(tracker, node, width, indent, None if bars else node["name"], now,
                                       stopped=progress.stopped))
        for entry in entries.values():
            lines.append(summary_line(tracker, entry["name"], entry, width, indent=indent,
                                      speed=tracker.speed_markup(entry["name"]), bars=tracker.summary_bars))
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
