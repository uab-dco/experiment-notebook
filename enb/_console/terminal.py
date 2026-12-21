#!/usr/bin/env python3
"""Private: what the terminal that shows the live screen can draw, as far as the environment says."""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import os
import sys
from typing import Any, Mapping

import rich.console

#: Environment variable that says which characters to draw: "full", "basic" or "ascii" (anything else: detected)
GLYPHS_VARIABLE = "ENB_GLYPHS"
#: Terminals that have a font with few characters: the Linux console and old terminal types
_BASIC_TERMS = ("linux", "vt", "ansi", "cons25")

_SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
# What is drawn instead, one character for one, so that nothing moves. "basic" is what the Linux console and the code page
# 437 of the Windows console have: no rounded lines, no braille, few block characters. Their fonts draw heavy, double and
# light lines alike, so the heavy ones (what a bar has done) are squares; the heights of a plot are _ . - '
_BASIC = {
    **{chr(code): "·" for code in range(0x2800, 0x2900)},
    **{frame: "|/-\\"[position % 4] for position, frame in enumerate(_SPINNER)},
    **dict(zip("╭╮╯╰", "┌┐┘└")),
    **dict(zip("▁▂▃▄▅▆▇", "_..--''")),
    "━": "■", "╸": "■", "╺": "─", "┅": "-", "┈": "·", "┊": "│", "▬": "═", "□": "·", "▶": ">", "●": "•",
    "☐": "o", "☑": "x", "⏱": " ", "↔": "-",
}
_ASCII = {
    **dict.fromkeys("┌┐└┘├┤┬┴┼", "+"), **dict.fromkeys("─", "-"), "═": "=", "│": "|",
    **dict.fromkeys("░▒", ":"), "█": "#", "■": "#", "•": "*", "·": ".", "…": ".", "←": "<", "→": ">", "↑": "^",
    "↓": "v", "≈": "~", "−": "-", "µ": "u",
}
TABLES = {
    "basic": str.maketrans(_BASIC),
    "ascii": str.maketrans({**{key: _ASCII.get(value, value) for key, value in _BASIC.items()}, **_ASCII}),
}


def color_system(environ: Mapping[str, str] | None = None) -> str:
    """The `color_system` for the consoles that draw the live screen: `rich` takes a terminal for one of 16 colors unless its
    TERM says that it has more, and that is what happens in tmux (TERM `screen`, `tmux`) and in containers, where the
    purple becomes blue and the yellow and green are the bright ones of the palette of the terminal. A terminal that says
    that it has true color (COLORTERM) gets it, and tmux or kitty (or a 256 color TERM) at least 256 colors."""
    environ = os.environ if environ is None else environ
    if environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return "truecolor"
    term = environ.get("TERM", "").lower()
    if "256color" in term or "kitty" in term or term.endswith("-direct"):
        return "auto"  # rich knows these
    if environ.get("TMUX") or term.startswith(("screen", "tmux")) or environ.get("KITTY_WINDOW_ID"):
        return "256"
    return "auto"


def glyphs(environ: Mapping[str, str] | None = None, encoding: str | None = None, windows: bool | None = None) -> str:
    """Which characters the terminal can draw: "full" (any that enb uses), "basic" (those of the Linux console and of the
    old Windows console) or "ascii" (the output cannot encode more). ENB_GLYPHS says it; else it is deduced from the
    encoding of the standard output, from TERM and, on Windows, from which terminal it is."""
    environ = os.environ if environ is None else environ
    forced = environ.get(GLYPHS_VARIABLE, "").lower()
    if forced in ("full", "basic", "ascii"):
        return forced
    encoding = encoding or getattr(sys.__stdout__, "encoding", None) or "utf-8"
    try:
        "─│█".encode(encoding)
    except (LookupError, UnicodeEncodeError):
        return "ascii"
    if environ.get("TERM", "").lower().startswith(_BASIC_TERMS):
        return "basic"
    windows = os.name == "nt" if windows is None else windows
    # Windows Terminal and the terminals of editors say what they are; the old console does not
    if windows and not (environ.get("WT_SESSION") or environ.get("TERM_PROGRAM") or environ.get("TERM")):
        return "basic"
    return "full"


def translate(text: str, level: str) -> str:
    """`text` with the characters that a terminal of the given level cannot draw replaced."""
    return text if level == "full" else text.translate(TABLES[level])


class _Translated:
    """A stream that replaces, in what is written to it, the characters that the terminal cannot draw."""

    def __init__(self, stream: Any, level: str) -> None:
        self.stream, self.level = stream, level

    def write(self, text: str) -> int:
        out = translate(text, self.level)
        if self.level == "ascii":  # what has no replacement (e.g., in a message) must not stop the program
            encoding = getattr(self.stream, "encoding", None) or "ascii"
            out = out.encode(encoding, "replace").decode(encoding)
        self.stream.write(out)
        return len(text)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.stream, name)


class _TranslatedConsole(rich.console.Console):
    """A console that writes only what the terminal can draw."""

    def __init__(self, *args: Any, level: str = "basic", **kwargs: Any) -> None:
        self._level = level
        super().__init__(*args, **kwargs)

    @property
    def file(self) -> Any:
        return _Translated(rich.console.Console.file.fget(self), self._level)

    @file.setter
    def file(self, value: Any) -> None:
        rich.console.Console.file.fset(self, value)


def console(**kwargs: Any) -> rich.console.Console:
    """A `rich.console.Console` with the given arguments that draws what the terminal can show."""
    level = glyphs()
    return rich.console.Console(**kwargs) if level == "full" else _TranslatedConsole(level=level, **kwargs)


def shared_console() -> rich.console.Console:
    """The console that `rich` uses when it is not given one (`rich.get_console()`), or, if the terminal cannot draw
    everything, one of :func:`console`."""
    if glyphs() == "full":
        return rich.get_console()
    if _Shared.console is None:
        _Shared.console = console()
    return _Shared.console


class _Shared:
    console: rich.console.Console | None = None
