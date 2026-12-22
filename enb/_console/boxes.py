#!/usr/bin/env python3
"""The boxes of the console, drawn like the progress box: the one with the settings at the start of a run and those of
:func:`enb.report_table`.

A box is a log message (see :mod:`enb._console.reporting`) whose `data` is a dictionary of plain values. The box is
drawn from `data` alone, so that another interface can show the same. Its `text` is the box without colors, for the
reporters that only want text. `data` is one of:

- ``{"kind": "startup", "settings": ..., "stages": [...], "steps": [...], "expanded": ..., "nodes": [...], "cluster_note": ...}``: what
  ``enb.settings().as_dict()`` gives, the stages of the run (``{"label", "state", "seconds"}``, see
  :mod:`enb._console.plan`), the steps of the current stage (see :mod:`enb._console.steps`), whether to write a checkbox
  per row (with the times) or all in one and, in the box that stays below the
  progress, the machines of the cluster with their live state (``{"name", "head", "cpus", "state"}``). The box that is
  written once to the log has neither of them in its nodes: their state changes, and it would go stale.
- ``{"kind": "run", "title": ..., "container": ..., "nodes": [{"name", "head", "cpus", "ram_floor", "datasets",
  "note"}, ...]}``: what ``enb run`` prepared before the stage starts: the container and the machines of the cluster as
  they were configured (not their state, which changes: the progress box shows it live). `cpus` is None for all the CPUs
  and `note` is a short text, or None.
- ``{"kind": "table", "title": ..., "rows": [{column: value, ...}, ...]}``: see :func:`report_table`.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

from typing import TYPE_CHECKING
import collections.abc
import io
import math
import os
import re
import time

import rich.box
import rich.console
import rich.measure
import rich.segment
import rich.table
import rich.text

import enb
from ..config import options
from . import terminal
from .settings import counts_text
from .progress import COLUMN_LABEL_STYLE, ConsoleReporter, NODE_STATE_STYLES, _short_wait, format_duration, labeled_bar

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from typing import IO, Any

#: Width of the box in the text of its message
TEXT_WIDTH = 80
#: If the columns of a table cannot have this width each, every row is shown as one line per column instead
MIN_COLUMN_WIDTH = 6
#: Narrowest column of the node names in the box of the settings, and widest one
NODE_NAME_WIDTH, MAX_NODE_NAME_WIDTH = 13, 28
#: Longest text of the datasets filter of a node in the box


class Box:
    """Renderable with rounded borders like those of the progress box, made of sections: (title, renderable) pairs.
    The title of the first section is that of the box; those of the others are written in the line that separates
    them from the previous one. With a `title` of its own, that is the title of the box and the sections are divided by
    their titles, written underlined (a section with no text in its title has none), not by lines."""

    def __init__(self, sections: Sequence[tuple[rich.text.Text, rich.console.RenderableType]],
                 title: rich.text.Text | None = None, right_title: rich.text.Text | None = None) -> None:
        self.sections = sections
        self.title = title
        #: What is written at the right end of the top border, if anything (e.g., the time of the whole run)
        self.right_title = right_title

    @staticmethod
    def _edge(console: rich.console.Console, width: int, border: rich.style.Style, left: str, title: rich.text.Text,
              right: str, right_title: rich.text.Text | None = None) -> rich.console.RenderResult:
        """A line of the border, with `title` after its left corner and, if it fits, `right_title` before the right one."""
        title = title.copy()
        extra = right_title.cell_len + 3 if right_title is not None and right_title.plain else 0
        if extra and width - 6 - extra < title.cell_len + 1:  # it does not fit next to the title
            extra, right_title = 0, None
        title.truncate(max(1, width - 6 - extra), overflow="ellipsis")
        if not title.plain:
            yield rich.segment.Segment(f"{left}{'─' * max(0, width - 2)}{right}", border)
            yield rich.segment.Segment.line()
            return
        yield rich.segment.Segment(f"{left}─ ", border)
        yield from title.render(console, end="")
        if extra:
            yield rich.segment.Segment(f" {'─' * max(0, width - 8 - title.cell_len - right_title.cell_len)} ", border)
            yield from right_title.render(console, end="")
            yield rich.segment.Segment(f" ─{right}", border)
        else:
            yield rich.segment.Segment(f" {'─' * max(0, width - 5 - title.cell_len)}{right}", border)
        yield rich.segment.Segment.line()

    def __rich_console__(self, console: rich.console.Console,
                         console_options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        width = console_options.max_width
        border = console.get_style(ConsoleReporter.style_border)
        inner_options = console_options.update_width(max(1, width - 4))
        sections = self.sections
        if self.title is not None:
            yield from self._edge(console, width, border, "╭", self.title, "╮", self.right_title)
        for position, (title, body) in enumerate(sections):
            if self.title is None:
                yield from self._edge(console, width, border, "├" if position else "╭", title, "┤" if position else "╮")
                renderables = [body]
            else:
                renderables = ([rich.text.Text("")] if position else []) + ([title] if title.plain else [])
                renderables.append(body)
            for renderable in renderables:
                for line in console.render_lines(renderable, inner_options, pad=True):
                    yield rich.segment.Segment("│ ", border)
                    yield from line
                    yield rich.segment.Segment(" │", border)
                    yield rich.segment.Segment.line()
        yield rich.segment.Segment(f"╰{'─' * max(0, width - 2)}╯", border)
        yield rich.segment.Segment.line()


#: Style of the titles of the sections of a box that has a title of its own
HEADING_STYLE = "bold"


def _heading(text: str, detail: str | None = None) -> rich.text.Text:
    """The title of a section of a box that has a title of its own: in bold, with the `detail` after it in gray."""
    heading = rich.text.Text(text, style=HEADING_STYLE, no_wrap=True, overflow="ellipsis")
    if detail:
        heading.append(f"  {detail}", style=STAGE_TIME_STYLE)
    return heading


def _label(text: str) -> rich.text.Text:
    return rich.text.Text(text, style=ConsoleReporter.style_text_label)


def _title(text: str) -> rich.text.Text:
    return rich.text.Text(" ".join(text.split()), style=ConsoleReporter.style_title_atable)


# ---------------------------------------------------------------------------------------------------------------------
# The box of the settings

def describe_filter(pattern: str | None) -> str:
    """Short text of the datasets filter of a node (see enb.parallel._ray.normalized_pattern): the names of its cohorts or
    of its named regular expression, never the expression itself (`custom filter` if it has no name)."""
    if pattern in (None, "", ".*"):
        return "all datasets"
    cohorts = enb.parallel._ray.filter_cohorts(pattern)
    if cohorts is not None:
        return f"{len(cohorts)} cohorts" if len(cohorts) > 3 else \
            f"cohort{'s' if len(cohorts) > 1 else ''} {', '.join(cohorts)}"
    return enb.parallel._ray.filter_name(pattern) or "custom filter"


def _stage_name(settings: Mapping[str, Any]) -> str:
    return settings["stage"].removesuffix(".py")


def memory_text(limit: Any) -> str:
    """The memory limit as it is shown: `unlimited` if it is 0 or `off` (no limit), else as it was given."""
    from enb import _misc  # pylint: disable=import-outside-toplevel
    try:
        if _misc.parse_memory_limit(limit) == 0:
            return "unlimited"
    except (ValueError, TypeError):
        pass
    return str(limit)


def dataset_text(counts: Mapping[str, int | None], size: int | None, cohorts: str = "all") -> str:
    """The dataset row: the cohorts (`all` or their names), the number of samples and their size: `all · 3,120 samples ·
    4.2 GB`. `folder not found` if there is no such folder, and `all files` if they are not known."""
    if "not found" in counts:
        return "folder not found"
    if list(counts.values()) == [None]:
        return "all files" if cohorts == "all" else f"{cohorts} · all files"
    total = sum(abs(count) for count in counts.values())
    more = "+" if any(count < 0 for count in counts.values()) else ""
    text = f"{cohorts} · {total:,}{more} sample{'' if total == 1 and not more else 's'}"
    return text if size is None else f"{text} · {format_bytes(size)}"


def table_dataset_text(atable: object) -> str | None:
    """The dataset of a table as its box shows it: `scenes,masks · 3,120 samples · 4.2 GB` (the names of its cohorts, or `all`; the
    number and size of their samples). None if the table has no dataset (it computes its own inputs). The sizes are looked
    up once per dataset."""
    dataset = getattr(atable, "dataset", None)
    if dataset is None:
        return None
    key = id(dataset)
    if key not in _DATASET_TEXTS:
        from .settings import _sizes  # pylint: disable=import-outside-toplevel
        try:
            if hasattr(dataset, "active_cohorts"):  # an enb.Dataset: the cohorts that --cohort leaves
                cohorts = dataset.active_cohorts()
                names = ",".join(cohort.name for cohort in cohorts) if dataset.has_cohorts else "all"
            elif hasattr(dataset, "abspaths") and hasattr(dataset, "name"):  # one cohort of it
                cohorts, names = [dataset], dataset.name
            else:
                cohorts = None
            if cohorts is None:
                _DATASET_TEXTS[key] = None
            else:
                counts = {cohort.name: len(cohort.abspaths()) for cohort in cohorts}
                size = _sizes(path for cohort in cohorts for path in cohort.abspaths())
                _DATASET_TEXTS[key] = dataset_text(counts, size, names)
        except Exception:  # pylint: disable=broad-except
            _DATASET_TEXTS[key] = None
    return _DATASET_TEXTS[key]


def table_cohort_totals(atable: object) -> dict[str, tuple[int, int | None]] | None:
    """The cohorts of the dataset of a table, as (name -> (number of samples, their size in bytes)); `all` if the dataset has
    no named cohorts, None if the table has no dataset. Looked up once per dataset."""
    dataset = getattr(atable, "dataset", None)
    if dataset is None:
        return None
    key = id(dataset)
    if key not in _COHORT_TOTALS:
        from .settings import _sizes  # pylint: disable=import-outside-toplevel
        try:
            if hasattr(dataset, "active_cohorts"):
                cohorts = dataset.active_cohorts()
                names = [cohort.name for cohort in cohorts] if dataset.has_cohorts else ["all"]
                if len(names) != len(cohorts):
                    names = ["all"] * len(cohorts)
            elif hasattr(dataset, "abspaths") and hasattr(dataset, "name"):
                cohorts, names = [dataset], [dataset.name]
            else:
                cohorts, names = None, None
            if cohorts is None:
                _COHORT_TOTALS[key] = None
            else:
                totals = {}
                for name, cohort in zip(names, cohorts):
                    paths = cohort.abspaths()
                    count, size = totals.get(name, (0, 0))
                    totals[name] = (count + len(paths), (size or 0) + (_sizes(paths) or 0))
                _COHORT_TOTALS[key] = totals
        except Exception:  # pylint: disable=broad-except
            _COHORT_TOTALS[key] = None
    return _COHORT_TOTALS[key]


#: What `table_cohort_totals` found, by dataset
_COHORT_TOTALS: dict[int, dict | None] = {}

#: What `table_dataset_text` found, by dataset (it is not looked at again, e.g., each time that the box is drawn)
_DATASET_TEXTS: dict[int, str | None] = {}


def _setting_rows(settings: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The (label, text) rows of the settings: only the options of the run that are not the default. The dataset is in
    the box of the table that uses it, and the limits of the CPUs and of the memory in the machines (the plots and analysis
    folders are those of the script, and how often the results are saved is in the progress boxes)."""
    run = settings["run"]
    rows = []
    parts = []
    if run["cohort"] != "all":
        parts.append(f"cohort {run['cohort']}")
    if run["quick"] != "off":
        parts.append(f"quick {run['quick']}")
    if run["force"]:
        parts.append("force")
    if run["render_only"]:
        parts.append("render only")
    if parts:
        rows.append(("options", " · ".join(parts)))
    return rows


