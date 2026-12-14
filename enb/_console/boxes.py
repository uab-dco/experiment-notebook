#!/usr/bin/env python3
"""The boxes of the console, drawn like the progress box: the one with the settings at the start of a run and those of
:func:`enb.report_table`.

A box is a log message (see :mod:`enb._console.reporting`) whose `data` is a dictionary of plain values. The box is
drawn from `data` alone, so that another interface can show the same. Its `text` is the box without colors, for the
reporters that only want text. `data` is one of:

- ``{"kind": "startup", "settings": ..., "nodes": [...]}``: what ``enb.settings().as_dict()`` gives, and the nodes of a
  ray cluster as in :attr:`enb._console.reporting.TableProgress.nodes` (an empty list without a cluster).
- ``{"kind": "table", "title": ..., "rows": [{column: value, ...}, ...]}``: see :func:`report_table`.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

from typing import TYPE_CHECKING
import collections.abc
import io
import os

import rich.console
import rich.segment
import rich.table
import rich.text

import enb
from ..config import options
from .progress import ConsoleReporter, NODE_STATE_STYLES

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from typing import IO, Any

#: Width of the box in the text of its message
TEXT_WIDTH = 80
#: If the columns of a table cannot have this width each, every row is shown as one line per column instead
MIN_COLUMN_WIDTH = 6
#: Narrowest column of the node names in the box of the settings, and widest one
NODE_NAME_WIDTH, MAX_NODE_NAME_WIDTH = 13, 28


class Box:
    """Renderable with rounded borders like those of the progress box, made of sections: (title, renderable) pairs.
    The title of the first section is that of the box; those of the others are written in the line that separates
    them from the previous one."""

    def __init__(self, sections: Sequence[tuple[rich.text.Text, rich.console.RenderableType]]) -> None:
        self.sections = sections

    def __rich_console__(self, console: rich.console.Console,
                         console_options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        width = console_options.max_width
        border = console.get_style(ConsoleReporter.style_border)
        inner = max(1, width - 4)

        def edge(left: str, title: rich.text.Text, right: str):
            title = title.copy()
            title.truncate(max(1, width - 6), overflow="ellipsis")
            yield rich.segment.Segment(f"{left}─ ", border)
            yield from title.render(console, end="")
            yield rich.segment.Segment(f" {'─' * max(0, width - 5 - title.cell_len)}{right}", border)
            yield rich.segment.Segment.line()

        for position, (title, body) in enumerate(self.sections):
            yield from edge("├", title, "┤") if position else edge("╭", title, "╮")
            for line in console.render_lines(body, console_options.update_width(inner), pad=True):
                yield rich.segment.Segment("│ ", border)
                yield from line
                yield rich.segment.Segment(" │", border)
                yield rich.segment.Segment.line()
        yield rich.segment.Segment(f"╰{'─' * max(0, width - 2)}╯", border)
        yield rich.segment.Segment.line()


def _label(text: str) -> rich.text.Text:
    return rich.text.Text(text, style=ConsoleReporter.style_text_label)


def _title(text: str) -> rich.text.Text:
    return rich.text.Text(" ".join(text.split()), style=ConsoleReporter.style_title_atable)


# ---------------------------------------------------------------------------------------------------------------------
# The box of the settings

def split_alternatives(pattern: str) -> list[str]:
    """The alternatives of a regular expression: what `|` separates outside parentheses and brackets."""
    parts, current, depth, in_class, escaped = [], "", 0, False, False
    for char in pattern:
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif in_class:
            in_class = char != "]"
        elif char == "[":
            in_class = True
        elif char in "()":
            depth += 1 if char == "(" else -1
        elif char == "|" and not depth:
            parts.append(current)
            current = ""
            continue
        current += char
    return parts + [current]


def describe_filter(pattern: str | None) -> str:
    """Short text of the datasets filter of a node (see enb.parallel._ray.normalized_pattern)."""
    if pattern in (None, "", ".*"):
        return "all datasets"
    cohorts = enb.parallel._ray.filter_cohorts(pattern)
    if cohorts is not None:
        return f"{len(cohorts)} cohorts" if len(cohorts) > 3 else \
            f"cohort{'s' if len(cohorts) > 1 else ''} {', '.join(cohorts)}"
    alternatives = split_alternatives(pattern)
    return f"{len(alternatives)} dataset groups" if len(alternatives) > 1 else f"only {pattern}"


def _stage_name(settings: Mapping[str, Any]) -> str:
    return settings["stage"].removesuffix(".py")


def _setting_rows(settings: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The (label, text) rows of the settings."""
    stage = _stage_name(settings)

    def short(path: str | None) -> str:
        # The folder named after the stage is not repeated: it is in the title
        if path and os.path.basename(path) == stage and os.path.dirname(path):
            return os.path.join(os.path.dirname(path), "…")
        return str(path)

    rows = []
    if settings["project"] != ".":
        rows.append(("project", settings["project"]))
    for root, counts in settings["datasets"].items():
        text = f"{root} (all files)" if list(counts.values()) == [None] \
            else f"{root}: " + ", ".join(f"{name} {count}" for name, count in counts.items())
        rows.append(("" if rows and rows[-1][0] in ("datasets", "") else "datasets", text))
    if settings["computing"]["cluster"] != "none":
        rows.append(("cluster", settings["computing"]["cluster"]))
    persistence, outputs = settings["persistence"], settings["outputs"]
    rows.append(("persistence", f"{persistence['folder']} · every {persistence['save_period_s']:g} s"))
    rows.append(("outputs", f"{short(outputs['plots'])} · {short(outputs['analysis'])}"))
    computing, run = settings["computing"], settings["run"]
    parts = [f"{computing['cpu_limit']} CPUs", f"RAM {100 * computing['ram_fraction']:g}%", f"cohort {run['cohort']}"]
    if run["quick"] != "off":
        parts.append(f"quick {run['quick']}")
    if run["force"]:
        parts.append("force")
    if run["render_only"]:
        parts.append("render only")
    rows.append(("computing", " · ".join(parts)))
    return rows


