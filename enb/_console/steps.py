#!/usr/bin/env python3
"""The steps that the running stage goes through, to show them as a checklist: the tables that are computed and the plots
that are drawn, and any code that the script wraps in :func:`step`.

What a stage will do is only known in part. A table is listed when it starts. What :func:`enb.run_stage` is going to do
(the tables of the analyses that the script declared and their plots) is known before it starts, so it is planned then:
those are the boxes that are still empty. A table that is already stored completely is done as soon as it is listed.
``with enb.step("name"):`` lists the code in the block.

Every item is a dictionary of plain values (see :meth:`Steps.describe`): `kind` ("table", "plots" or "step"), `label`,
`detail` (or None), `state` ("planned", "running" or "done"), `seconds` (what it took, or the time so far while it runs,
or None) and `runs` (how many times it ran, a table may be computed several times). If some row failed in the process,
every table has `failed_rows`, the number of its rows that failed (see :func:`failed_by_table`).
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/17"

import contextlib
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Any

def first_line(text: str | None) -> str | None:
    """The first paragraph of a docstring (up to the first blank line) in a single line, or None."""
    paragraph = []
    for line in (text or "").strip().splitlines():
        if line.strip():
            paragraph.append(line.strip())
        elif paragraph:
            break
    return " ".join(paragraph) or None


def describe_table(table: Any) -> str | None:
    """What a table is for, to show next to it in the checklist: its `description` attribute (a short sentence that
    says what the table accomplishes), else the first paragraph of the docstring of its class, if it has one of its own."""
    description = getattr(table, "description", None)
    if isinstance(description, str) and description.strip():
        return " ".join(description.split())
    cls = table if isinstance(table, type) else type(table)
    return first_line(cls.__dict__.get("__doc__"))


def failed_by_table() -> dict[str, int] | None:
    """How many rows failed for good in each table (by the name of its class), or None if no row failed in this process:
    the lists of tables have a field "Failed rows" for all of them only then."""
    from enb.tables import _failures  # pylint: disable=import-outside-toplevel
    if not _failures.has_failed_rows():
        return None
    counts: dict[str, int] = {}
    for row in _failures.failed_rows():
        counts[row.table] = counts.get(row.table, 0) + 1
    return counts


PLANNED, RUNNING, DONE = "planned", "running", "done"
TABLE, PLOTS, STEP = "table", "plots", "step"


class Steps:
    """The steps of this process. One instance, :data:`STEPS`, is used by the run."""

    def __init__(self) -> None:
        self._items: list[dict[str, Any]] = []
        self._clock = time.monotonic
        self._lock = threading.Lock()

    def reset(self) -> None:
        """Forget all the steps."""
        with self._lock:
            self._items = []

    def _find(self, kind: str, label: str) -> dict[str, Any] | None:
        return next((item for item in self._items if item["kind"] == kind and item["label"] == label), None)

    def plan(self, kind: str, label: str, detail: str | None = None) -> None:
        """List a step that is going to run (a box that is still empty), unless it is listed already."""
        with self._lock:
            item = self._find(kind, label)
            if item is None:
                self._items.append(dict(kind=kind, label=label, detail=detail, state=PLANNED, seconds=None, runs=0,
                                        started=None))
            elif detail is not None:
                item["detail"] = detail

    def start(self, kind: str, label: str, detail: str | None = None) -> None:
        """A step starts: the one planned with that name, or a new one."""
        with self._lock:
            item = self._find(kind, label)
            if item is None:
                item = dict(kind=kind, label=label, detail=detail, state=PLANNED, seconds=None, runs=0, started=None)
                self._items.append(item)
            if detail is not None:
                item["detail"] = detail
            item.update(state=RUNNING, started=self._clock(), runs=item["runs"] + 1)

    def finish(self, kind: str, label: str, done: bool = True) -> None:
        """A step ends (a table that raised is not done: it goes back to what it was)."""
        with self._lock:
            item = self._find(kind, label)
            if item is None or item["state"] != RUNNING:
                return
            seconds = self._clock() - item["started"]
            item.update(state=DONE if done else PLANNED, started=None,
                        seconds=(item["seconds"] or 0.0) + seconds if item["runs"] > 1 else seconds)

    def mark_done(self, kind: str, label: str) -> None:
        """A step is done without running (e.g., a table that was already stored)."""
        with self._lock:
            item = self._find(kind, label)
            if item is not None and item["state"] == PLANNED:
                item.update(state=DONE)

    @contextlib.contextmanager
    def step(self, label: str, detail: str | None = None, kind: str = STEP) -> Iterator[None]:
        """List the code of the block as a step while it runs."""
        self.start(kind, label, detail)
        ok = False
        try:
            yield
            ok = True
        finally:
            self.finish(kind, label, done=ok)

    def describe(self) -> list[dict[str, Any]]:
        """The steps, in order: a list of dicts (see the module documentation)."""
        now = self._clock()
        failed = failed_by_table()
        with self._lock:
            return [dict(kind=item["kind"], label=item["label"], detail=item["detail"], state=item["state"],
                         runs=item["runs"],
                         seconds=(item["seconds"] or 0.0) + (now - item["started"]) if item["state"] == RUNNING
                         else item["seconds"],
                         **({"failed_rows": failed.get(item["label"], 0)} if failed is not None and item["kind"] == TABLE
                            else {})) for item in self._items]


#: The steps of this process
STEPS = Steps()


def step(label: str, detail: str | None = None):
    """``with enb.step("name"):`` lists the code in the block as a step of the stage, in the progress that the console
    shows."""
    return STEPS.step(label, detail)


def steps() -> list[dict[str, Any]]:
    """The steps of the running stage (see :mod:`enb._console.steps`)."""
    return STEPS.describe()