#: Style of the stages and steps of the checklist, by state (see enb._console.plan): the current one in a bright green,
#: the ones done in this run in a darker green, the ones to come, and those that this run does not run, in the regular font of the theme
STAGE_STYLES = {"done": "#2e8b43", "current": "bold #5cf07a", "scheduled": "", "discarded": ""}
#: Style of the part of the checkbox and number of the stage that runs that is not done yet (they are its bar)
STAGE_PENDING_STYLE = "#2f6b3d"
#: Style of the time that a stage took (or has taken so far)
STAGE_TIME_STYLE = "#8a8a8a"
#: The checkbox of a stage or step that is done, and of the others; and the icon before the times
CHECKED, UNCHECKED, CLOCK = "☑", "☐", "⏱"
#: The frames of the mark of what runs, in a live box: the dots of a snake that goes around, `SPINNER_FPS` frames per second
SPINNER_FRAMES, SPINNER_FPS = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏", 12.5


def _mark(state: str, live: bool = False) -> str:
    """The mark before a stage or step: a checked box if it is done, the dots of a spinner that turn if it runs (in a live
    box, which is drawn again and again; else an empty box) and an empty box if it is to come."""
    if state == "done":
        return CHECKED
    if live and state == "current":
        return SPINNER_FRAMES[int(_AlignedRows.clock() * SPINNER_FPS) % len(SPINNER_FRAMES)]
    return UNCHECKED
#: The states of the steps (see enb._console.steps) as those of the stages
STEP_STATES = {"done": "done", "running": "current", "planned": "scheduled"}


def _checkbox(state: str, label: str, seconds: float | None, detail: str | None, now: float | None,
              times: bool, name: str | None = None, live: bool = False) -> rich.text.Text:
    """A checkbox with its label: checked and dark green if done, empty and bright green if current, empty if it is to
    come and in the theme color if discarded. After it come its `name` (in the style of its state), its `detail` in gray (a long one is
    cut with an ellipsis where the row ends) and, if `times`, the `seconds` it took (or has taken) after a clock."""
    text = rich.text.Text(no_wrap=True, overflow="ellipsis")
    style = STAGE_STYLES.get(state, "")
    text.append(f"{_mark(state, live)} {label}", style=style)
    if times and seconds is not None:
        text.append(f"  {CLOCK} {format_duration(seconds)}", style=STAGE_TIME_STYLE)
    if name:
        text.append(f"  {name}", style="bold" if state == "current" else "")
    if detail:
        text.append(f"  {detail}" if name else f" ({detail})", style=STAGE_TIME_STYLE)
    return text


