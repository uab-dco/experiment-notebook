#!/usr/bin/env python3
"""Private: the rows that failed, and those that were lost with the machine or process computing them.

A row that fails does not stop the others: the rest of the table (and of the script) is computed and saved. A stage
with failed rows makes no plots and no summaries (their data would be incomplete and misleading), and ends by listing
them with a failing exit status. A row that was lost (its machine or worker died) is computed again, up to
MAX_ROW_LOSSES times in LOSS_WINDOW_SECONDS.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

from typing import TYPE_CHECKING
import dataclasses
import itertools
import os
import sys
import time
import traceback

import enb

if TYPE_CHECKING:
    from collections.abc import Sequence
    from enb.tables import Table

#: A row lost more than this many times in LOSS_WINDOW_SECONDS fails for good
MAX_ROW_LOSSES = 3
LOSS_WINDOW_SECONDS = 12 * 3600
#: Failed rows listed when the script ends (the rest are only counted)
MAX_LISTED_ROWS = 100
#: Tracebacks of failed rows logged by each table computation (those of column functions are logged by the workers)
MAX_LOGGED_TRACEBACKS = 3
MAX_REASON_LENGTH = 300


class RowLost(Exception):
    """The machine or worker computing a row was lost, not the row failed: it is computed again."""


@dataclasses.dataclass(frozen=True)
class FailedRow:
    """A row that failed for good."""
    #: Name of the class of the table
    table: str
    #: The index of the row
    index: object
    #: One line that tells why
    reason: str


class _State:
    """What is known of the rows in this process. Attributes of a class, not of this module, so that they are never
    part of what is sent to the workers (see enb._console.reporting.Reporters)."""
    #: (table key, loc) -> FailedRow
    failed = {}
    #: (table key, loc) -> times at which the row was lost
    losses = {}
    #: Numbers of the tables that are not persisted
    table_numbers = itertools.count()
    #: True once it was told that no plots or summaries are made
    told_no_outputs = False


def table_key(table: Table) -> tuple:
    """What identifies the rows of a table: its persistence (or the instance, if it has none) and its class."""
    path = table.csv_support_path
    if not path or os.path.abspath(path) == os.path.abspath(os.devnull):
        path = table.__dict__.get("_failures_number")
        if path is None:
            path = table.__dict__["_failures_number"] = next(_State.table_numbers)
    else:
        path = os.path.abspath(path)
    return path, type(table)


def is_failed(table: Table, loc: str) -> bool:
    """True if the row failed for good in this process: it is not computed again."""
    return bool(_State.failed) and (table_key(table), loc) in _State.failed


def note_failure(table: Table, loc: str, index: object, reason: str) -> None:
    """Note that the row failed for good."""
    _State.failed[(table_key(table), loc)] = FailedRow(type(table).__name__, index, reason)


def note_loss(table: Table, loc: str, now: float | None = None) -> int:
    """Note that the row was lost. Return how many times it was in the last LOSS_WINDOW_SECONDS."""
    now = time.time() if now is None else now
    key = (table_key(table), loc)
    times = [t for t in _State.losses.get(key, ()) if now - t < LOSS_WINDOW_SECONDS] + [now]
    _State.losses[key] = times
    return len(times)


def failed_rows() -> list[FailedRow]:
    """The rows that failed for good in this process (see :class:`FailedRow`)."""
    return list(_State.failed.values())


def has_failed_rows() -> bool:
    """True if some row failed for good in this process: then no plots nor summaries are made."""
    return bool(_State.failed)


def forget_failed_rows() -> None:
    """Forget the failed and lost rows, so that they are computed again and plots are made (for interactive use, after
    fixing what was wrong; `enb` scripts just need to be run again)."""
    _State.failed.clear()
    _State.losses.clear()
    _State.told_no_outputs = False


def skip_outputs() -> bool:
    """True if no plots nor summaries must be made because some row failed. It is told the first time."""
    if not _State.failed:
        return False
    if not _State.told_no_outputs:
        _State.told_no_outputs = True
        enb.logger.warn(f"No plots and no summaries are made from now on: {len(_State.failed)} row(s) failed, so "
                        "their data would be incomplete. The tables are still computed; the failed rows are listed "
                        "at the end.")
    return True


def collect(futures: Sequence) -> list:
    """The results of completed row futures, with the exception raised in the place of the result of those that
    raised one: RowLost if what was lost is the machine or process computing the row."""
    try:
        return enb.parallel.get(futures)
    except Exception:  # pylint: disable=broad-except
        results = []
        for future in futures:
            try:
                results += enb.parallel.get([future])
            except Exception as ex:  # pylint: disable=broad-except
                if enb.parallel.is_lost_error(ex):
                    ex = RowLost(reason_of(ex))
                results.append(ex)
        return results


def reason_of(error: BaseException) -> str:
    """One line that tells why a row failed."""
    column = getattr(error, "column", None)
    if column is not None and getattr(error, "ex", None) is not None:
        text = f"column {column!r}: {error.ex!r}"
    elif isinstance(error, RowLost):
        text = str(error)
    else:
        text = repr(getattr(error, "cause", None) or error)  # ray wraps what the function raised
    text = " ".join(text.split())
    return text if len(text) <= MAX_REASON_LENGTH else text[:MAX_REASON_LENGTH - 3] + "..."


def record_failures(table: Table, failures: Sequence[tuple[str, object, BaseException]], total: int) -> None:
    """Note the failed rows (loc, index, exception) of a computation of `total` rows of the table, and tell so."""
    logged = 0
    for loc, index, error in failures:
        note_failure(table, loc, index, reason_of(error))
        # Those of column functions were logged where they happened (see Table.compute_one_row)
        if not isinstance(error, (enb.tables.ColumnFailedError, RowLost)) and logged < MAX_LOGGED_TRACEBACKS:
            logged += 1
            enb.logger.error(f"Error computing the row {index!r} of {type(table).__name__}:\n"
                             + "".join(traceback.format_exception(type(error), error, error.__traceback__)).strip())
    enb.logger.error(f"{len(failures)} of {total} rows of {type(table).__name__} failed; the others are computed "
                     "and saved.")


def summary_lines() -> list[str]:
    """The list of the failed rows, as told when the script ends."""
    rows = failed_rows()
    lines = [f"{len(rows)} row(s) failed. No plots, summaries nor report tables were made after the first failure; run again to "
             "compute only these rows:"]
    lines += [f"  {row.table} {row.index!r}: {row.reason}" for row in rows[:MAX_LISTED_ROWS]]
    if len(rows) > MAX_LISTED_ROWS:
        lines.append(f"  ... and {len(rows) - MAX_LISTED_ROWS} more.")
    return lines


def at_exit() -> None:
    """When the script ends: if some row failed, list them and make the exit status a failure, so that nothing that
    needs the complete data is run afterwards (e.g., the next stage of `enb run`). Not in interactive sessions nor
    test runners."""
    if not _State.failed or hasattr(sys, "ps1") or sys.flags.interactive or "ipykernel" in sys.modules \
            or enb._stages._is_test_runner():  # pylint: disable=protected-access
        return
    try:
        enb.logger.error("\n".join(summary_lines()))
    finally:
        for stream in (sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__):
            try:
                stream.flush()
            except Exception:  # pylint: disable=broad-except
                pass
        os._exit(1)  # an exit handler cannot change the status otherwise
