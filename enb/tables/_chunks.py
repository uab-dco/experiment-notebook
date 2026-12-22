#!/usr/bin/env python3
"""Private: how the rows of a get_df call are split in chunks, and saved while they are computed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import contextlib
import os
import collections
import socket
import time
import enb
from enb.config import options

if TYPE_CHECKING:
    from contextlib import AbstractContextManager
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from typing import Literal
    from enb._console.reporting import Status, TableProgress


#: Maximum number of rows of a chunk when the chunk size is adaptive (see :class:`AdaptiveChunker`).
MAX_ADAPTIVE_CHUNK_SIZE = 2 ** 17

_chunk_size_deprecation_warned = False
#: Rows per worker that a chunk has at least (see AdaptiveChunker)
CHUNK_ROUNDS = 20
#: Seconds that a chunk takes at least. Rows are stored every `save_period` seconds while a chunk is computed, so the length
#: of a chunk is not what limits what a stopped run loses; the workers that finish their last row of a chunk wait for the
#: others, so chunks are long (the table is deployed continuously, as far as the rows allow): only the rows that fit in
#: MAX_ADAPTIVE_CHUNK_SIZE, or that the head can keep their results of, limit them
CHUNK_SECONDS = 24 * 3600.0
#: Rows of the first chunk of a computation: the rows are given to the workers as they free up, and stored every `save_period`
#: seconds, so that, unless there are more than MAX_ADAPTIVE_CHUNK_SIZE, there is a single chunk and the workers do not wait
#: for each other at its end (None: a probe of CHUNK_ROUNDS rows per worker, then the chunks follow the rate of rows)
CONTINUOUS_FIRST_ROWS = 2 ** 17


def _progress_activity(progress_tracker: TableProgress | Literal[False] | None, status: Status,
                       detail: str) -> AbstractContextManager:
    """The context of an activity of `progress_tracker` (see :meth:`enb._console.reporting.TableProgress.activity`), which may
    be None or False if progress is not reported."""
    return progress_tracker.activity(status, detail) if progress_tracker else contextlib.nullcontext()


def note_cohort(tracker: object, method: str, entries: Iterable) -> None:
    """Call the `method` ("add_cohort_done" or "set_cohort_rows") of the progress `tracker` with `entries`, unless the
    tracker is not a TableProgress that has it (e.g., one that a table or a test replaces)."""
    function = getattr(tracker, method, None)
    if function is not None:
        function(entries)


class _FinishedRowSaver:
    """While the rows of a chunk are computed, stores every `period` seconds the ones that finished, so that a run
    that is stopped or killed loses at most the rows being computed and those that finished in the last period,
    however long the chunk takes."""

    def __init__(self, period: float, store_results: Callable[[list], object],
                 clock: Callable[[], float] = time.monotonic) -> None:
        """
        :param period: seconds between two stores
        :param store_results: function that stores a list of row results
        :param clock: function returning the current time in seconds (monotonic)
        """
        self.period = period
        self.store_results = store_results
        self.clock = clock
        self.last_store = clock()
        self._seen = {}  # id -> future: kept, so that no other one gets the same id
        self.waiting = []  # completed futures whose results are not stored yet

    def add(self, completed: Iterable) -> None:
        """Take note of completed futures (those already given are ignored) and store the waiting results if `period`
        seconds passed since the last time."""
        for future in completed:
            if id(future) not in self._seen:
                self._seen[id(future)] = future
                self.waiting.append(future)
        if self.waiting and self.clock() - self.last_store >= self.period:
            self.flush()

    def flush(self) -> None:
        """Store the waiting results now (e.g., because the computation is being interrupted: what finished is not lost)."""
        if not self.waiting:
            return
        results = enb.tables._failures.collect(self.waiting)
        self.waiting = []
        # Failed rows are reported when all the rows of the chunk are done
        self.store_results([r for r in results if not isinstance(r, Exception)])
        self.last_store = self.clock()


class _FailureReporter:
    """While the rows of a chunk are computed, writes to the log, as soon as a row fails, why (the first ones of each machine,
    and then when its failures reach 10, 100, 1000...), so that a machine whose rows fail does not go unnoticed until the
    chunk ends. The failed rows themselves are listed when the table is done (see :mod:`enb.tables._failures`)."""

    #: Failures of each machine that are written one by one
    FIRST = 3

    def __init__(self, table_name: str = "") -> None:
        self.table_name = table_name
        self.failures = collections.Counter()  # machine name -> failed rows so far

    def add(self, completed: Iterable) -> int:
        """Take note of completed futures (those already given are ignored). Return how many of them failed."""
        new = [future for future in completed if not getattr(future, "_enb_failure_seen", False)]
        if not new:
            return 0
        failed = 0
        for future in new:  # marked, not remembered: this object goes in closures that are sent to the workers
            with contextlib.suppress(AttributeError):
                future._enb_failure_seen = True
        for result in enb.tables._failures.collect(new):
            if not isinstance(result, BaseException) or isinstance(result, enb.tables._failures.RowLost):
                continue  # not failed, or lost (which is told when it is started again)
            node, _ = enb.tables._ram_budget.row_origin(result)
            machine = node[2] if node else socket.gethostname()
            failed += 1
            self.failures[machine] += 1
            count = self.failures[machine]
            if count <= self.FIRST or (count >= 10 and count == 10 ** len(str(count)) // 10):
                enb.logger.warn(f"A row of {self.table_name or 'the table'} failed in {machine} "
                                f"({count} failed there so far): {enb.tables._failures.reason_of(result)}")
        return failed


_failure_reporters = {}  # id of the table -> reporter (not an attribute of the table, which is sent to the workers)


def forget_failure_reporter(table: object) -> None:
    """Called when a get_df starts: its failures are counted from zero."""
    _failure_reporters.pop(id(table), None)


def failure_reporter_of(table: object) -> _FailureReporter:
    """The reporter of the failures of the whole get_df of the table (all its chunks)."""
    reporter = _failure_reporters.get(id(table))
    if reporter is None:
        reporter = _failure_reporters[id(table)] = _FailureReporter(type(table).__name__)
    return reporter


def make_rows_finished(done_hook: object, failure_reporter: _FailureReporter, counter: object, saver: object,
                       progress_tracker: object):
    """Return the function that is called with the completed futures of the rows: it counts and, now and then, stores
    them, and logs why the failed ones failed."""
    def rows_finished(completed: list) -> None:
        done_hook.add(completed)
        failed = failure_reporter.add(completed)
        if failed and progress_tracker:
            progress_tracker.failed_rows_seen = getattr(progress_tracker, "failed_rows_seen", 0) + failed
        if counter:
            counter.add(completed)
        if saver:
            saver.add(completed)
    return rows_finished


class _NodeRowCounter:
    """While the rows of a chunk are computed, tells the progress which node computed each of the finished ones."""

    def __init__(self, progress_tracker: TableProgress, entries: dict | None = None, index_column: str | None = None) -> None:
        """
        :param entries: loc of each row -> its dataset entry, to tell the progress which of them are done (see
          :meth:`enb.tables.TableProgress.add_cohort_done`), or None
        :param index_column: the column of the result of a row that has its loc
        """
        self.progress_tracker = progress_tracker
        self.entries, self.index_column = entries, index_column
        self._seen = {}  # id -> future: kept, so that no other one gets the same id

    def add(self, completed: Iterable) -> None:
        """Take note of completed futures (those already given are ignored)."""
        new = [future for future in completed if id(future) not in self._seen]
        if not new:
            return
        self._seen.update((id(future), future) for future in new)
        # Failures are reported when all the rows of the chunk are done. The node of a row that raised is not known
        for result in enb.tables._failures.collect(new):
            if isinstance(result, BaseException) and not isinstance(result, enb.tables.ColumnFailedError):
                continue  # lost, or raised
            node, seconds = enb.tables._ram_budget.row_origin(result)
            self.progress_tracker.add_computed_row(node, seconds, failed=isinstance(result, BaseException))
            if self.entries and not isinstance(result, BaseException):
                note_cohort(self.progress_tracker, "add_cohort_done", [self.entries.get(result[self.index_column])])


class AdaptiveChunker:
    """Decide how many rows each chunk of a get_df call has, so that each chunk (computation plus saving
    its results) takes about `save_period` seconds. A chunk is the unit of task computation and checkpointing.

    Usage: for each chunk, call :meth:`next_chunk_size`, process that many rows, and call
    :meth:`chunk_done` with the number of rows actually processed.

    - The first chunk has `first_rows` rows (all of them, if there are not more than MAX_ADAPTIVE_CHUNK_SIZE: the table is a
      single chunk and the workers never wait for each other), or else it is a probe of max(CHUNK_ROUNDS * workers, 16) rows.
    - After each chunk, the rate (rows per second over the whole wall time of the chunk, including its
      checkpoint) is averaged with an exponential moving average (alpha 0.5), and the next size is
      round(rate * save_period), clamped to [CHUNK_ROUNDS * workers, MAX_ADAPTIVE_CHUNK_SIZE]. Finished rows are
      stored every `save_period` seconds within a chunk, so the size is not what limits what is lost, but the workers
      that finish their last row of a chunk wait for the others: with at least CHUNK_ROUNDS rows per worker, that
      wait is a small fraction of the chunk.
    - A chunk is never more than 4 times larger than the previous one (a lucky fast chunk cannot create
      a huge one), but it can shrink freely. Chunks that take no time (e.g., rows that are already
      stored) make the size grow by 4 at each step up to the maximum.
    """

    probe_min_rows = 16
    growth_limit = 4
    smoothing_alpha = 0.5

    def __init__(self, save_period: float, workers: int, clock: Callable[[], float] = time.monotonic,
                 first_rows: int | None = None) -> None:
        """
        :param save_period: target seconds per chunk
        :param workers: number of parallel workers
        :param clock: function returning the current time in seconds (monotonic)
        :param first_rows: rows of the first chunk, or None for a probe of max(CHUNK_ROUNDS * workers, 16)
        """
        if save_period <= 0:
            raise ValueError(f"save_period must be positive, not {save_period}")
        self.save_period = float(save_period)
        self.workers = max(1, int(workers))
        self.clock = clock
        self.min_chunk = CHUNK_ROUNDS * self.workers
        self.first_rows = first_rows
        self.max_chunk = MAX_ADAPTIVE_CHUNK_SIZE
        self.rate = None  # smoothed rows per second
        self.last_size = None
        self._start = None

    def next_chunk_size(self) -> int:
        """Return the number of rows of the next chunk and start timing it."""
        if self.last_size is None:
            size = self.first_rows or max(self.min_chunk, self.probe_min_rows)
        else:
            if self.rate is None:
                target = self.last_size * self.growth_limit
            else:
                target = round(self.rate * self.save_period)
            size = min(max(self.min_chunk, min(target, self.max_chunk)), self.last_size * self.growth_limit)
        size = min(size, self.max_chunk)
        self.last_size = size
        self._start = self.clock()
        return size

    def chunk_done(self, rows: int) -> None:
        """Report that the chunk started by the last call to next_chunk_size, now with `rows` rows
        processed and saved, is complete."""
        elapsed = self.clock() - self._start
        if rows <= 0 or elapsed <= 0:
            return
        rate = rows / elapsed
        self.rate = rate if self.rate is None \
            else self.smoothing_alpha * rate + (1 - self.smoothing_alpha) * self.rate


def get_default_workers() -> int:
    """Number of parallel workers assumed by the adaptive chunk size."""
    return enb.parallel._ray.cluster_cpu_count() or options.cpu_limit or os.cpu_count() or 1


def resolve_chunking(chunk_size: int | None, warn: bool = True) -> tuple[int | None, bool]:
    """Decide how the rows of a get_df call are split in chunks.

    :param chunk_size: the chunk_size argument of get_df. Positive: fixed number of rows. Negative: a single
      chunk (unless options.chunk_size is set). None: options.chunk_size, if not None, or else adaptive.
    :param warn: if True and a fixed chunk size is going to be used because the user requested it, log
      once per process that chunk_size is deprecated.
    :return: (fixed_size, adaptive): fixed_size is a positive integer or None for a single chunk;
      adaptive is True if the chunk size is adaptive (and then fixed_size is None).
    """
    global _chunk_size_deprecation_warned  # pylint: disable=global-statement
    negative = chunk_size is not None and chunk_size < 0
    if negative:
        chunk_size = None
    requested = chunk_size if chunk_size is not None else options.chunk_size
    if requested is not None:
        if requested <= 0:
            raise SyntaxError(f"Invalid chunk_size {requested}. Re-run with -h for syntax help.")
        if warn and not negative and not _chunk_size_deprecation_warned:
            _chunk_size_deprecation_warned = True
            enb.logger.warn(
                "chunk_size is deprecated: enb now saves every `save_period` seconds "
                f"(currently {options.save_period} s); chunk_size still overrides it.")
        return requested, False
    if negative:
        return None, False
    return None, True


def iter_chunks(items: Sequence, fixed_size: int | None, adaptive: bool,
                adaptive_chunker: AdaptiveChunker | None = None) -> Iterator[Sequence]:
    """Yield consecutive slices (chunks) of items, preserving their order. The chunk size is fixed_size
    (or all items if None) unless adaptive is True, in which case an AdaptiveChunker decides it. In the
    adaptive case, the time spent by the caller between receiving a chunk and asking for the next one
    is the chunk's time. Nothing is yielded for an empty `items`."""
    if not adaptive:
        size = fixed_size if fixed_size is not None else max(1, len(items))
        for start in range(0, len(items), size):
            yield items[start:start + size]
        return
    chunker = adaptive_chunker if adaptive_chunker is not None else AdaptiveChunker(
        save_period=max(options.save_period, CHUNK_SECONDS), workers=get_default_workers(),
        first_rows=CONTINUOUS_FIRST_ROWS)
    position = 0
    while position < len(items):
        chunk = items[position:position + chunker.next_chunk_size()]
        position += len(chunk)
        yield chunk
        chunker.chunk_done(len(chunk))