def _node_section(nodes: Sequence[Mapping[str, Any]]) -> tuple[rich.text.Text, rich.console.RenderableType]:
    """The section of the cluster: its title and one line per node."""
    joined = [node for node in nodes if node.get("state", "joined") == "joined"]
    gpus = sum(node.get("gpus", 0) for node in joined)
    title = _title(f"cluster · {len(joined)} of {len(nodes)} machine{'s' if len(nodes) != 1 else ''} · "
                   f"{sum(node['cpus'] for node in joined)} CPUs"
                   + (f" · {gpus} GPU{'s' if gpus != 1 else ''}" if gpus else ""))
    # The head is named by its host name, like in the progress box; the column of the state says which one it is
    names = [str(node["name"]) for node in nodes]
    name_width = min(MAX_NODE_NAME_WIDTH, max([NODE_NAME_WIDTH] + [len(name) for name in names]))
    cpus = [f"{node['cpus']} CPUs" if node["cpus"] or node.get("state", "joined") == "joined" else "-"
            for node in nodes]
    cpus_width = max(len(text) for text in cpus)
    lines = []
    for node, name, cpu_text in zip(nodes, names, cpus):
        state = node.get("state", "joined")
        shown = "head" if node["head"] else state
        line = rich.text.Text(no_wrap=True, overflow="ellipsis")
        line.append(f"{name[:name_width]:<{name_width}}  {cpu_text:>{cpus_width}}    ")
        line.append(f"{shown:<11}", style=NODE_STATE_STYLES[state] if state != "joined" else "")
        if "ram_floor" in node:  # the fraction of its RAM that its rows keep free
            floor = node["ram_floor"]
            line.append(f"{'no RAM floor' if floor is None else f'RAM floor {100 * floor:g}%':<16}")
        line.append(describe_filter(node.get("datasets")))
        lines.append(line)
    return title, rich.console.Group(*lines)


def _startup_box(data: Mapping[str, Any]) -> Box:
    settings = data["settings"]
    grid = rich.table.Table.grid(padding=(0, 2))
    grid.add_column(width=len("persistence"), no_wrap=True)
    grid.add_column(overflow="fold")
    for label, text in _setting_rows(settings):
        grid.add_row(_label(label), rich.text.Text(text))
    title = rich.text.Text.assemble(("enb", enb.logger.banner_enb_name_style), " · ", _title(_stage_name(settings)))
    sections = [(title, grid)]
    if data.get("nodes"):
        sections.append(_node_section(data["nodes"]))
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
    return dict(startup=_startup_box, table=_table_box)[data["kind"]](data)


def box_text(data: Mapping[str, Any], width: int = TEXT_WIDTH) -> str:
    """The box as plain text, `width` characters wide."""
    output = io.StringIO()
    rich.console.Console(file=output, width=width, color_system=None, force_terminal=False, force_jupyter=False,
                         legacy_windows=False).print(box(data))
    return output.getvalue().rstrip("\n")


def print_box(data: Mapping[str, Any], file: IO[str]) -> None:
    """Print a box to the console, above the live progress box if one is shown. It takes the width of the console, and
    has no color codes if the output is not a terminal."""
    console = ConsoleReporter.console or rich.console.Console(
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