def _stage_mark(text: rich.text.Text, indent: int, fraction: float | None, style: str, fill_style: str) -> rich.text.Text:
    """The checkbox and number of a row (`text`, after `indent` spaces), with a blank at each side. With a `fraction` they
    are a small bar like the others of the screen: a line with the checkbox and the number over it, thick and in
    `fill_style` for the first `fraction` of it, thin and gray for the rest (a stage that runs, or that is verified to be partly
    stored). Else they are in `style`."""
    body = text.plain[indent:]
    out = rich.text.Text(" " * indent, no_wrap=True)
    if fraction is None:
        out.append(f" {body} ", style=style)
        return out
    width = len(body) + 2
    filled = round(width * min(1.0, max(0.0, fraction)))
    if 0 < fraction < 1:
        filled = min(width - 1, max(1, filled))
    markup = labeled_bar(ConsoleReporter, width, filled, body, fill_style)
    out.append_text(rich.text.Text.from_markup(markup))
    return out


def _aligned(rows: Iterable[tuple], now: float | None, scroll: bool = False, by_state: bool = False,
             bar_time: bool = False, weigh: bool = False, times_right: bool = False, first_width: int = 0) -> rich.console.RenderableType:
    """Rows of checkboxes `(indent, state, label, seconds, name, detail[, remaining])` in columns: the checkbox with its
    label, the time after a clock and, if it is known, the time expected to remain after a `+` (right-aligned, so that
    the times line up), the name and the detail in gray. With `scroll`, the detail of the row that is current scrolls
    (see :class:`_AlignedRows`) if it is longer than the room that it has. With `by_state`, the name and the detail have
    the style of the checkbox of their row (bright green only for the stage that runs; the group of that stage is bold),
    while the bar and the times keep theirs. With `bar_time`, the time of each row is written inside its bar (see
    :func:`_stage_bar`), in a single column, instead of after it. With `weigh`, the checkbox and number of the stages have a blank at each side, and those of the stage that runs
    and of the ones verified to be partly stored are a small bar (see `_stage_mark`); there is no other bar. With `times_right`,
    the clock and the time that remains are in two columns of a fixed width at the right end (the same in all the lists of
    the box, so that their icons are one under the other), and a detail that is a :class:`_FlexText` is a bar from the
    column of the details to those columns."""
    rows = list(rows)
    with_remaining = any(len(row) > 6 and row[6] for row in rows)
    with_bar = not weigh and (any(len(row) > 7 and row[7] is not None for row in rows)
                              or (bar_time and any(row[3] is not None for row in rows)))
    built = []
    # the clocks and the times that remain have their icon and sign in a column, with the figures right-aligned after it
    clock_width = max([len(format_duration(row[3])) for row in rows if row[3] is not None] + [0])
    remaining_width = max([len(format_duration(row[6])) for row in rows if len(row) > 6 and row[6]] + [0])
    if times_right:
        clock_width, remaining_width, with_remaining = TIMES_CLOCK_WIDTH - 2, TIMES_REMAINING_WIDTH - 1, True  # figures of 6 characters
    for indent, state, label, seconds, name, detail, *more in rows:
        remaining = more[0] if more else None
        fraction = more[1] if len(more) > 1 else None
        style = STAGE_STYLES.get(state, "")
        if by_state and state == "current" and name is None and indent == 0:
            style = "bold"  # the group of the stage that runs: the stage itself is the bright one
        box = rich.text.Text(f"{' ' * indent}{_mark(state, scroll)} {label}", style=style,
                             no_wrap=True)
        if weigh:
            # the checkbox and the number of a stage that runs, or that is partly verified as stored, are its bar (the
            # group of stages has the same blanks, so that its checkbox is under the others)
            shown = fraction if name is not None and fraction is not None and (
                state == "current" or (state == "scheduled" and 0 < fraction)) else None
            box = _stage_mark(box, indent, shown, style, STAGE_STYLES["current"].replace("bold ", "")
                              if state == "current" else STAGE_STYLES["done"])
        if times_right:  # `20s ⏱` and, for the one that runs, `+ 1m09s` right after it: the icons are in one column
            clock = rich.text.Text(f"{format_duration(seconds):>{clock_width}} {CLOCK}" if seconds is not None else "",
                                   style=STAGE_TIME_STYLE, no_wrap=True)
        else:
            clock = rich.text.Text("" if bar_time else
                                   f"{CLOCK} {format_duration(seconds):>{clock_width}}" if seconds is not None else "",
                                   style=STAGE_TIME_STYLE, no_wrap=True)
        left_over = rich.text.Text(f"+{format_duration(remaining):>{remaining_width}}" if remaining else "", style=STAGE_TIME_STYLE,
                                   no_wrap=True)
        # the names are in a column of their own, so that the descriptions after them are aligned
        finished = style if state == "done" else None  # what is done has its name and description in its darker green
        name_cell = name if isinstance(name, rich.text.Text) else rich.text.Text(
            name or "", style=style if by_state else finished or ("bold" if state == "current" else ""), no_wrap=True)
        extra = detail if isinstance(detail, _FlexText) else rich.text.Text(
            detail or "", style=style if by_state else finished or STAGE_TIME_STYLE, no_wrap=True, overflow="ellipsis")
        bar = _stage_bar(fraction, seconds, state) if bar_time else (
            rich.text.Text("") if weigh else _fraction_bar(fraction, state))
        built.append([box, bar, clock, left_over, name_cell, extra])
    with_names = any(row[4].cell_len for row in built)
    return _AlignedRows(built, [True, with_bar, not bar_time, with_remaining, with_names, True],
                        [scroll and row[1] == "current" for row in rows], times_right, first_width)


#: Width of the column of the clock (the icon, a blank and the time) and of that of the time that remains (a `+` and the time),
#: at the right end of the lists of the live box
TIMES_CLOCK_WIDTH, TIMES_REMAINING_WIDTH = 8, 7


class _FlexText(rich.text.Text):
    """The last cell of a row that has whatever `fill(room)` returns for the room that is left, a Text, e.g., the progress
    bar of the table that runs, with its times at the right end. It takes no room to measure the others."""

    def __init__(self, fill: Callable[[int], rich.text.Text]) -> None:
        super().__init__("")
        self.fill = fill


