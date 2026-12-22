#!/usr/bin/env python3
"""The whole terminal for the progress of a stage run by `enb run`: the box with the settings, the machines, the stages
and the table that is computed, at the top, always from the same line; and at the bottom an area with the log messages,
each with the time since the experiment started, that can be scrolled with the keyboard.

The terminal's alternate screen is used, so nothing of it is left in the scrollback: when the stage ends, the screen is
given back, and what was logged and the final box are written to the terminal.

It is used only where the progress is live (see :func:`enb._console.settings.live_box_is_shown`), under `enb run`
(which gives the stage the plan in the environment) and in a terminal; the option `live_screen` turns it off.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import atexit
import collections
import os
import select
import sys
import threading
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING

import rich.console
import rich.box
import rich.live
import rich.panel
import rich.segment
import rich.style
import rich.table
import rich.text

import enb
from enb._console import controls, hosted, plan, reporting, terminal

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

#: Lines that the log keeps
MAX_LOG_LINES = 20000
#: Rows that the log area has at least, with its first one; if the box is taller than the screen allows, it is made
#: compact first
MIN_LOG_ROWS = 6
#: Seconds between the redraws of the screen
REFRESH_PER_SECOND = 4
#: The keys that move the log: name -> what. `home` and `end` go to the start and the end of the lines (to the left and to the
#: right), `ctrl-home` and `ctrl-end` to the oldest and the newest line
SCROLL_KEYS = {"pageup": "back", "pagedown": "forward", "ctrl-home": "start", "ctrl-end": "end", "up": "line back",
               "down": "line forward", "left": "columns left", "right": "columns right", "home": "column 0",
               "end": "last column"}
#: The keys that change the level of the messages that the log shows: `insert` shows more (toward debug), `delete` fewer
LEVEL_KEYS = ("insert", "delete")
#: Columns that the lines move with each press of `left` and `right`
COLUMN_STEP = 8
#: The keys that scroll the log, written at the right end of the title of its section (only when the log does not fit; the
#: arrows next to the keys that do the same), and the thumb and the track of its scroll bar
LEVEL_SHORTCUT = ("log level", ("Ins", "Del"))
#: How the shortcuts are written (in the title of the log and in the bottom border): what it does, then its keys, the named
#: ones between square brackets and not in bold (the arrows are glyphs), in this style
KEY_STYLE = "#d6d6d6"
SCROLL_THUMB, SCROLL_TRACK = "█", "┊"
#: The thumb and the track of the horizontal scroll bar, at the bottom of the log
HSCROLL_THUMB, HSCROLL_TRACK = "▬", "┈"
#: Styles of the log lines by level, and of their time
LEVEL_STYLES = {"error": "#ff5555", "warn": "#ff9f1c", "debug": "dim"}
#: The letter of each level, from the most important to the least (the column of the criticality of the rows of the log),
#: and its color: those of the messages of the level in the console, except for the warnings, which are orange, and the
#: information ones, which are purple
LEVEL_LETTERS = {"core": "C", "error": "E", "warn": "W", "message": "M", "verbose": "V", "info": "I", "debug": "D"}
LETTER_STYLES = {"core": "#28c9ff", "error": "#ff5555", "warn": "#ff9f1c", "message": "#28c9ff", "verbose": "#a5d3a5",
                 "info": "#9b5ccb", "debug": "#909090"}
LEVEL_COLUMN_WIDTH = 1
TIME_STYLE = "#8a8a8a"
#: What the letters of the levels that the log does not show are in the title of its section
HIDDEN_LETTER_STYLE = "#4a4a4a"
#: Style of the name of the stage in the rows of the log
STAGE_NAME_STYLE = "#6f8fb0"
BORDER_STYLE = "#adadad bold"

#: When this process started, for the time of the log if `enb run` did not give that of the experiment
_PROCESS_STARTED = time.time()


def format_elapsed(seconds: float) -> str:
    """Time since the start of the experiment as `+01:02:03` (hours, minutes and seconds)."""
    seconds = max(0, int(seconds))
    return f"+{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


class LogBuffer:
    """The messages of the log, one line each: (seconds since the experiment started, level name, text, style)."""

    def __init__(self, started: float | None = None) -> None:
        self.started = _PROCESS_STARTED if started is None else started
        self.lines: collections.deque[tuple[float, str, str, str | None]] = collections.deque(maxlen=MAX_LOG_LINES)
        self._partial = ""
        self._partial_first = None
        self._lock = threading.Lock()

    def add(self, text: str, level: str = "message", end: str = "\n", when: float | None = None,
            style: str | None = None) -> None:
        """Add a message. One that does not end its line is continued by the next one."""
        when = time.time() if when is None else when
        with self._lock:
            if self._partial_first is None:
                self._partial_first = when
            pieces = (self._partial + text + end).split("\n")
            for position, piece in enumerate(pieces[:-1]):
                self.lines.append(((self._partial_first if position == 0 else when) - self.started, level, piece, style))
            if len(pieces) > 1:
                self._partial_first = when if pieces[-1] else None
            self._partial = pieces[-1]

    def snapshot(self) -> list[tuple[float, str, str, str | None]]:
        """The lines so far, with the one that is not finished last."""
        with self._lock:
            lines = list(self.lines)
            if self._partial:
                lines.append(((self._partial_first or time.time()) - self.started, "message", self._partial, None))
        return lines


#: Most characters of the stage (`s3.4`) that are written in each row of the log
STAGE_NAME_WIDTH = 20


def current_stage_name() -> str:
    """The stage that this process runs as the roadmap numbers it, `s3.4` (no name), or "" if it is not a stage."""
    script = os.environ.get(plan.STAGE_VARIABLE) or (os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] else "")
    number = plan.stage_number(script) if script else ""
    return f"s{number}" if number else ""


def shortcut_pieces(action: str, keys: Iterable[str]) -> list[tuple[str, str]]:
    """The (text, style) pieces that write a shortcut: `action` and then its keys, those with a name between square brackets
    (`level [Ins]/[Del]`; the arrows are written as they are). The same in all the places that show shortcuts."""
    pieces = [(action, TIME_STYLE)]
    for position, key in enumerate(keys):
        pieces.append(("/" if position and key.isascii() else " ", TIME_STYLE if position and key.isascii() else ""))
        pieces.append((key if not key.isascii() else f"[{key}]", KEY_STYLE))
    return pieces


def shortcuts_text(shortcuts: Iterable[tuple[str, Iterable[str]]]) -> rich.text.Text:
    """The shortcuts, `action [Key]`, separated by two blanks."""
    text = rich.text.Text(no_wrap=True)
    for position, (action, keys) in enumerate(shortcuts):
        if position:
            text.append("  ")
        for piece, style in shortcut_pieces(action, keys):
            text.append(piece, style=style)
    return text


def log_row(line: tuple[float, str, str, str | None], width: int, stage: str | None = None, column: int = 0) -> rich.text.Text:
    """A row of the log area: the time since the start of the experiment, the `stage` that wrote it (if it is given, cut to
    STAGE_NAME_WIDTH), the letter of the level of the message (see `LEVEL_LETTERS`) and the message from its `column`, cut
    to `width`."""
    seconds, level, text, style = line
    row = rich.text.Text(no_wrap=True, overflow="ellipsis")
    row.append(f"{format_elapsed(seconds)} ", style=TIME_STYLE)
    if stage:
        row.append(f"{stage[:STAGE_NAME_WIDTH]} ", style=STAGE_NAME_STYLE)
    message_style = style or LEVEL_STYLES.get(level, "")
    row.append(f"{LEVEL_LETTERS.get(level, ' ')} ", style=LETTER_STYLES.get(level, ""))
    plain = rich.text.Text.from_markup(text).plain if "[/" in text else text
    row.append(plain.replace("\t", "    ").replace("\r", "")[column:], style=message_style)
    row.truncate(max(1, width), overflow="ellipsis")
    return row


class LogArea:
    """The area of the log at the bottom of the screen, which can be scrolled back and to the sides, and shows the messages
    of the levels from `core` to the selected one."""

    def __init__(self, buffer: LogBuffer) -> None:
        self.buffer = buffer
        #: Rows above the last line that the area is scrolled back; 0 follows the log
        self.offset = 0
        #: Columns of the messages that are out of the area at its left
        self.column = 0
        #: The name of the least important level that is shown (None: that of the console, when the area is first drawn)
        self.level = None
        self.rows = 1
        #: Rows of the log that the last drawing showed (fewer than the area has if the horizontal bar takes one)
        self.shown_rows = 0

    def selected(self) -> str:
        """The name of the least important level that the log shows."""
        if self.level is None:
            self.level = enb.logger.selected_log_level.name
        return self.level

    def step_level(self, key: str) -> None:
        """`insert` shows the messages of the next level (toward debug), `delete` those of the previous one (toward core)."""
        names = list(LEVEL_LETTERS)
        position = names.index(self.selected()) + (1 if key == "insert" else -1)
        self.level = names[min(len(names) - 1, max(0, position))]
        self.offset = 0

    def visible_lines(self) -> list[tuple[float, str, str, str | None]]:
        """The lines of the levels that are shown."""
        names = list(LEVEL_LETTERS)
        shown = set(names[:names.index(self.selected()) + 1])
        return [line for line in self.buffer.snapshot() if line[1] in shown]

    def scroll(self, key: str) -> None:
        """Move the area: `pageup`/`pagedown` by a page, `ctrl-home` to the oldest line, `ctrl-end` to the newest, `left` and
        `right` by COLUMN_STEP columns, `home` to the first column and `end` to the last one."""
        total = len(self.visible_lines())
        page = max(1, self.rows - 1)
        if key == "pageup":
            self.offset = min(max(0, total - page), self.offset + page)
        elif key == "pagedown":
            self.offset = max(0, self.offset - page)
        elif key == "ctrl-home":
            self.offset = max(0, total - page)
        elif key == "ctrl-end":
            self.offset = 0
        elif key == "up":
            self.offset = min(max(0, total - max(1, self.rows - 1)), self.offset + 1)
        elif key == "down":
            self.offset = max(0, self.offset - 1)
        elif key == "left":
            self.column = max(0, self.column - COLUMN_STEP)
        elif key == "right":
            self.column += COLUMN_STEP
        elif key == "home":
            self.column = 0
        elif key == "end":
            self.column = 10 ** 9  # the last one of the longest line shown: it is limited when drawn

    def title(self, width: int, scrollable: bool) -> rich.text.Text:
        """The title of the area: `Log`, the letters of the levels (those that are shown in their color, the others dark) with
        the name of the least important one that is shown (the threshold) written in full between square brackets, the lines
        newer than those shown, the columns that are out at the left and, at its right end and only if the log can be
        scrolled, the keys."""
        title = rich.text.Text("Log", style="bold", no_wrap=True)
        shown = list(LEVEL_LETTERS).index(self.selected())
        title.append("  ")
        for position, name in enumerate(LEVEL_LETTERS):
            if position == shown:
                title.append(f"[{name}]", style=LETTER_STYLES[name])
            else:
                title.append(LEVEL_LETTERS[name], style=LETTER_STYLES[name] if position < shown else HIDDEN_LETTER_STYLE)
        if self.offset:
            title.append(f"  {self.offset} newer lines below", style=TIME_STYLE)
        if self.column:
            title.append(f"  ← {self.column} columns", style=TIME_STYLE)
        return title

    def lines(self, width: int, rows: int) -> list[rich.text.Text]:
        """The `rows` rows of the area (the first is its title, see `title`), `width` characters wide."""
        self.rows = rows
        lines = self.visible_lines()
        stage = current_stage_name()
        # the columns of the message that fit after the time, the stage and the letter of the level
        fixed = len(format_elapsed(0)) + 1 + (min(len(stage), STAGE_NAME_WIDTH) + 1 if stage else 0) + 2
        room = max(1, width - fixed)
        longest = max([len(rich.text.Text.from_markup(line[2]).plain if "[/" in line[2] else line[2]) for line in lines],
                      default=0)
        horizontal = longest > room and rows >= 3  # the bar of the columns takes the last row
        visible = max(0, rows - 1 - (1 if horizontal else 0))
        self.shown_rows = visible
        self.offset = min(self.offset, max(0, len(lines) - visible))
        end = len(lines) - self.offset
        shown = lines[max(0, end - visible):end]
        self.column = min(self.column, max(0, longest - room))
        rows_text = [self.title(width, True)]
        rows_text += [log_row(line, width, stage, self.column) for line in shown]
        rows_text += [rich.text.Text("")] * (rows - len(rows_text) - (1 if horizontal else 0))
        if horizontal:
            rows_text.append(self.horizontal_bar(width, fixed, room, longest))
        return rows_text

    def horizontal_bar(self, width: int, fixed: int, room: int, longest: int) -> rich.text.Text:
        """The bar of the columns: a thumb `▬` where the part of the messages that is shown is (the messages are drawn after the
        `fixed` columns of the time, the stage and the level, so the bar is under them) and a thin line elsewhere."""
        span = max(1, width - fixed)
        size = max(1, round(span * room / longest))
        start = round((span - size) * self.column / max(1, longest - room))
        bar = rich.text.Text(" " * fixed)
        bar.append(HSCROLL_TRACK * start, style="dim")
        bar.append(HSCROLL_THUMB * size, style=TIME_STYLE)
        bar.append(HSCROLL_TRACK * max(0, span - start - size), style="dim")
        return bar

    def scrollbar(self, rows: int) -> list[str] | None:
        """The characters of a scroll bar for `rows` rows of the log (a thick thumb `█` where the visible part is, a thin
        line elsewhere), or None if the log fits in them."""
        total = len(self.visible_lines())
        if rows < 1 or total <= rows:
            return None
        size = max(1, round(rows * rows / total))
        top = round((rows - size) * (1 - self.offset / max(1, total - rows)))
        return [SCROLL_THUMB if top <= row < top + size else SCROLL_TRACK for row in range(rows)]


class ScreenLog(reporting.Reporter):
    """The reporter that puts the log messages in the log area while the screen is used."""

    #: The area shows the levels that the user selects while the run goes on, so all of them are kept
    log_level = "debug"

    def __init__(self, buffer: LogBuffer) -> None:
        self.buffer = buffer

    def on_log(self, message: reporting.LogMessage) -> None:
        if message.data is not None or message.rule:
            return  # the box is on the screen, and the rules are of the log of a terminal
        foreign = reporting.foreign_file(message.file)
        if foreign is not None:  # not for the log: e.g. dill captures what dis.dis prints
            if reporting.Reporters.console_log not in reporting.Reporters.log:  # (that one writes it, if it is there)
                foreign.write(f"{message.text}{message.end}")
            return
        self.buffer.add(message.text, message.level, message.end, message.time or None, message.style)


class _Tee:
    """Stand-in of the standard output and error while the screen is used: what is written goes to the log area."""

    def __init__(self, buffer: LogBuffer, level: str, original: object = None) -> None:
        self.buffer, self.level = buffer, level
        self.original = original
        self.encoding, self.errors = "utf-8", "replace"
        #: Marks the stream as the terminal of the process (see :func:`enb._console.reporting.foreign_file`)
        self.enb_standard = True

    def write(self, text: str) -> int:
        if text:
            self.buffer.add(text, self.level, "")
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        """The descriptor of the real stream, for what needs one (e.g. ray's faulthandler.enable()): what is written to
        it directly goes to the terminal, not to the log area."""
        original = self.original if self.original is not None else (sys.__stderr__ if self.level == "error"
                                                                    else sys.__stdout__)
        return original.fileno()


class KeyReader(threading.Thread):
    """Reads the keys of the terminal (without waiting for Enter, and leaving Ctrl-C as it is) and gives their names to
    `handler`: `pageup`, `pagedown`, `home`, `end`, `f1`..., or the character."""

    ESCAPES = {b"\x1b[5~": "pageup", b"\x1b[6~": "pagedown", b"\x1b[H": "home", b"\x1b[F": "end", b"\x1b[1~": "home",
               b"\x1b[4~": "end", b"\x1bOH": "home", b"\x1bOF": "end", b"\x1b[15~": "f5", b"\x1b[17~": "f6", b"\x1b[18~": "f7", b"\x1b[19~": "f8",
               b"\x1b[1;5H": "ctrl-home", b"\x1b[1;5F": "ctrl-end", b"\x1b[2~": "insert", b"\x1b[3~": "delete",
               b"\x1b[A": "up", b"\x1b[B": "down", b"\x1b[C": "right", b"\x1b[D": "left", b"\t": "tab"}

    def __init__(self, handler: Callable[[str], None], fd: int | None = None) -> None:
        super().__init__(daemon=True, name="enb-keys")
        self.handler = handler
        self.fd = sys.__stdin__.fileno() if fd is None else fd
        self._halt = threading.Event()
        self._saved = None

    def start(self) -> None:
        import termios  # pylint: disable=import-outside-toplevel
        import tty  # pylint: disable=import-outside-toplevel
        self._saved = termios.tcgetattr(self.fd)
        tty.setcbreak(self.fd)
        super().start()

    def stop(self) -> None:
        """Stop reading and give the terminal back as it was."""
        self._halt.set()
        if self._saved is not None:
            import termios  # pylint: disable=import-outside-toplevel
            try:
                termios.tcsetattr(self.fd, termios.TCSADRAIN, self._saved)
            except (termios.error, OSError):
                pass
            self._saved = None

    def run(self) -> None:
        while not self._halt.is_set():
            try:
                ready, _, _ = select.select([self.fd], [], [], 0.2)
                if not ready:
                    continue
                data = os.read(self.fd, 64)
            except (OSError, ValueError):
                return
            for name in self.names(data):
                try:
                    self.handler(name)
                except Exception as ex:  # pylint: disable=broad-except
                    enb.logger.debug(f"Key handler failed: {ex!r}")

    @classmethod
    def names(cls, data: bytes) -> list[str]:
        """The names of the keys in `data` (what was read at once)."""
        names = []
        while data:
            for sequence in sorted(cls.ESCAPES, key=len, reverse=True):
                if data.startswith(sequence):
                    names.append(cls.ESCAPES[sequence])
                    data = data[len(sequence):]
                    break
            else:
                if data[:1] == b"\x1b" and len(data) > 1:  # a sequence that is not known: ignore it
                    data = data[2:]
                    while data and data[:1] not in b"~ABCDEFHPQRS" and len(data) > 0 and data[0] < 0x40:
                        data = data[1:]
                    data = data[1:]
                else:
                    names.append(data[:1].decode("utf-8", "replace"))
                    data = data[1:]
        return names


class _ScreenView:
    """What the screen shows: the box at the top, from its first line, and the log in the rows that are left."""

    def __init__(self, screen: Screen) -> None:
        self.screen = screen

    def __rich_console__(self, console: rich.console.Console,
                         options: rich.console.ConsoleOptions) -> rich.console.RenderResult:
        from enb._console import boxes, startup  # pylint: disable=import-outside-toplevel
        from enb._console import settings as settings_module  # pylint: disable=import-outside-toplevel
        screen, reporter = self.screen, self.screen.reporter
        height = options.height or console.size.height
        width = options.max_width
        lines: list[list[rich.segment.Segment]] = []
        if reporter is not None:
            reporter.available_height = max(1, height - MIN_LOG_ROWS)
            from enb._console.progress import _ConfigurationAbove, _PanelBelow  # pylint: disable=import-outside-toplevel
            top = rich.console.Group(_ConfigurationAbove(reporter), _PanelBelow(reporter))
            lines = console.render_lines(top, options.update(height=None), pad=True)
        elif settings_module.live_box_is_shown():  # before the first table: the stages, with what the run waits for
            try:
                startup_box = boxes.box(dict(kind="startup", settings=settings_module.current_dict(), expanded=True,
                                             stages=plan.stage_plan(), steps=startup.step(), nodes=startup.nodes(),
                                             cluster_note=startup.cluster_note(), scroll=True,
                                             project_path=plan.project_path()))
                lines = console.render_lines(startup_box, options.update(height=None), pad=True)
            except Exception as ex:  # pylint: disable=broad-except
                enb.logger.debug(f"Cannot draw the box of the startup: {ex!r}")
        inside = (lines and self._is_bottom(lines[-1]) and (reporter is None or reporter.panel_embedded))
        if inside:
            yield from self._join(self._with_log(console, options, lines, width, height))
            return
        lines = lines[:max(0, height - 2)]
        yield from self._join(lines)
        rows = height - len(lines)
        if rows >= 2:
            texts = controls.editor_lines(width, rows) if controls.editing() else screen.log_area.lines(width, rows)
            log_lines = [console.render_lines(row, options.update(width=width, height=1), pad=True)[0]
                         for row in texts]
            yield from self._join(log_lines)

    @staticmethod
    def _is_bottom(line: list[rich.segment.Segment]) -> bool:
        """True if `line` is the bottom border of a box."""
        return "".join(segment.text for segment in line).startswith("╰")

    def _with_log(self, console: rich.console.Console, options: rich.console.ConsoleOptions,
                  lines: list[list[rich.segment.Segment]], width: int, height: int) -> list[list[rich.segment.Segment]]:
        """The lines of the box with its last border replaced by the log section (a blank row, the title of the section, the
        rows of the log with a scroll bar in the border if it does not fit) and then the border, with the label of the
        shortcuts at its right."""
        bottom, lines = lines[-1], lines[:-1][:max(0, height - 2 - 3)]
        border = next((segment.style for segment in bottom if segment.text.strip()), None)
        rows = max(0, height - len(lines) - 2)  # the rows of the section: its title and the log
        out = list(lines)
        if rows >= 2:
            area = self.screen.log_area
            editing = controls.editing()
            texts = controls.editor_lines(width - 4, rows) if editing else area.lines(width - 4, rows)  # the first is the title
            bar = None if editing else area.scrollbar(area.shown_rows)
            side = rich.segment.Segment("│", border)
            blank = [rich.segment.Segment("│ ", border), rich.segment.Segment(" " * (width - 4)),
                     rich.segment.Segment(" │", border)]
            out.append(blank)
            for position, text in enumerate(texts):
                line = console.render_lines(text, options.update(width=width - 4, height=1), pad=True)[0]
                end = [rich.segment.Segment(" │", border)]
                if bar is not None and 0 < position <= len(bar):
                    thumb = bar[position - 1] == SCROLL_THUMB
                    end = [rich.segment.Segment(bar[position - 1], rich.style.Style.parse(TIME_STYLE if thumb else "dim")),
                           side]
                out.append([rich.segment.Segment("│ ", border), *line, *end])
        out.append(self._bottom_border(width, border))
        return out

    @staticmethod
    def _bottom_border(width: int, border: rich.style.Style | None) -> list[rich.segment.Segment]:
        """The bottom border of the box, with the shortcuts of the keys that change something while the run goes on at its
        right, separated from the corner by a line character."""
        shortcuts = [LEVEL_SHORTCUT] + [(what, (key,)) for key, what in controls.shortcuts()]
        text = shortcuts_text(shortcuts)
        text.end = ""
        fill = width - 5 - text.cell_len
        if fill < 0:  # no room for them
            return [rich.segment.Segment("╰" + "─" * max(0, width - 2) + "╯", border)]
        segments = list(text.render(rich.console.Console(width=10 ** 4, force_terminal=True, color_system="truecolor")))
        return [rich.segment.Segment("╰" + "─" * fill + " ", border), *[seg for seg in segments if seg.text != "\n"],
                rich.segment.Segment(" ─╯", border)]

    @staticmethod
    def _join(lines: list[list[rich.segment.Segment]]) -> rich.console.RenderResult:
        for line in lines:
            yield from line
            yield rich.segment.Segment.line()


class Screen:
    """The screen of the process, see the module documentation. Use the one of :func:`current`."""

    def __init__(self) -> None:
        self.buffer = LogBuffer(plan.run_started())
        self.log_area = LogArea(self.buffer)
        #: The progress (ConsoleReporter) of the table that is shown, which stays after the table ends until the next one
        self.reporter = None
        self.live = None
        self.console = None
        self.keys = None
        self.active = False
        #: True while the summary of the shortcuts is shown (F1)
        self._saved = None
        self._lock = threading.RLock()
        #: What stays in the terminal when the screen is given back: one line per table that ended (shown with -vv), and
        #: the rows that the stage computed, for the line of the stage (shown with -v)
        self.table_lines: list[tuple[str, str, str]] = []  # table name, text up to its rows, end of the text
        self.rows = 0
        #: Functions that get the name of each key that is not of the log (for the controls of the run)
        self.key_handlers: list[Callable[[str], bool | None]] = [controls.handle_key]

    @staticmethod
    def wanted() -> bool:
        """True if the progress should use the screen: under `enb run`, live in a terminal, in the main process."""
        try:
            from enb._console import settings  # pylint: disable=import-outside-toplevel
            import multiprocess  # pylint: disable=import-outside-toplevel
            return bool(os.environ.get(plan.STAGES_VARIABLE)) and enb.config.options.live_screen \
                and settings.live_box_is_shown() and sys.stdin.isatty() and sys.__stdout__.isatty() \
                and not enb.parallel._ray.is_parallel_process() and multiprocess.parent_process() is None
        except Exception:  # pylint: disable=broad-except
            return False

    def start(self, console: rich.console.Console | None = None, capture: bool = True, keys: bool = True) -> None:
        """Take the screen. `capture` makes the standard output and error go to the log area, and `keys` reads the
        keyboard (both for the real terminal; turned off in tests)."""
        with self._lock:
            if self.active:
                return
            self.active = True
            own_console = console is None
            self.console = console or rich.console.Console(file=sys.__stdout__, force_terminal=True,
                                                            color_system=terminal.color_system())
            if own_console and hosted.transcript_path():  # the screen is that of `enb run`: neither taken nor given back
                self.console.set_alt_screen = lambda enable=True: True
            self._saved = (list(reporting.Reporters.log), sys.stdout, sys.stderr)
            if reporting.Reporters.console_log in reporting.Reporters.log:
                reporting.Reporters.log.remove(reporting.Reporters.console_log)
            reporting.Reporters.log.append(ScreenLog(self.buffer))
            if capture:
                sys.stdout, sys.stderr = _Tee(self.buffer, "message", sys.__stdout__), _Tee(self.buffer, "error", sys.__stderr__)
            self.live = rich.live.Live(_ScreenView(self), console=self.console, screen=True, auto_refresh=True,
                                       refresh_per_second=REFRESH_PER_SECOND, redirect_stdout=False,
                                       redirect_stderr=False, vertical_overflow="crop")
            self.live.start()
            if keys:
                try:
                    self.keys = KeyReader(self.on_key)
                    self.keys.start()
                except Exception as ex:  # pylint: disable=broad-except
                    self.keys = None
                    enb.logger.debug(f"The keyboard cannot be read: {ex!r}")

    def on_key(self, name: str) -> None:
        """A key was pressed: the log area gets those that scroll it, the others go to the handlers."""
        if controls.editing():  # the editor of a limit takes all the keys
            controls.handle_key(name)
            return
        if name in SCROLL_KEYS:
            self.log_area.scroll(name)
            return
        if name in LEVEL_KEYS:
            self.log_area.step_level(name)
            return
        for handler in self.key_handlers:
            if handler(name):
                return

    def record_table(self, name: str, rows: int, seconds: float, failed: bool = False) -> None:
        """A table ended: its line is written to the terminal when the screen is given back."""
        from enb._console.progress import format_duration  # pylint: disable=import-outside-toplevel
        self.rows += rows
        verb = "failed after" if failed else "done in"
        self.table_lines.append((name, f"Table {name} {verb} {format_duration(seconds)} ({rows} rows", ")"))

    def stage_line(self, failed: bool) -> str:
        """The line of the stage that ends, with its name, time and rows."""
        from enb._console.progress import format_duration  # pylint: disable=import-outside-toplevel
        name = plan.stage_title(os.environ.get(plan.STAGE_VARIABLE) or os.path.basename(sys.argv[0]))
        try:
            started = float(os.environ.get(plan.STAGE_STARTED_VARIABLE))
        except (TypeError, ValueError):
            started = _PROCESS_STARTED
        return (f"Stage {name} {'failed after' if failed else 'done in'} {format_duration(time.time() - started)} "
                f"({self.rows} rows)")

    def attach(self, reporter: Any) -> None:
        """The progress of a table starts: it is what the box shows from now on."""
        self.start()
        self.reporter = reporter

    def stop(self) -> None:
        """Give the terminal back, and write to it what was logged since. Does nothing if the screen is not taken."""
        with self._lock:
            if not self.active:
                return
            self.active = False
            if self.keys is not None:
                self.keys.stop()
                self.keys = None
            try:
                self.live.stop()
            finally:
                logs, stdout, stderr = self._saved
                sys.stdout, sys.stderr = stdout, stderr
                reporting.Reporters.log[:] = logs
            console = self.console
            transcript = hosted.transcript_stream()
            if transcript is not None:
                # What is left in the terminal would be drawn over by the next stage: `enb run` writes it at the end.
                # From here on, what the stage writes goes there too
                console = rich.console.Console(file=transcript, force_terminal=True, width=self.console.width,
                                               color_system=terminal.color_system())
                sys.stdout = sys.stderr = transcript
            for line in self.log_area.visible_lines():
                console.print(log_row(line, console.width, current_stage_name()))
            self.buffer.lines.clear()
            self.write_summary()

    def write_summary(self) -> None:
        """Leave in the terminal one line per table (-vv) and one for the stage (-v)."""
        from enb._console.steps import failed_by_table  # pylint: disable=import-outside-toplevel
        failed = failed_by_table()  # once some row failed, every table line says how many of its rows did
        for name, text, end in self.table_lines:
            enb.logger.info(text + (f", Failed rows: {failed.get(name, 0)}" if failed is not None else "") + end)
        enb.logger.verbose(self.stage_line(bool(getattr(enb._stages, "_failed", [False])[0])))
        self.table_lines.clear()


class _Holder:
    """Where the screen of the process is kept: in an attribute of a class, not of the module, so that it is not part
    of what is sent to the workers (dill copies the global names of the functions that it sends, and the screen has
    a console, threads and locks that cannot be pickled)."""
    screen: Screen | None = None


def current() -> Screen:
    """The screen of this process (see :class:`Screen`)."""
    if _Holder.screen is None:
        _Holder.screen = Screen()
    return _Holder.screen


def stop_screen() -> None:
    """Give the screen back (see :meth:`Screen.stop`); it is called when the stage ends, also if it failed. The checks
    of the other stages that run in the background are stopped too."""
    from enb._console import estimate  # pylint: disable=import-outside-toplevel
    estimate.stop_checks()
    if _Holder.screen is not None:
        _Holder.screen.stop()


atexit.register(stop_screen)
