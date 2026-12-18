#!/usr/bin/env python3
"""Private: the live fields of a table, values that its tasks report while they run (see :func:`report`) and that the box of
the table shows under its description, e.g. the crashes found so far by a fuzzing campaign.

A task calls :func:`report` with the latest value of each field. Each worker process keeps them in a small file of a folder
of its machine (`live_folder`), which is removed when its row ends, so that no machine needs to talk to another: the head
reads those of its own machine, and those of the nodes of a ray cluster come with what each node tells it now and then
(see `enb._console.reporting.node_sample`). The table that is shown decides how to combine them (see
`enb.tables.Table.on_live` and `enb.tables.Table.on_row_done`)."""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import contextlib
import json
import os
import tempfile
import threading
from typing import TYPE_CHECKING

import enb

if TYPE_CHECKING:
    from typing import Any

#: Most live fields that are shown
MAX_FIELDS = 12
#: Most rows of the box that the live fields take
MAX_ROWS = 3


def live_folder() -> str:
    """The folder where the workers of this machine write what their rows report (the environment variable ENB_LIVE_DIR
    replaces the default one, which is of this user)."""
    return os.environ.get("ENB_LIVE_DIR") or os.path.join(tempfile.gettempdir(), f"enb_live_{os.getuid()}")


class _Row:
    """What this process keeps of the row that it computes: attributes of a class, so that nothing here is part of what is
    sent to the workers."""
    running = False
    fields: dict[str, Any] = {}
    pid = None
    lock = threading.Lock()


def row_started() -> None:
    """The worker starts a row: it can report fields from now on."""
    with _Row.lock:
        _Row.running, _Row.fields, _Row.pid = True, {}, os.getpid()


def row_finished() -> None:
    """The worker finished its row: what it reported is forgotten."""
    with _Row.lock:
        was_running, pid = _Row.running and _Row.pid == os.getpid(), _Row.pid
        _Row.running, _Row.fields = False, {}
    if was_running:
        with contextlib.suppress(OSError):
            os.remove(os.path.join(live_folder(), f"{pid}.json"))


def _plain(value: Any) -> Any:
    """The value as something that a JSON file keeps: numbers, texts and booleans stay, the rest is its text."""
    if isinstance(value, (bool, int, float, str)):
        return value
    with contextlib.suppress(Exception):
        import numbers  # pylint: disable=import-outside-toplevel
        if isinstance(value, numbers.Number):
            return float(value)
    return str(value)


def report(**fields: Any) -> None:
    """Tell the box of the table the latest value of some fields of the row that this process computes (e.g.,
    `enb.tables.report(crashes=3, executions=1.2e6)`): they are shown under the description of the table, combined with
    those of the rows that run at the same time by `Table.on_live`. Outside a row (e.g., when a column function is called
    by hand) it does nothing. A value is a number, a text or a boolean."""
    with _Row.lock:
        if not _Row.running or _Row.pid != os.getpid():
            return
        _Row.fields.update({str(name): _plain(value) for name, value in fields.items()})
        data = dict(_Row.fields)
    folder = live_folder()
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        path = os.path.join(folder, f"{os.getpid()}.json")
        with open(path + ".tmp", "w", encoding="utf-8") as file:
            json.dump(data, file)
        os.replace(path + ".tmp", path)  # the head never reads half a file
    except OSError:
        pass  # what is shown is lost, not the row


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def read_reports() -> list[dict[str, Any]]:
    """What the rows that run in this machine now reported: one dict of fields per row. The files of the workers that no longer
    exist (e.g., killed in the middle of their row) are removed."""
    folder = live_folder()
    reports = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for name in names:
        stem, extension = os.path.splitext(name)
        if extension != ".json" or not stem.isdigit():
            continue
        path = os.path.join(folder, name)
        if not _alive(int(stem)):
            with contextlib.suppress(OSError):
                os.remove(path)
            continue
        try:
            with open(path, encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            reports.append(data)
    return reports


def format_value(value: Any) -> str:
    """A field as shown: integers with thousands separators, other numbers with 4 significant digits."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{int(value):,}" if value == int(value) and abs(value) < 1e15 else f"{value:.4g}"
    return str(value)


def sum_fields(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """The sum of each numeric field over the `reports` (in the order that the fields first appear)."""
    totals: dict[str, Any] = {}
    for report_ in reports:
        for name, value in report_.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                totals[name] = totals.get(name, 0) + value
    return totals


class LiveFields:
    """The head's side for a table: reads what the rows report (rarely: a second apart), gives it to the table
    (`Table.on_live`) and keeps what the table shows. Nothing that the table does in it can stop the run."""

    PERIOD = 1.0

    def __init__(self, table: object, remote: Any = None, clock: Any = None) -> None:
        """
        :param table: the table whose rows report
        :param remote: a function that returns the reports of the nodes of a cluster (see `read_reports`), or None
        """
        import time  # pylint: disable=import-outside-toplevel
        self.table = table
        self.remote = remote
        self.clock = clock or time.monotonic
        self._read_at = None
        self._lines: list[tuple[str, str]] = []

    def update(self) -> list[tuple[str, str]]:
        """The (name, text) of the fields that the table shows now, read at most once per PERIOD."""
        now = self.clock()
        if self._read_at is not None and now - self._read_at < self.PERIOD:
            return self._lines
        self._read_at = now
        try:
            reports = read_reports() + list(self.remote() if self.remote else [])
            self.table.on_live(reports)
            live = getattr(self.table, "live", None) or {}
            self._lines = [(str(name), format_value(value)) for name, value in list(live.items())[:MAX_FIELDS]]
        except Exception as ex:  # pylint: disable=broad-except
            enb.logger.debug(f"The live fields of {type(self.table).__name__} cannot be read: {ex!r}")
        return self._lines


class RowDoneHook:
    """Gives each row that finished in this run to `Table.on_row_done`, once, as the futures complete."""

    def __init__(self, table: object) -> None:
        self.table = table
        self._seen = {}  # id -> future: kept, so that no other one gets the same id
        #: Only if the table redefines the method does it have to look at the results
        self.active = type(table).on_row_done is not enb.tables.Table.on_row_done

    def add(self, completed: Any) -> None:
        """Take note of completed futures (those already given are ignored)."""
        if not self.active:
            return
        new = [future for future in completed if id(future) not in self._seen]
        if not new:
            return
        self._seen.update((id(future), future) for future in new)
        for result in enb.tables._failures.collect(new):
            if isinstance(result, BaseException):
                continue  # lost, or raised: it is not a row
            try:
                self.table.on_row_done(result)
            except Exception as ex:  # pylint: disable=broad-except
                enb.logger.debug(f"on_row_done of {type(self.table).__name__} failed: {ex!r}")