class _AlignedRows:
    """Rows of cells (the checkbox with its label, the bar, the clock, the time that remains, the name, the detail) in
    columns that are as wide as their content, except the last, which is cut with an ellipsis to what is left."""

    PADDING = 2

    #: Characters per second that a long text scrolls, the seconds that it waits at its start and the space between the end
    #: of the text and its start again
    SCROLL_SPEED, SCROLL_HOLD, SCROLL_GAP = 4, 2.0, 4
    #: The time, as seconds since the epoch (a function, so that it can be changed in a test)
    clock = staticmethod(time.time)

    def __init__(self, rows: list[list[rich.text.Text]], used: list[bool], scrolling: list[bool] | None = None,
                 times_right: bool = False, first_width: int = 0) -> None:
        self.rows = rows
        self.used = used
        #: Least width of the column of the checkboxes and their labels, with the times at the right end
        self.first_width = first_width
        #: True if the clock and the time that remains are in columns of their own at the right end (see `_aligned`)
        self.times_right = times_right
        #: For each row, True if its last cell scrolls when it does not fit (the one of the stage or table that runs)
        self.scrolling = scrolling or [False] * len(rows)

    def scrolled(self, text: rich.text.Text, room: int) -> rich.text.Text:
        """The `room` characters of `text` that are shown now, as in a prompter: it waits at its start, then it moves
        to the left until it is at its start again, and so on."""
        steps = int(self.clock() * self.SCROLL_SPEED)
        length = len(text.plain) + self.SCROLL_GAP
        hold = round(self.SCROLL_HOLD * self.SCROLL_SPEED)
        offset = max(0, steps % (length + hold) - hold)
        loop = text.copy()
        loop.append(" " * self.SCROLL_GAP)
        loop.append_text(text)
        window = loop[offset:]
        window.truncate(room, overflow="crop")
        return window

    def __rich_measure__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.measure.Measurement:
        if self.times_right:
            return rich.measure.Measurement(options.max_width, options.max_width)
        shown = [position for position, show in enumerate(self.used) if show]
        natural = sum(max([row[position].cell_len for row in self.rows] + [0]) for position in shown) \
            + self.PADDING * (len(shown) - 1)
        fixed = natural - max([row[shown[-1]].cell_len for row in self.rows] + [0])
        return rich.measure.Measurement(min(options.max_width, fixed + 1), min(options.max_width, natural))

    def _lines(self, width: int) -> rich.console.RenderResult:
        """The rows when the times are at the right end: the checkbox, the bar and the name, the detail (or the bar of the
        row of a table) in all the room that is left, the clock and the time that remains."""
        left = [position for position in (0, 1, 4) if self.used[position]]
        widths = {position: max([row[position].cell_len for row in self.rows] + [0]) for position in left}
        widths[0] = max(widths.get(0, 0), self.first_width)
        room = max(1, width - sum(widths.values()) - self.PADDING * (len(left) + 1) - TIMES_CLOCK_WIDTH
                   - TIMES_REMAINING_WIDTH)
        for row, scrolls in zip(self.rows, self.scrolling):
            line = rich.text.Text(no_wrap=True)
            for position in left:
                cell = row[position].copy()
                cell.pad_right(widths[position] - cell.cell_len)
                line.append_text(cell)
                line.append(" " * self.PADDING)
            tail = [(row[2], TIMES_CLOCK_WIDTH), (row[3], TIMES_REMAINING_WIDTH)]
            span = room
            if not isinstance(row[5], _FlexText):
                # a row with no times uses their room for its detail (the clocks of the other rows keep their column)
                if not row[2].cell_len and not row[3].cell_len:
                    span += self.PADDING + TIMES_CLOCK_WIDTH + TIMES_REMAINING_WIDTH
                    tail = []
            if isinstance(row[5], _FlexText):
                extra = row[5].fill(room)
            elif scrolls and row[5].cell_len > span:
                extra = self.scrolled(row[5], span)
            else:
                extra = row[5].copy()
                extra.truncate(span, overflow="ellipsis")
            extra.pad_right(max(0, span - extra.cell_len))
            line.append_text(extra)
            for position, (cell, size) in enumerate(tail):
                line.append(" " * ((self.PADDING if not position else 0) + max(0, size - cell.cell_len)))
                line.append_text(cell)
            yield line

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        if self.times_right:
            yield from self._lines(options.max_width)
            return
        shown = [position for position, show in enumerate(self.used) if show]
        widths = {position: max([row[position].cell_len for row in self.rows] + [0]) for position in shown[:-1]}
        last = shown[-1]
        room = max(1, options.max_width - sum(widths.values()) - self.PADDING * (len(shown) - 1))
        def new_grid() -> rich.table.Table:
            grid = rich.table.Table.grid(padding=(0, self.PADDING))
            for position in shown[:-1]:
                grid.add_column(no_wrap=True, justify="right" if position in (2, 3) else "left", width=widths[position])
            grid.add_column(no_wrap=True, overflow="ellipsis", width=room)
            return grid

        grid, pending = new_grid(), 0
        for row, scrolls in zip(self.rows, self.scrolling):
            if isinstance(row[last], _FlexText):
                # the row of the table that runs: its bar begins where the bars of the other rows do, and takes all the rest
                if pending:
                    yield grid
                    grid, pending = new_grid(), 0
                start = widths[shown[0]] + self.PADDING
                line = row[0].copy()
                line.pad_right(max(0, widths[shown[0]] - line.cell_len))
                line.append(" " * self.PADDING)
                line.append_text(row[last].fill(max(1, options.max_width - start)))
                line.no_wrap = True
                yield line
                continue
            extra = row[last].copy()
            if scrolls and extra.cell_len > room:
                extra = self.scrolled(extra, room)
            else:
                extra.truncate(room, overflow="ellipsis")
            grid.add_row(*[row[position] for position in shown[:-1]], extra)
            pending += 1
        if pending:
            yield grid


#: Width of the bar of the stored rows
FRACTION_BAR_WIDTH = 6


def _fraction_bar(fraction: float | None, state: str) -> rich.text.Text:
    """A small bar `━━━━────  63%` of how much is stored (estimated); empty if that is not known."""
    if fraction is None:
        return rich.text.Text("")
    fraction = min(1.0, max(0.0, fraction))
    filled = round(fraction * FRACTION_BAR_WIDTH)
    percent = f"{int(fraction * 100):3d}%" if fraction < 0.995 else "100%"
    style = STAGE_STYLES.get(state, "") or "#c2c2c2"
    bar = rich.text.Text(no_wrap=True)
    bar.append("━" * filled, style=style)
    bar.append("─" * (FRACTION_BAR_WIDTH - filled), style="#505050")
    bar.append(f" {percent}", style=STAGE_TIME_STYLE)
    return bar


#: Width of the bar of a stage, which has its time inside (see :func:`_stage_bar`)
STAGE_BAR_WIDTH = 14
#: The characters that the time of a stage takes inside its bar (`1m35s`, `23h59m`, `1d02h`)
STAGE_TIME_WIDTH = 5


def _stage_bar(fraction: float | None, seconds: float | None, state: str) -> rich.text.Text:
    """The bar of a stage in the list: `STAGE_BAR_WIDTH` characters, filled in proportion to what is stored (estimated)
    in the color of its state, with the time that it took (or has taken so far) after a clock centered inside, like the
    bars of the machines (or its percentage, if it has no time yet). Empty if it has neither."""
    from .progress import labeled_bar  # pylint: disable=import-outside-toplevel
    if fraction is None and seconds is None:
        return rich.text.Text("")
    fraction = 1.0 if state == "done" and fraction is None else min(1.0, max(0.0, fraction or 0.0))
    # the time right-aligned, so that the clocks of all the bars are in the same column
    label = f" {CLOCK} {format_duration(seconds):>{STAGE_TIME_WIDTH}} " if seconds is not None else \
        f" {int(fraction * 100) if fraction < 0.995 else 100}% ".center(STAGE_TIME_WIDTH + 4) if fraction else ""
    markup = labeled_bar(ConsoleReporter, STAGE_BAR_WIDTH, round(fraction * STAGE_BAR_WIDTH), label,
                         fill_style=STAGE_STYLES.get(state) or "#c2c2c2")
    bar = rich.text.Text.from_markup(markup)
    bar.no_wrap, bar.overflow = True, "crop"
    return bar


def stage_rows(stages: Iterable[Mapping[str, Any]], now: float | None = None, live: bool = False) -> rich.text.Text:
    """The stages in order as checkboxes in one row (compacted: no times); the current one has its name."""
    row = rich.text.Text(no_wrap=True, overflow="ellipsis")
    for position, stage in enumerate(stages):
        if position:
            row.append("  ")
        row.append_text(_checkbox(stage["state"], stage["label"], None, None, now, False,
                                  name=stage.get("name") if stage["state"] == "current" else None, live=live))
    return row


