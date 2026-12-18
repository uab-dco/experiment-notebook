#!/usr/bin/env python3
"""What the run waits for before the first table shows its progress: starting ray and waiting for the nodes of the
cluster to join, which can take a while with nothing else on the screen.

``with phase("starting ray"):`` shows, from `-v`, a line with a spinner, the text and the seconds that it has taken, which
disappears when the block ends. The text can change meanwhile (``phase.update("waiting for the nodes: 1 of 2")``). Where
the output is not a terminal, or another live display is active, the text is logged instead (once for each text, at the debug level, not at -v). In
the screen of `enb run` (see :mod:`enb._console.screen`) the phase is not a line of its own and is not logged: the screen is
taken as soon as the phase starts, and the box of the run shows it as the running step of the current stage (see
:func:`step`), where the progress of the first table will be.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/17"

import contextlib
import time
from typing import TYPE_CHECKING

import rich.console
import rich.live
import rich.spinner
import rich.table
import rich.text

import enb

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The phases that are going on, the innermost last
_stack: list["Phase"] = []
#: The live line shown for them, or None
_live: rich.live.Live | None = None


class Phase:
    """One thing that the run waits for. See the module documentation."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.started = time.monotonic()

    def update(self, text: str) -> None:
        """Change what is said about the wait. The line changes at its next refresh, or the text is logged without a
        terminal."""
        if text == self.text:
            return
        self.text = text
        if _live is None and _stack and _stack[-1] is self:
            _log(self)

    def __rich__(self) -> rich.console.RenderableType:
        grid = rich.table.Table.grid(padding=(0, 1))
        grid.add_column()
        grid.add_column()
        grid.add_row(rich.spinner.Spinner("dots", style=enb._console.progress.ConsoleReporter.style_spinner),
                     rich.text.Text.assemble(self.text, (f"  {time.monotonic() - self.started:.0f}s", "#707070")))
        return grid


#: The texts that were logged already: each is logged once per process (the tables that follow find the workers started)
_logged: set[str] = set()


def _log(phase: Phase) -> None:
    from enb._console import screen  # pylint: disable=import-outside-toplevel
    if screen.current().active or phase.text in _logged:
        return  # the screen is live, and the box shows what the run is doing
    _logged.add(phase.text)
    enb.logger.debug(f"{phase.text}...")


def _wanted() -> bool:
    return enb.logger.is_wanted(enb.logger.level_verbose) and not enb.parallel._ray.is_parallel_process()


@contextlib.contextmanager
def phase(text: str) -> Iterator[Phase]:
    """Show `text` while the block runs (see the module documentation). Phases may be nested: the innermost is shown."""
    global _live  # pylint: disable=global-statement
    item = Phase(text)
    if not _wanted():
        yield item
        return
    _stack.append(item)
    in_screen = _take_screen()
    if _live is None and not in_screen:
        console = rich.get_console()
        if console.is_terminal:
            try:
                _live = rich.live.Live(_Innermost(), console=console, transient=True, refresh_per_second=4)
                _live.start()
            except Exception:  # pylint: disable=broad-except
                _live = None
    if _live is None and not in_screen:
        _log(item)
    try:
        yield item
    finally:
        if item in _stack:
            _stack.remove(item)
        if not _stack and _live is not None:
            with contextlib.suppress(Exception):
                _live.stop()
            _live = None


def _take_screen() -> bool:
    """Take the screen of `enb run` (the box that the table progress uses) if it is to be used: the box of the run shows
    the phases from now on. True if the screen is used."""
    from enb._console import screen  # pylint: disable=import-outside-toplevel
    if not (screen.Screen.wanted() or screen.current().active):
        return False
    try:
        screen.current().start()
    except Exception as ex:  # pylint: disable=broad-except
        enb.logger.debug(f"Cannot take the screen for the startup: {ex!r}")
        return False
    return True


def step() -> list[dict]:
    """The innermost phase that is going on, as the running step of the stage (a list with one dict, as those of
    :func:`enb._console.steps.steps`), or an empty list."""
    if not _stack:
        return []
    item = _stack[-1]
    return [dict(label=item.text, state="running", seconds=time.monotonic() - item.started, detail=None)]


class _Innermost:
    """What the live line draws: the innermost phase."""

    def __rich__(self) -> rich.console.RenderableType:
        return _stack[-1] if _stack else rich.text.Text("")