def _group_of(stage: Mapping[str, Any]) -> str:
    return str(stage["label"]).split(".")[0]


def _aggregate(members: Sequence[Mapping[str, Any]]) -> tuple[str, float | None, float | None]:
    """The state of a group of stages (current if one of them is, done if all are, discarded if all are, else to
    come) and the time that its stages took."""
    states = {member["state"] for member in members}
    state = "current" if "current" in states else "done" if states == {"done"} else \
        "discarded" if states == {"discarded"} else "scheduled"
    times = [member["seconds"] for member in members if member.get("seconds") is not None]
    fractions = [member.get("fraction") for member in members]
    mean = None if any(fraction is None for fraction in fractions) else sum(fractions) / len(fractions)
    return state, sum(times) if times else None, mean


def stage_tree(stages: Iterable[Mapping[str, Any]], now: float | None = None, scroll: bool = False,
               times_right: bool = False) -> rich.console.RenderableType:
    """The stages as a tree, one row each, with the time that they took (or have taken so far) after a clock, aligned,
    and their name. The groups `X` of stages `X.Y` are one row with their state, time and number of stages, except the
    group of the current stage, which is expanded. A group of one stage is just that stage."""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for stage in stages:
        groups.setdefault(_group_of(stage), []).append(stage)
    rows = []

    def stage_row(stage: Mapping[str, Any], indent: int) -> None:
        count = stage.get("count")
        # a group of stages collapsed in one says how many in the column of the names, not in that of the descriptions
        rows.append((indent, stage["state"], stage["label"], None if stage["state"] == "current" else stage.get("seconds"),
                     f"{count} stages" if count else stage.get("name"), None if count else stage.get("description"),
                     None, stage.get("fraction")))

    for group, members in groups.items():
        if len(members) == 1:
            stage_row(members[0], 0)
            continue
        state, seconds, fraction = _aggregate(members)
        # the group of the stage that runs has no time of its own: its stages have it
        rows.append((0, state, group, None if state == "current" else seconds,
                     f"{len(members)} stages" if state != "current" else None, None, None, fraction))
        if state == "current":
            for member in members:
                stage_row(member, 2)
    return _aligned(rows, now, scroll, by_state=True, weigh=True, times_right=times_right)


def step_rows(steps: Iterable[Mapping[str, Any]], expanded: bool = False, now: float | None = None,
              scroll: bool = False, times_right: bool = False, first_width: int = 0) -> rich.console.RenderableType:
    """The steps of the current stage (the tables that are computed, the plots that are drawn, the code in
    :func:`enb.step`) as checkboxes, in one row or one per row, like :func:`stage_rows`; the expanded form has the
    detail (e.g., `5 plots`) and the times."""
    steps = list(steps)
    if not expanded:
        row = rich.text.Text(no_wrap=True, overflow="ellipsis")
        for position, step in enumerate(steps):
            if position:
                row.append("  ")
            row.append_text(_checkbox(STEP_STATES[step["state"]], step["label"], None, None, now, False, live=scroll))
        return row
    return _aligned([(0, STEP_STATES[step["state"]], step["label"], step.get("seconds"), failed_rows_cell(step),
                      step.get("detail"), step.get("remaining"), step.get("fraction")) for step in steps], now, scroll,
                     times_right=times_right, first_width=first_width)


#: Name and style of the field of the tables that says how many of their rows failed (all the tables have it once some row failed)
FAILED_ROWS_LABEL, FAILED_ROWS_STYLE, NO_FAILED_ROWS_STYLE = "Failed rows", "bold #ff5555", "#8a8a8a"


def failed_rows_cell(step: Mapping[str, Any]) -> rich.text.Text | None:
    """The field `Failed rows: N` of a table of the steps, in red if some of its rows failed (gray if none), or None if
    the step has no such count (no row failed in the process, or it is not a table)."""
    failed = step.get("failed_rows")
    if failed is None:
        return None
    return rich.text.Text(f"{FAILED_ROWS_LABEL}: {failed}", style=FAILED_ROWS_STYLE if failed else NO_FAILED_ROWS_STYLE,
                          no_wrap=True)


#: Color of the dot of a machine of the cluster: green when it is in the cluster, blue while it is on its way, orange when
#: it does not answer and red when it failed
NODE_DOT_STYLES = {"joined": "#3fb950", "connecting": "#3f7fff", "building": "#3f7fff", "joining": "#3f7fff",
                   "down": "#ff9f1c", "error": "#b3261e"}


#: The mark of the machine that runs the stage (a square) and the dot of the others (a larger dot)
HEAD_DOT, NODE_DOT = "■", "●"


def _has_bars(node: Mapping[str, Any]) -> bool:
    """True if the machine is in the cluster and has the bars of its workers and resources."""
    return (node.get("state") or "joined") == "joined" and node.get("bars") is not None


class _MachineLines:
    """The lines of the machines of the cluster: a dot with the color of its state (larger for the head), the name, its CPUs, and
    after them, if the node has `bars` (a function of the width left that gives the markup of the bars of its CPU, RAM,
    swap and disk), those bars, which are as wide as the line allows."""

    def __init__(self, nodes: Sequence[Mapping[str, Any]], note: rich.console.RenderableType | None = None) -> None:
        self.nodes = nodes
        #: What is waited for from the cluster (a spinner and text), above the machines
        self.note = note

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        nodes = self.nodes
        if self.note is not None:
            yield self.note
        if not nodes:
            return
        name_width = min(MAX_NODE_NAME_WIDTH, max(len(str(node["name"])) for node in nodes))
        if any(node.get("final") for node in nodes):  # the run is done: what each machine did
            yield from self._summary(nodes, name_width)
            return
        header = next((node["header"] for node in nodes if node.get("header") and _has_bars(node)), None)
        if header is not None:  # the labels of the columns, over the name and over the blocks and bars of the machines
            room = options.max_width - (2 + name_width + 1)
            if room >= 6:
                yield rich.text.Text.assemble(("  " + f"{'Node':<{name_width}}" + " ", COLUMN_LABEL_STYLE),
                                              rich.text.Text.from_markup(header(room)))
        cpus_width = max([len(f"{node['cpus']} CPUs") if node.get("cpus") and not _has_bars(node) else 0
                          for node in nodes])
        for node in nodes:
            state = node.get("state") or "joined"
            line = rich.text.Text(no_wrap=True, overflow="ellipsis")
            # the head machine has a larger dot than the others (the role is not written)
            line.append(f"{HEAD_DOT if node.get('head') else NODE_DOT} ",
                        style=NODE_DOT_STYLES.get(state, ConsoleReporter.style_text_completed))
            # the CPUs are said by the count before the blocks, if the machine has them, with only one blank after the name
            has_bars = _has_bars(node)
            line.append(f"{str(node['name'])[:name_width]:<{name_width}}{' ' if has_bars else '  '}")
            if not has_bars:
                line.append(f"{(str(node['cpus']) + ' CPUs') if node.get('cpus') else '':>{cpus_width}}",
                            style=ConsoleReporter.style_text_unit)
            if state != "joined":
                # what the machine is doing (joining, building...) is centered in what the line has left, where its bars will be
                since = node.get("since")
                label = rich.text.Text(state, style=NODE_DOT_STYLES.get(state, ""), no_wrap=True)
                if since is not None:
                    label.append(f" {_short_wait(max(0, time.time() - since))}", style=STAGE_TIME_STYLE)
                room = max(0, options.max_width - line.cell_len - 1)
                left = max(1, (room - label.cell_len) // 2)
                line.append(" " * left)
                line.append_text(label)
            elif has_bars:
                room = options.max_width - line.cell_len
                if room >= 6:
                    line.append_text(rich.text.Text.from_markup(node["bars"](room)))
            yield line
        footer = next((node["footer"] for node in nodes if node.get("footer") and _has_bars(node)), None)
        room = options.max_width - (2 + name_width + 1)
        text = footer(room) if footer is not None and room >= 6 else None
        if text:  # under the columns of the RAM and the swap, the model of the RAM of the rows
            yield rich.text.Text.assemble(" " * (2 + name_width + 1), rich.text.Text.from_markup(text))


    @staticmethod
    def _summary(nodes: Sequence[Mapping[str, Any]], name_width: int) -> rich.console.RenderResult:
        """Once the run is done, a table of what each machine did: the average of its workers and of its CPU, the rows that
        it computed and its rows per second, with the labels of the columns over them."""
        from .progress import speed_text  # pylint: disable=import-outside-toplevel
        cells = []
        for node in nodes:
            final = node.get("final") or {}
            cells.append((f"{final['workers']:.1f}" if final.get("workers") is not None else "-",
                          f"{100 * final['cpu']:.0f}%" if final.get("cpu") is not None else "-",
                          f"{final['rows']:,}" if final else "-", speed_text(final.get("speed")) or "-"))
        labels = ("Workers", "CPU", "Rows", "Rows/s")
        widths = [max(len(label), *(len(row[position]) for row in cells)) for position, label in enumerate(labels)]
        header = rich.text.Text(no_wrap=True, overflow="ellipsis", style=COLUMN_LABEL_STYLE)
        header.append("  " + f"{'Node':<{name_width}}")
        for label, width in zip(labels, widths):
            header.append(f"  {label:>{width}}")
        yield header
        for node, row in zip(nodes, cells):
            line = rich.text.Text(no_wrap=True, overflow="ellipsis")
            line.append(f"{HEAD_DOT if node.get('head') else NODE_DOT} ",
                        style=NODE_DOT_STYLES.get(node.get("state") or "joined", ConsoleReporter.style_text_completed))
            line.append(f"{str(node['name'])[:name_width]:<{name_width}}")
            for text, width in zip(row, widths):
                line.append(f"  {text:>{width}}")
            yield line


def _machines(nodes: Sequence[Mapping[str, Any]], note: rich.console.RenderableType | None = None) \
        -> rich.console.RenderableType:
    """The lines of the machines of the cluster (see :class:`_MachineLines`), with the `note` above them if any."""
    return _MachineLines(nodes, note)


class _AtWidth:
    """What `function` draws for the width that is available."""

    def __init__(self, function: Callable[[int], rich.console.RenderableType]) -> None:
        self.function = function

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        yield self.function(options.max_width)


#: Most rows that the description of the stage that runs takes when the stages are compacted (it is not shown if it needs more)
COMPACT_DESCRIPTION_MAX_ROWS = 2


class _Paragraph:
    """`text` in gray, wrapped to the width that it has, if it takes at most `max_rows` rows; nothing otherwise."""

    def __init__(self, text: str, max_rows: int) -> None:
        self.text = rich.text.Text(text, style=STAGE_TIME_STYLE)
        self.max_rows = max_rows

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        lines = self.text.wrap(console, options.max_width)
        if len(lines) <= self.max_rows:
            yield from lines


class _StageHeading:
    """The title of the current stage, a bar with the tables that are done of those planned (`Progress: 2/3 tables` in it) that
    starts where the bars of the tables below do (the title is `first_width` wide at least) and, at the right end, over the
    columns of the times of the lists, the bar of the time to the next store when it applies (`save_bar` is a function of its
    width that gives it, or None)."""

    def __init__(self, title: str, done: int, total: int,
                 save_bar: Callable[[int], rich.text.Text | None] | None = None, first_width: int = 0) -> None:
        self.title, self.done, self.total, self.save_bar, self.first_width = title, done, total, save_bar, first_width

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        width = options.max_width
        line = _heading(self.title)
        save_width = TIMES_CLOCK_WIDTH + TIMES_REMAINING_WIDTH
        has_room = self.save_bar is not None and width > save_width + 40
        save = self.save_bar(save_width) if has_room else None
        right = save_width + _AlignedRows.PADDING if has_room else 0  # its room is kept when it does not apply
        line.pad_right(max(0, self.first_width - line.cell_len))
        line.append(" " * _AlignedRows.PADDING + " ")  # as the rows below: the padding and a blank before the bar
        room = width - line.cell_len - 1 - right
        label = f" Progress: {self.done}/{self.total} tables "
        if self.total and room >= len(label) + 4:
            filled = max(1 if self.done else 0, round(room * self.done / self.total))
            line.append_text(rich.text.Text.from_markup(labeled_bar(ConsoleReporter, room, filled, label, STAGE_STYLES["done"])))
        if save is not None:
            line.pad_right(max(0, width - save_width - line.cell_len))
            line.append_text(save)
        line.no_wrap = True
        yield line


def _padded(cell: Callable[[int], rich.text.Text]) -> Callable[[int], rich.text.Text]:
    """`cell` with a blank at each side (it is given the room that is left), as the bars of the tables that are done."""
    return lambda room: rich.text.Text.assemble(" ", cell(max(1, room - 2)), " ")


def _done_cell(room: int) -> rich.text.Text:
    """The bar of a table that is done, as the bar of the one that runs: full."""
    width = max(1, room - 2)  # a blank at each side
    return rich.text.Text.assemble(" ", rich.text.Text.from_markup(
        labeled_bar(ConsoleReporter, width, width, " Complete ", STAGE_STYLES["done"])), " ")


def _stages_and_steps(stages: rich.console.RenderableType, shown: Sequence[Mapping[str, Any]], scroll: bool,
                      progress: Callable[..., rich.console.RenderableType] | None,
                      title: str = "Current stage", running_stage: Mapping[str, Any] | None = None,
                      table_row: Callable[[int], rich.text.Text] | None = None, table_name: str | None = None,
                      table_times: Callable[[], tuple[float | None, float | None]] | None = None,
                      save_bar: Callable[[int], rich.text.Text | None] | None = None
                      ) -> rich.console.RenderableType:
    """The stages, each in a row of the whole width, and under them, apart, the steps of the current stage. If there is
    `progress` (a function of the width that it has, the description of the table that it shows and `body=True`), what the
    table that runs shows (its dataset, speed, machines) is under its row of the steps, after a blank row, with no border; the
    row of the table has the spinner, its name and then, in all the width that is left, `table_row` (a function of that width,
    the bar of its progress and its times at the right end). The row is there from the start of the table (`table_name`)."""
    rows = [stages]
    if shown or progress is not None:
        rows.append(rich.text.Text(""))
        shown = list(shown)
        running = next((position for position, step in enumerate(shown) if step["state"] == "running"), None) \
            if progress is not None else None
        if progress is not None and running is None and table_row is not None and table_name:
            shown.append(dict(label=table_name, state="running"))  # the table has no step yet: its row is the last one
            running = len(shown) - 1
        description = shown[running].get("detail") if running is not None else None
        right = table_row is not None
        for position, step in enumerate(shown):
            if right:
                shown[position] = dict(step, fraction=None)  # no bars of what is stored: the bars of the tables are in the list
        # right above the checklist, with no other line: its title, the bar of the tables of the stage that are done of those
        # planned and, over the columns of the times, the bar of the time to the next store of the results of the table
        tables = [step for step in shown if step.get("kind") in (None, "table")] if running_stage is not None else []
        first_width = max([len(title)] + [2 + len(str(step["label"])) for step in shown]) if table_row is not None else 0
        heading = _StageHeading(title, sum(step["state"] == "done" for step in tables), len(tables), save_bar, first_width)
        rows.append(heading)
        if right:
            # the tables that are done and the one that runs: a bar from the column of the details to the times at the right end
            for position, step in enumerate(shown):
                if position == running:
                    seconds, remaining = table_times() if table_times is not None else (step.get("seconds"), step.get("remaining"))
                    shown[position] = dict(step, fraction=None, detail=_FlexText(_padded(table_row)), seconds=seconds, remaining=remaining)
                elif step["state"] == "done":
                    shown[position] = dict(step, fraction=None, detail=_FlexText(_done_cell))
        if running is None:
            if shown:
                rows.append(step_rows(shown, True, scroll=scroll, times_right=right, first_width=first_width))
            if progress is not None and right:  # between two tables: what the last one showed stays under its row
                rows.append(rich.text.Text(""))
                rows.append(_AtWidth(lambda width: progress(width, None, body=True)))
            elif progress is not None:  # no table row to follow: its box after the others
                rows.append(_AtWidth(lambda width: progress(width, None)))
        else:
            rows.append(step_rows(shown[:running + 1], True, scroll=scroll, times_right=right, first_width=first_width))
            rows.append(rich.text.Text(""))
            rows.append(_AtWidth(lambda width: progress(width, description, body=table_row is not None)))
            if running + 1 < len(shown):
                rows.append(rich.text.Text(""))
                rows.append(step_rows(shown[running + 1:], True, scroll=scroll, times_right=right, first_width=first_width))
    return rich.console.Group(*rows)


def _startup_box(data: Mapping[str, Any]) -> Box:
    """The sections, in this order: the machines, the settings of the run and the stages of the run with the steps of the
    current one (and, if `progress` is a function of its width, the progress of the table that is computed, at the
    bottom of the current stage)."""
    settings = data.get("settings")  # the box that `enb run` draws after the last stage has none
    grid = rich.table.Table.grid(padding=(0, 2))
    grid.add_column(width=len("cpu limit"), no_wrap=True)
    grid.add_column(overflow="fold")
    for label, text in (_setting_rows(settings) if settings else []):
        grid.add_row(_label(label), rich.text.Text(text))
    # The title is enb and the project folder; the sections come in the order in which they change: what is configured,
    # the machines (their state is live) and the stages
    path = data.get("project_path")
    title = rich.text.Text("enb")  # no color: the folder of the project is what is in bold
    if path:
        title.append(" @ ")
        title.append(str(path), style="bold")
    sections = [(rich.text.Text(""), grid)] if grid.row_count else []  # the settings need no subtitle
    nodes = data.get("nodes") or []
    note = data.get("cluster_note")  # what the run waits for from the cluster, before its machines are joined
    if len(nodes) > 1 or (nodes and any(node.get("bars") is not None for node in nodes)) or note is not None:
        sections.append((rich.text.Text(""), _machines(nodes, note)))  # the machines need no subtitle
    if data.get("stages"):
        if data.get("expanded"):
            scroll = bool(data.get("scroll"))
            shown = data.get("steps") or []
            running_stage = next((stage for stage in data["stages"] if stage["state"] == "current"
                                  and not stage.get("count")), None)
            sections.append((_heading("Stages"), _stages_and_steps(stage_tree(data["stages"], scroll=scroll, times_right=bool(data.get("table_row"))), shown, scroll, data.get("progress"),
                                                                   data.get("steps_title", "Current stage"), running_stage,
                                                                   data.get("table_row"), data.get("table_name"),
                                                                   data.get("table_times"), data.get("save_bar"))))
        else:
            rows = [stage_rows(data["stages"], live=bool(data.get("scroll")))]
            progress = data.get("progress")
            current = next((stage for stage in data["stages"] if stage["state"] == "current"
                            and stage.get("description")), None)
            if current is not None:  # what the stage that runs does, if it fits in a few rows
                rows.append(_Paragraph(current["description"], COMPACT_DESCRIPTION_MAX_ROWS))
            # the table that runs is not in the steps when its progress box is: the title of the box names it
            steps = [step for step in data.get("steps") or [] if progress is None or step["state"] != "running"]
            if steps:
                rows.append(step_rows(steps, scroll=bool(data.get("scroll"))))
            if progress is not None:  # compacted stages: the table that runs is inside this part
                running = next((step for step in data.get("steps") or [] if step["state"] == "running"), None)
                description = running.get("detail") if running else None
                rows.append(_AtWidth(lambda width: progress(width, description)))
            sections.append((_heading("Stages"), rich.console.Group(*rows)))
    elif data.get("steps"):  # a script that is not a stage of a project: the steps and the table
        sections.append((_heading("Steps"), step_rows(data["steps"], bool(data.get("expanded")), scroll=bool(data.get("scroll")))))
    seconds = data.get("run_seconds")
    if seconds is None:
        from . import plan  # pylint: disable=import-outside-toplevel
        started = plan.run_started()
        seconds = None if started is None else max(0.0, time.time() - started)
    # the time of the whole run, at the right end of the top border
    total = None if seconds is None else rich.text.Text(f"⏱ {format_duration(seconds)}", style=STAGE_TIME_STYLE)
    return Box(sections, title=title, right_title=total)


# ---------------------------------------------------------------------------------------------------------------------
# The box of enb run

#: Width of the bar of the build of the container
BUILD_BAR_WIDTH = 24


def _container_row(data: Mapping[str, Any]) -> rich.text.Text:
    """The state of the container: while it is built (`container_progress` is a fraction), with a bar."""
    text = rich.text.Text(no_wrap=True, overflow="ellipsis")
    progress = data.get("container_progress")
    if progress is not None:
        filled = min(BUILD_BAR_WIDTH, max(0, round(BUILD_BAR_WIDTH * progress)))
        text.append("━" * filled, style=ConsoleReporter.style_bar_complete)
        text.append("─" * (BUILD_BAR_WIDTH - filled), style=ConsoleReporter.style_bar_track)
        text.append(f" {100 * progress:3.0f}%  ")
    text.append(data["container"])
    return text


def format_bytes(count: float) -> str:
    """A size in the unit that has at most 3 digits before the point: `31 GB`, `512 MB`."""
    for unit in ("B", "kB", "MB", "GB"):
        if count < 1000 or unit == "GB":
            return f"{count:.0f} {unit}"
        count /= 1000
    return f"{count:.0f} GB"


def _limit_percent(floor: float) -> str:
    """The memory limit of a machine (the percentage of its RAM that rows may use) whose rows keep `floor` of it free."""
    return f"{round(100 * (1 - floor), 6):g}"


def describe_hardware(node: Mapping[str, Any]) -> tuple[str, str]:
    """(CPUs, RAM and GPUs) of a machine of the run box, as texts: the CPUs that the run uses out of those that the
    machine has, its RAM with its memory limit (the share that rows may use) if it has one, and its GPUs."""
    hardware = node.get("hardware")
    limit = node.get("cpus")
    if not hardware:
        cpus = "all CPUs" if limit is None else f"{limit} CPUs"
        floor = node.get("ram_floor")
        return cpus, "" if floor is None else f"memory limit {_limit_percent(floor)}%"
    cpus = f"{hardware['cpus']} CPUs" if limit is None or limit >= hardware["cpus"] else \
        f"{limit} of {hardware['cpus']} CPUs"
    ram = f"{format_bytes(hardware['ram'])} RAM" if hardware["ram"] else "RAM"
    floor = node.get("ram_floor")
    if floor is not None:
        ram += f", limit {_limit_percent(floor)}%"
    gpus = hardware.get("gpus") or 0
    return cpus, ram + (f" · {gpus} GPU{'s' if gpus != 1 else ''}" if gpus else "")


def _run_box(data: Mapping[str, Any]) -> Box:
    grid = rich.table.Table.grid(padding=(0, 2))
    grid.add_column(width=len("container"), no_wrap=True)
    grid.add_column(overflow="fold")
    grid.add_row(_label("container"), _container_row(data))
    for message in data.get("messages") or []:
        grid.add_row(_label("run"), rich.text.Text(message, no_wrap=True, overflow="ellipsis"))
    title = rich.text.Text("enb run", style=enb.logger.banner_enb_name_style)
    sections = [(title, grid)]
    nodes = data.get("nodes") or []
    if nodes:
        names = [str(node["name"]) for node in nodes]
        name_width = min(MAX_NODE_NAME_WIDTH, max([NODE_NAME_WIDTH] + [len(name) for name in names]))
        described = [describe_hardware(node) for node in nodes]
        cpus_width = max(len(cpus) for cpus, _ in described)
        ram_width = max(len(ram) for _, ram in described)
        lines = []
        for node, name, (cpu_text, ram_text) in zip(nodes, names, described):
            line = rich.text.Text(no_wrap=True, overflow="ellipsis")
            line.append(f"{name[:name_width]:<{name_width}}  {'head' if node['head'] else 'node':<4}  "
                        f"{cpu_text:>{cpus_width}}    {ram_text:<{ram_width}}    ")
            line.append(describe_filter(node.get("datasets")))
            lines.append(line)
            if node.get("note"):
                lines.append(rich.text.Text(f"{'':<{name_width}}  {node['note']}", style=NODE_STATE_STYLES["down"],
                                            no_wrap=True, overflow="ellipsis"))
        sections.append((_title(f"cluster · {len(nodes)} machine{'s' if len(nodes) != 1 else ''}"),
                         rich.console.Group(*lines)))
    return Box(sections)


# ---------------------------------------------------------------------------------------------------------------------
# Tables

class _Rows:
    """The body of the box of a table: a column per key or, if they do not fit, a line per key of each row."""

    def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self.rows = rows
        self.columns = list(dict.fromkeys(column for row in rows for column in row))

    @staticmethod
    def cell(row: Mapping[str, Any], column: str) -> rich.text.Text:
        value = row.get(column)
        return rich.text.Text("" if value is None else str(value))

    def __rich_console__(self, console: rich.console.Console,
                         console_options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        if not self.columns:
            yield _label("(no rows)")
        elif len(self.columns) * (MIN_COLUMN_WIDTH + 2) - 2 <= console_options.max_width:
            table = rich.table.Table(box=None, pad_edge=False, header_style=ConsoleReporter.style_text_label)
            for column in self.columns:
                values = [row[column] for row in self.rows if row.get(column) is not None]
                numeric = values and all(type(value) in (int, float) for value in values)
                table.add_column(_label(column), justify="right" if numeric else "left", overflow="fold")
            for row in self.rows:
                table.add_row(*(self.cell(row, column) for column in self.columns))
            yield table
        else:
            label_width = min(max(len(column) for column in self.columns), console_options.max_width // 2)
            for position, row in enumerate(self.rows):
                if position:
                    yield rich.text.Text("")
                grid = rich.table.Table.grid(padding=(0, 2))
                grid.add_column(width=label_width, overflow="fold")
                grid.add_column(overflow="fold")
                for column in self.columns:
                    grid.add_row(_label(column), self.cell(row, column))
                yield grid


def _table_box(data: Mapping[str, Any]) -> Box:
    return Box([(_title(data["title"]), _Rows(data["rows"]))])


# ---------------------------------------------------------------------------------------------------------------------
# Reporting and drawing

def box(data: Mapping[str, Any]) -> Box:
    """The renderable of a box, made from its data alone (see the module documentation)."""
    return dict(startup=_startup_box, run=_run_box, table=_table_box)[data["kind"]](data)


def box_text(data: Mapping[str, Any], width: int = TEXT_WIDTH) -> str:
    """The box as plain text, `width` characters wide."""
    output = io.StringIO()
    rich.console.Console(file=output, width=width, color_system=None, force_terminal=False, force_jupyter=False,
                         legacy_windows=False).print(box(data))
    return output.getvalue().rstrip("\n")


def print_box(data: Mapping[str, Any], file: IO[str]) -> None:
    """Print a box to the console, above the live progress box if one is shown. It takes the width of the console, and
    has no color codes if the output is not a terminal."""
    from enb._console import hosted, screen, terminal  # pylint: disable=import-outside-toplevel
    console = ConsoleReporter.console
    if hosted.transcript_path() and not screen.current().active:
        # The screen is that of `enb run`, which is still drawn: what follows the screen of the stage goes to the
        # transcript that `enb run` writes at the end, with the width of that terminal
        width = console.width if console is not None else None
        console = rich.console.Console(file=file, force_jupyter=False, force_terminal=True, width=width,
                                       color_system=terminal.color_system())
    console = console or terminal.console(
        file=file, force_jupyter=False, force_terminal=True if options.force_live_progress else None)
    console.print(box(data))


def log_box(data: Mapping[str, Any], level: object) -> None:
    """Report a box as a log message of the given level (a :class:`enb._console.log.LogLevel`)."""
    enb.logger.log(box_text(data), level=level, data=data)


def _plain(value: object) -> object:
    """`value` as a plain value: numbers, booleans, strings and None are kept (numpy ones converted), the rest is its
    text."""
    if value is None or type(value) in (bool, int, float, str):
        return value
    item = getattr(value, "item", None)
    if item is not None and getattr(value, "ndim", None) == 0:
        value = item()
        if type(value) in (bool, int, float, str):
            return value
    return str(value)


def report_table(title: str, rows: Iterable[Mapping[str, Any]]) -> None:
    """Show a small table in a box like the progress one. It is shown from `-v`, like the progress box, and not
    at all once a row has failed for good (see :func:`enb.tables.has_failed_rows`): like plots and summaries, it would
    be made from incomplete data.

    :param title: the title of the box.
    :param rows: one dictionary per row, from column name to value. The columns are all the keys, in the order in which
      they first appear; a row without one of them leaves that cell empty. Values are written with `str()`: round or
      format them as you want them shown. Numeric columns are aligned to the right.

    Other interfaces get the title and the rows as data (the `data` of a log message, see
    :class:`enb._console.reporting.LogMessage`).
    """
    plain = []
    for row in rows:
        if not isinstance(row, collections.abc.Mapping):
            raise TypeError(f"report_table needs a list of dictionaries, not of {type(row).__name__}")
        plain.append({str(column): _plain(value) for column, value in row.items()})
    if enb.tables.has_failed_rows():
        return
    log_box(dict(kind="table", title=str(title), rows=plain), enb.logger.level_verbose)
