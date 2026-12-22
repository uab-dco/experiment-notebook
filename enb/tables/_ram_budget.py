#!/usr/bin/env python3
"""RAM-aware dispatching of table rows, to run as many rows at once as the memory allows without running out of it.

Every row that is computed in a worker measures the RAM it needed: the peak of the memory of the worker and of the
programs it runs (e.g., a codec), above what the worker already held when it got the row. The main process learns from
the rows that finish how much RAM a row needs (a fixed part plus a part proportional to the size of its input, for each
kind of row, see :class:`MemoryModel` and :meth:`enb.tables.Table.row_ram_key`), and starts rows, in the given order
(which keeps rows that share input files together, so that the page cache stays fresh), only while the RAM in use plus
what the new row is expected to need stays within `ram_fraction` of the RAM (see :func:`dispatch_within_budget`).
Rows rarely need their peak all at the same time, so, if there is free swap to absorb the times they do, less than the
sum of their peaks is planned for them (see :func:`_unshared_ram`).
A row is always started if no other row is running, so the computation always progresses. Rows are weighed with at
least their input size times `min_ram_scale`.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/06"

from typing import TYPE_CHECKING
import bisect
import collections
import math
import os
import sys
import threading
import time

from enb import _platform
from enb._console.reporting import Status

import enb
import enb.parallel
from enb.config import options

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable, Sequence
    from typing import Any, TypeVar
    from enb.parallel import FallbackFuture
    T = TypeVar("T")



def _read_int(path: str) -> int | None:
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read().strip()
        return None if text == "max" else int(text)
    except (OSError, ValueError):
        return None


def available_ram_bytes() -> int:
    """Return the RAM (in bytes) that can be used right now by new processes: the available memory
    reported by the OS, further limited by the cgroup (v2) memory limit of this process, if any."""
    import psutil  # pylint: disable=import-outside-toplevel
    available = psutil.virtual_memory().available
    try:
        with open("/proc/self/cgroup") as f:
            cgroup_path = [l.strip().split("::", 1)[1] for l in f if l.startswith("0::")][0]
        cgroup_dir = os.path.join("/sys/fs/cgroup", cgroup_path.lstrip("/"))
        limit = _read_int(os.path.join(cgroup_dir, "memory.max"))
        current = _read_int(os.path.join(cgroup_dir, "memory.current"))
        if limit is not None and current is not None:
            # Page cache is reclaimable: do not count it as used
            reclaimable = 0
            try:
                with open(os.path.join(cgroup_dir, "memory.stat"), encoding="utf-8") as f:
                    stat = dict(l.split() for l in f)
                reclaimable = int(stat.get("inactive_file", 0)) + int(stat.get("active_file", 0))
            except (OSError, ValueError):
                pass
            available = min(available, max(0, limit - (current - reclaimable)))
    except (OSError, IndexError):
        pass
    return available


_deprecation_issued = [False]
ray_note_issued = [False]


parse_memory_limit = enb._misc.parse_memory_limit


class Tuning:
    """How the rows are dispatched according to the memory of the machines, which is not part of the interface: what the
    user controls are the memory limit and the CPU limit (the `memory_limit` and `cpu_limit` options, columns of the cluster
    CSV, and the F5 and F6 editors of the live screen), and these values are chosen so that the memory limit is reached
    without the user having to know about them. They are attributes so that tests can change them."""
    #: Hold rows back, with ray, in the node where they run while its memory is low (see enb.tables._ram_gate)
    ram_gate = True
    #: The fraction of the RAM that stays available, if it is not what the memory limit leaves free (None)
    ram_gate_floor = None
    #: Once enough rows of a kind finished, a row is expected to need this percentile of their peaks (100 is the largest): with
    #: less, the memory limit is reached with more rows, and eviction (below) is the safety net for those that need more. The
    #: default is conservative: rows that swap are slower than fewer rows that do not (it was 50 in 2.0.0-dev until 2026-12-19)
    ram_gate_percentile = 90.0
    #: A row is killed, and computed again, if its node is about to run out of RAM (see enb.tables._ram_gate)
    ram_gate_evict = True
    #: The most (from 0 to 1) of the difference between the peak of a row and what rows of its kind use on average that is
    #: left unreserved: the peaks of the rows rarely coincide, so reserving less than the peak keeps more rows running, and
    #: the evictions (above) absorb the peaks that do. Each eviction lowers it for a while (see
    #: `MemoryModel.effective_aggressiveness`), so that the evictions never cost more than the rows that they add. 0 reserves the
    #: whole peak of every row (conservative, the default since 2026-12-19: with 0.6 and many rows that started together, the
    #: peaks coincided, the node swapped and the rows per hour fell to a fifth). The user can change it while the stage runs
    #: (F8 in the live screen, per machine)
    aggressiveness = 0.0
    #: With ray, no row starts in a node that moves data to and from its swap at more than `_ram_gate.SWAP_ACTIVITY_LIMIT` bytes per
    #: second, and the youngest row is killed if that lasts (swapping slows all the rows: rows per hour is what counts). Tests
    #: that need rows to start whatever the machine does turn it off
    swap_stop = True
    #: Lower bound of what a row needs, as a factor of its input, until rows of its kind finish (tables may set their own)
    min_ram_scale = 1.0
    #: The deprecated name of the `min_ram_scale` parameter of the tables, if it was set by the tests
    input_ram_scale = None


tuning = Tuning()


def validate_parameters(ram_fraction: Any = None, min_ram_scale: float | None = None,
                        input_ram_scale: float | None = None, memory_limit: Any = None) -> tuple[float, float]:
    """Return (fraction of the RAM that rows may use, min_ram_scale). The limit is the first that is not None of
    `memory_limit`, `ram_fraction` (its former name), the `ram_fraction` option (also a former name) and the
    `memory_limit` option (90% by default); see :func:`parse_memory_limit`. 0 disables the limit, more than 1 lets the
    swap be used. `min_ram_scale` is 1 for None (see :class:`Tuning`).

    `input_ram_scale` is the deprecated name of `min_ram_scale`: it is used (and a warning is issued, once) if
    min_ram_scale is not given."""
    limit = default_memory_limit() if memory_limit is None and ram_fraction is None else \
        parse_memory_limit(memory_limit if memory_limit is not None else ram_fraction,
                           name="memory_limit" if memory_limit is not None else "ram_fraction")
    deprecated = input_ram_scale if input_ram_scale is not None else tuning.input_ram_scale
    if deprecated is not None and not _deprecation_issued[0]:
        _deprecation_issued[0] = True
        enb.logger.warn("input_ram_scale is deprecated: it was renamed min_ram_scale, and it is only a lower bound "
                        "of the scale: enb raises it by itself if the rows use more RAM than that.")
    if min_ram_scale is None:
        min_ram_scale = deprecated if deprecated is not None else tuning.min_ram_scale
    elif input_ram_scale is not None and float(input_ram_scale) != float(min_ram_scale):
        raise ValueError(f"min_ram_scale={min_ram_scale} and its deprecated name input_ram_scale={input_ram_scale} "
                         "were both given with different values: use only min_ram_scale.")
    min_ram_scale = float(min_ram_scale)
    if min_ram_scale < 0:
        raise ValueError(f"Invalid min_ram_scale {min_ram_scale}: it cannot be negative.")
    return limit, min_ram_scale


def default_memory_limit() -> float:
    """The memory limit of the options as a fraction of the RAM of this machine: the `memory_limit` option, or the
    `ram_fraction` option (its former name) if that is set."""
    if options.ram_fraction is not None:
        return parse_memory_limit(options.ram_fraction, name="ram_fraction")
    return parse_memory_limit(options.memory_limit)


#: Rows whose input is at least this big are assumed to need several times their input before anything is measured
BIG_ROW_BYTES = 64 * 2 ** 20
#: RAM assumed for a big row, as a factor of its input size, before any row of its kind finished
UNMEASURED_BIG_ROW_SCALE = 4.0
#: RAM per extra input byte assumed beyond the largest measured input, while only one input size was measured
EXTRAPOLATION_SCALE = 2.0
#: Margin applied to the estimates made from measurements
ESTIMATE_MARGIN = 1.1
#: With a percentile below 100 (see `MemoryModel.estimate`), the footprints of a size class are only used from this many
#: finished rows on (with fewer, the largest is used) and the last SAMPLES_KEPT of them are kept
MIN_PERCENTILE_SAMPLES = 10
#: After a row of a kind and input size was evicted for lack of memory (see `MemoryModel.bump`), rows like it are expected
#: to need at least what it had needed until this many rows of them finished
BUMP_ROWS = 20
SAMPLES_KEPT = 400
#: Rows of a kind and size not measured yet that may run at once at first; the number doubles every RAMP_SECONDS
PROBING_ROWS = 2
RAMP_SECONDS = 30.0
#: Rows that may wait in the queue of the pool, as a factor of its workers (at least MIN_QUEUED_ROWS), when the
#: rows use memory. There is no such limit for rows too quick or small for their memory to be measured, except while
#: the user can change the limits: see QUEUE_SECONDS
QUEUED_ROWS_PER_WORKER = 0.25
MIN_QUEUED_ROWS = 2
#: While the user can change the limits, the queue of those rows is as long as what finished in this time, so that a
#: lower CPU limit applies soon (a row given to the pool cannot be taken back)
QUEUE_SECONDS = 0.5
#: Fraction of the memory limit of the cgroup (e.g., of the container) that the rows may fill at most
CGROUP_TARGET_FRACTION = 0.97
#: A row is not started if it would leave less than this fraction of the RAM of the machine available
HOST_FLOOR_FRACTION = 0.03
#: Seconds between two reports of the dispatcher (see `on_calibration`)
REPORT_PERIOD = 0.5
#: Seconds during which a reading of the memory in use is reused
METER_CACHE_SECONDS = 0.2
#: Seconds between two samples of the memory of a row in its worker, and the age a row needs to be sampled
SAMPLE_PERIOD = 0.5
SAMPLE_AFTER_SECONDS = 0.2
#: Attribute of the result of a row with the RAM it needed, in bytes above what its worker held when it got the row
FOOTPRINT_ATTRIBUTE = "enb_ram_footprint"
#: Attribute with the RAM that the row used on average while it ran, in the same terms (at most the footprint)
TYPICAL_ATTRIBUTE = "enb_ram_typical"
#: Attribute with how much more (or less, if negative) the worker holds after the row than when it got it
RETAINED_ATTRIBUTE = "enb_ram_retained"
#: Attribute that is True for the first row of a worker, whose footprint includes what the worker keeps from then on
FIRST_ROW_ATTRIBUTE = "enb_ram_first_row"
#: Samples of a row needed to know what it uses on average; with fewer, it is taken to need its peak all the time
MIN_TYPICAL_SAMPLES = 6
#: Weight of each new row in the average of the ratio of typical to peak RAM of its kind and size
TYPICAL_RATIO_WEIGHT = 0.1
#: Standard deviations kept above the typical RAM of the running rows, taking the part of each one above its typical
#: use (up to its peak) as its deviation, and the rows as independent
PEAKS_MARGIN = 2.0
#: Seconds after which the effect of an eviction on the gate (see `MemoryModel.effective_aggressiveness`) is half gone
KILL_HALF_LIFE_SECONDS = 600.0
#: Evictions older than this are forgotten
KILL_WINDOW_SECONDS = 4 * 3600.0
#: Fraction of the free swap that may be needed if all the running rows reach their peaks at once
SWAP_HEADROOM_FRACTION = 0.5


# ---------------------------------------------------------------------------------------------------------------------
# In the workers: how much RAM each row needs


def _process_memory(pid: int) -> int:
    """Memory of one process in bytes, in RAM and swapped out: its proportional set size (shared pages, e.g., those
    that forked workers share with their parent, are divided among the processes that share them, so that adding
    processes up is right) in both places, or its resident size if that cannot be read. 0 if the process is gone."""
    try:
        total = None
        with open(f"/proc/{pid}/smaps_rollup") as smaps:
            for line in smaps:
                if line.startswith(("Pss:", "SwapPss:")):
                    total = (total or 0) + int(line.split()[1]) * 1024
        if total is not None:
            return total
    except (OSError, ValueError, IndexError):
        pass
    try:
        import psutil  # pylint: disable=import-outside-toplevel
        return psutil.Process(pid).memory_info().rss
    except Exception:  # pylint: disable=broad-except
        return 0


def _child_pids(pid: int) -> list[int]:
    """The pids of the children of a process (cheap on Linux: the whole process table is not read)."""
    try:
        children = []
        for task in os.listdir(f"/proc/{pid}/task"):
            with open(f"/proc/{pid}/task/{task}/children") as children_file:
                children.extend(int(child) for child in children_file.read().split())
        return children
    except (OSError, ValueError):
        try:
            import psutil  # pylint: disable=import-outside-toplevel
            return [child.pid for child in psutil.Process(pid).children()]
        except Exception:  # pylint: disable=broad-except
            return []


def process_tree_memory(pid: int) -> int:
    """Memory in bytes of a process and all its descendants, e.g., a worker and the programs it runs."""
    total, pending = 0, [pid]
    while pending:
        current = pending.pop()
        total += _process_memory(current)
        pending.extend(_child_pids(current))
    return total


class _RowMemorySampler:
    """In a worker, samples from a thread the memory of the worker and its descendants while a row is computed, to
    know the peak that each row needs. Rows shorter than SAMPLE_AFTER_SECONDS are not sampled (starting and ending a
    row costs nothing then)."""

    def __init__(self) -> None:
        self.pid = os.getpid()
        self.idle = None  # memory of the worker and its descendants between rows, when last measured
        self.first = True  # no row of this worker has been sampled yet
        self.started = None
        self.peak = None
        self.total = 0  # sum and number of the samples taken while the current row runs
        self.samples = 0
        self.on_sample = None  # told the peak of the current row above the memory of the idle worker
        self._lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True, name="enb-row-memory").start()

    def _run(self) -> None:
        while True:
            time.sleep(SAMPLE_PERIOD)
            started = self.started
            if started is not None and time.time() - started >= SAMPLE_AFTER_SECONDS:
                self._sample(started, periodic=True)

    def _sample(self, started: float, periodic: bool = False) -> int:
        size = process_tree_memory(self.pid)
        on_sample, needed = None, 0
        with self._lock:
            if self.started == started:
                self.peak = max(self.peak or 0, size)
                if periodic:
                    self.total += size
                    self.samples += 1
                    on_sample, needed = self.on_sample, max(0, self.peak - self.idle)
        if on_sample is not None:
            on_sample(needed)
        return size

    def row_started(self, on_sample: Callable[[float], object] | None = None) -> None:
        """Call right before computing a row. `on_sample`, if given, is called from the sampling thread with the RAM
        that the row has needed so far."""
        if self.idle is None:
            self.idle = process_tree_memory(self.pid)
        with self._lock:
            self.peak, self.total, self.samples = None, 0, 0
            self.on_sample = on_sample
            self.started = time.time()

    def row_finished(self, release: Callable[[], bool] | None = None) -> dict[str, float]:
        """Call right after computing a row, when what it does not keep is already unused. `release` is a function
        that returns free memory to the operating system, True if it did. Return a dict with the attributes of the
        row: the RAM it needed in bytes (FOOTPRINT_ATTRIBUTE: the peak above what the worker held before it, or 0 if
        the row was too short to be sampled) and, for sampled rows, TYPICAL_ATTRIBUTE, RETAINED_ATTRIBUTE and
        FIRST_ROW_ATTRIBUTE."""
        started = self.started
        end = None
        if started is not None and time.time() - started >= SAMPLE_AFTER_SECONDS:
            end = self._sample(started)
        with self._lock:
            peak, self.started = self.peak, None
            total, samples = self.total, self.samples
        released = release() if release is not None else False
        if peak is None:
            return {FOOTPRINT_ATTRIBUTE: 0}
        if released or end is None:
            end = process_tree_memory(self.pid)
        before, self.idle = self.idle, end
        first, self.first = self.first, False
        footprint = max(0, peak - before)
        typical = footprint if samples < MIN_TYPICAL_SAMPLES else min(footprint, max(0, total / samples - before))
        return {FOOTPRINT_ATTRIBUTE: footprint, TYPICAL_ATTRIBUTE: typical, RETAINED_ATTRIBUTE: end - before,
                FIRST_ROW_ATTRIBUTE: first}


#: Attribute of the sys module with the sampler of this process. It is not kept in a global of this module: unpickling
#: with dill (e.g., the table of a row) may replace those (see enb.tables._row_context), and what the sampler knows is needed
SAMPLER_ATTRIBUTE = "_enb_row_memory_sampler"


#: Attribute of the result of a row (in its attrs, or of the exception returned for a failed row) with (node, seconds):
#: the node where it was computed (see :func:`enb.parallel._ray.worker_node`) and how long that took
ORIGIN_ATTRIBUTE = "enb_row_origin"


def row_origin(result: object) -> tuple[tuple[str, str, str] | None, float | None]:
    """Return (node, seconds) of the result of a row (see `run_measured`): the node of a ray cluster where it was
    computed (None for this machine), and the seconds it took (None if not known)."""
    attributes = result.__dict__ if isinstance(result, BaseException) else getattr(result, "attrs", {})
    return attributes.get(ORIGIN_ATTRIBUTE, (None, None))


def run_measured(compute: Callable[[], T], on_memory: Callable[[float], object] | None = None) -> T:
    """Return `compute()`, the result of a row, with the node that computed it and the time it took (see `row_origin`),
    and the RAM that computing it needed in its attributes (see
    `_RowMemorySampler.row_finished`), which are read by `dispatch_within_budget`. What the row needs and does not
    keep, e.g., its own copy of the table, should be created within `compute`. After the row, the memory that the
    worker freed is returned to the operating system (see :func:`enb._misc.release_free_memory`). `on_memory` is
    called now and then with the RAM needed so far (see `_RowMemorySampler.row_started`)."""
    sampler = sys.__dict__.get(SAMPLER_ATTRIBUTE)
    if sampler is None or sampler.pid != os.getpid():
        sampler = sys.__dict__[SAMPLER_ATTRIBUTE] = _RowMemorySampler()
    sampler.row_started(on_memory)
    enb.tables._live.row_started()  # what the row reports with enb.tables.report is shown in the box of the table
    started = time.perf_counter()
    try:
        result = compute()
    finally:
        seconds = time.perf_counter() - started
        enb.tables._live.row_finished()
        measured = sampler.row_finished(release=enb._misc.release_free_memory)
    origin = {ORIGIN_ATTRIBUTE: (enb.parallel._ray.worker_node(), seconds)}
    if isinstance(result, BaseException):
        result.__dict__.update(origin)
    else:
        attributes = getattr(result, "attrs", None)
        if isinstance(attributes, dict):
            attributes.update(measured)
            attributes.update(origin)
    return result


def result_footprint(future: FallbackFuture) -> float | None:
    """The RAM that the row of a completed future needed (see `run_measured`), or None if unknown."""
    try:
        return future.get().attrs.get(FOOTPRINT_ATTRIBUTE)
    except Exception:  # pylint: disable=broad-except
        return None  # e.g., the row failed: the error is raised when its result is collected


def result_details(future: FallbackFuture) -> tuple[float | None, float, bool]:
    """Return (typical, retained, first) of the row of a completed future (see `run_measured`): the RAM it used on
    average (None if unknown), how much more its worker holds after it, and whether it was the first of its worker."""
    try:
        attributes = future.get().attrs
        return (attributes.get(TYPICAL_ATTRIBUTE), attributes.get(RETAINED_ATTRIBUTE, 0),
                attributes.get(FIRST_ROW_ATTRIBUTE, False))
    except Exception:  # pylint: disable=broad-except
        return None, 0, False


# ---------------------------------------------------------------------------------------------------------------------
# In the main process: estimates and dispatch


class MemoryModel:
    """Estimates the RAM that a row needs from the rows that finished: roughly a fixed amount plus a part proportional
    to the size of its input, learned separately for each key (kind of row, e.g., the task of an experiment)."""

    def __init__(self) -> None:
        #: key -> {power-of-two size class: (largest input size, largest footprint)}
        self.keys = {}
        self.finished = {}  # key -> number of rows of that key that were observed
        self._fits = {}  # key -> what `_fit` computes, until a new measurement of that key
        self._first_rows = set()  # (key, size class) only measured by first rows of workers
        self._typical_ratios = {}  # (key, size class) -> average ratio of typical to peak RAM of its rows
        #: key -> {size class: the footprints of the rows that finished (the last SAMPLES_KEPT), for the percentiles}
        self.samples = {}
        #: key -> {size class: [bytes, rows left]}: what rows were seen to need when one was evicted (see `bump`)
        self.bumps = {}
        #: Times (seconds since the epoch) of the rows that were evicted lately (see `bump`)
        self.kills = []

    @staticmethod
    def _size_class(size: float) -> int:
        return int(math.log2(size)) if size >= 1 else -1

    def observe(self, key: Hashable, size: float, footprint: float, typical: float | None = None,
                first: bool = False) -> bool:
        """Record that a row of the given key and input size needed `footprint` bytes, and `typical` on average while
        it ran (None if unknown). `first` is True for the first row of a worker: its footprint includes what the
        worker keeps from then on, so it only counts while no other row of its kind and size needed memory.
        Return True if that changed how much RAM rows are known to need."""
        size_class = self._size_class(size)
        self.finished[key] = self.finished.get(key, 0) + 1
        bump = self.bumps.get(key, {}).get(size_class)
        if bump is not None:  # the rows after an eviction are expected to need that much, for a while
            bump[1] -= 1
            if bump[1] <= 0:
                del self.bumps[key][size_class]
        if footprint > 0 and not first:  # the first row of a worker includes what the worker keeps afterwards
            kept = self.samples.setdefault(key, {}).setdefault(size_class, [])
            kept.append(footprint)
            del kept[:-SAMPLES_KEPT]
            self._fits.clear()
        classes = self.keys.setdefault(key, {})
        previous = classes.get(size_class)
        if typical is not None and footprint > 0:
            ratio = self._typical_ratios.get((key, size_class), 1.0)
            self._typical_ratios[key, size_class] = \
                ratio + TYPICAL_RATIO_WEIGHT * (min(1.0, typical / footprint) - ratio)
        replaced = None
        if previous is None or (first and previous[1] == 0):
            if first:
                self._first_rows.add((key, size_class))
        elif (key, size_class) in self._first_rows:
            if not first and footprint > 0:
                self._first_rows.discard((key, size_class))
                replaced, previous = previous, None
        elif first:
            footprint = 0
        new = (size, footprint) if previous is None else (max(previous[0], size), max(previous[1], footprint))
        if replaced is not None:
            new = (max(replaced[0], size), footprint)
        if new != previous:
            classes[size_class] = new
            self._fits.clear()
        if replaced is not None:
            return new[1] != replaced[1]
        return previous is None or new[1] != previous[1]

    def bump(self, key: Hashable, size: float, footprint: float, rows: int = BUMP_ROWS) -> None:
        """A row of this kind and input size was evicted (killed) when it had needed `footprint` bytes: the next `rows`
        rows of the size class that finish are expected to need at least that (see `estimate`), whatever the
        percentile that is used, and then what they teach."""
        size_class = self._size_class(size)
        previous = self.bumps.setdefault(key, {}).get(size_class)
        self.bumps[key][size_class] = [max(footprint, previous[0] if previous else 0), rows]
        self.kills = [t for t in self.kills if time.time() - t < KILL_WINDOW_SECONDS] + [time.time()]

    def effective_aggressiveness(self, aggressiveness: float, now: float | None = None) -> float:
        """The `aggressiveness` that the gate uses: it is divided by 1 plus the recent evictions, each one counted for
        less as time passes (half after KILL_HALF_LIFE_SECONDS). What a killed row computed is lost and rows per hour is
        what counts: when evictions are frequent, reserving more RAM per row (fewer rows at once, none killed) is worth
        more than the parallelism that they would add, and when they stop the gate goes back to reserving less."""
        now = time.time() if now is None else now
        recent = sum(0.5 ** (max(0.0, now - t) / KILL_HALF_LIFE_SECONDS) for t in self.kills)
        return max(0.0, min(1.0, aggressiveness)) / (1 + recent)

    def reserved(self, key: Hashable, size: float, peak: float, aggressiveness: float) -> float:
        """The RAM to reserve for a row of this kind and size whose peak is expected to be `peak` bytes: the peak, or
        what rows of its kind use on average (`typical_ratio`) plus the part of the difference that `aggressiveness`
        (from 0, all of it, to 1, none) does not leave unreserved."""
        ratio = self.typical_ratio(key, size)
        return peak * (ratio + (1 - max(0.0, min(1.0, aggressiveness))) * (1 - ratio))

    def bumped(self, key: Hashable, size: float) -> float:
        """What a row of this kind and size is expected to need at least because of the evictions (0 if none): what was
        seen in rows of its size class, in proportion to the input for a bigger one."""
        expected = 0.0
        for size_class, (footprint, _) in self.bumps.get(key, {}).items():
            reference = 2.0 ** size_class if size_class >= 0 else 1.0
            expected = max(expected, footprint if size <= reference * 2 else footprint * size / (reference * 2))
        return expected

    def typical_ratio(self, key: Hashable, size: float) -> float:
        """The RAM that rows of this kind and size use on average, as a fraction of their peak (1 if unknown)."""
        return self._typical_ratios.get((key, self._size_class(size)), 1.0)

    def _percentile_footprint(self, key: Hashable, size_class: int, percentile: float, largest: float) -> float:
        """The footprint that `percentile` percent of the rows of the size class needed at most (linear interpolation),
        or `largest` if the percentile is 100 or too few rows are known."""
        kept = sorted(self.samples.get(key, {}).get(size_class, ()))
        if percentile >= 100 or len(kept) < MIN_PERCENTILE_SAMPLES:
            return largest
        position = (len(kept) - 1) * max(0.0, percentile) / 100
        low = int(position)
        high = min(low + 1, len(kept) - 1)
        return min(largest, kept[low] + (kept[high] - kept[low]) * (position - low))

    def _fit(self, key: Hashable, percentile: float = 100.0
             ) -> tuple[list[float], list[float], tuple[float, float] | None] | None:
        """Return (sizes, largest footprint up to each size, line), where sizes is the sorted list of the largest input of
        each size class and line is (intercept, slope) of a line above every measurement, or None if all the inputs
        measured have similar sizes. Return None if nothing of this key was measured. With a `percentile` below 100,
        "largest footprint" is that percentile of the footprints of the rows of each size class (see
        `_percentile_footprint`)."""
        try:
            return self._fits[key, percentile]
        except KeyError:
            pass
        classes = self.keys.get(key, {})
        points = sorted((size, self._percentile_footprint(key, size_class, percentile, footprint))
                        for size_class, (size, footprint) in classes.items())
        fit = None
        if points:
            sizes = [x for x, _ in points]
            largest_so_far = []
            for _, footprint in points:
                largest_so_far.append(max(footprint, largest_so_far[-1] if largest_so_far else 0))
            line = None
            if len(points) >= 2 and sizes[-1] >= 1.5 * max(sizes[0], 1):
                mean_x = sum(sizes) / len(points)
                mean_y = sum(y for _, y in points) / len(points)
                variance = sum((x - mean_x) ** 2 for x in sizes)
                slope = max(0.0, sum((x - mean_x) * (y - mean_y) for x, y in points) / variance) if variance else 0.0
                line = (max(y - slope * x for x, y in points), slope)
            fit = (sizes, largest_so_far, line)
        self._fits[key, percentile] = fit
        return fit

    def is_measured(self, key: Hashable, size: float) -> bool:
        """True if a row of this kind with an input at least half as big already finished."""
        fit = self._fit(key)
        return fit is not None and fit[0][-1] >= size / 2

    def covers(self, key: Hashable, size: float) -> bool:
        """True if a row of this kind with an input at least as big already finished (1% smaller counts)."""
        fit = self._fit(key)
        return fit is not None and fit[0][-1] * 1.01 >= size

    def estimate(self, key: Hashable, size: float, min_scale: float = 1.0, percentile: float = 100.0) -> float:
        """RAM in bytes that a row of the given key and input size is expected to need, at least `min_scale * size`. By
        default it is the most that finished rows of that size needed; with a `percentile` below 100 it is the footprint
        that that percent of them needed at most (once MIN_PERCENTILE_SAMPLES finished), and then `min_scale` no longer
        applies: it only stands for what is not measured yet."""
        floor = size * min_scale
        if percentile < 100 and len(self.samples.get(key, {}).get(self._size_class(size), ())) >= MIN_PERCENTILE_SAMPLES:
            floor = 0.0  # a typical footprint was asked for and enough rows measured it: what they needed decides
        fit = self._fit(key, percentile)
        if fit is None:
            # Nothing finished: assume the input is expanded, if it is big enough for that to matter
            return max(floor, size * UNMEASURED_BIG_ROW_SCALE if size >= BIG_ROW_BYTES else 0, self.bumped(key, size))
        sizes, largest_so_far, line = fit
        largest_size, largest_footprint = sizes[-1], largest_so_far[-1]
        # What smaller (or equal) inputs needed is needed again
        smaller = bisect.bisect_right(sizes, size * 1.01)
        observed = largest_so_far[smaller - 1] if smaller else 0
        if line is not None:
            expected = line[0] + line[1] * size
            if size > largest_size:
                # A fixed part plus a proportional part cannot grow faster than proportionally
                expected = min(expected, largest_footprint * size / max(largest_size, 1))
        elif size <= 1.25 * largest_size:
            expected = largest_footprint
        else:
            expected = largest_footprint + max(min_scale, EXTRAPOLATION_SCALE) * (size - largest_size)
        return max(floor, ESTIMATE_MARGIN * max(observed, expected), self.bumped(key, size))


class MemoryMeter:
    """The memory of the machine, or of the cgroup (e.g., container) of this process if it has a lower limit."""

    def __init__(self) -> None:
        import psutil  # pylint: disable=import-outside-toplevel
        self._psutil = psutil
        self.host_total = psutil.virtual_memory().total
        self._cgroup_dir, self.cgroup_limit, self.cgroup_swap_limit = None, None, None
        try:
            with open("/proc/self/cgroup") as f:
                path = [l.strip().split("::", 1)[1] for l in f if l.startswith("0::")][0]
            directory = os.path.join("/sys/fs/cgroup", path.lstrip("/"))
            limit = _read_int(os.path.join(directory, "memory.max"))
            if limit is not None and limit < self.host_total:
                self._cgroup_dir, self.cgroup_limit = directory, limit
                self.cgroup_swap_limit = _read_int(os.path.join(directory, "memory.swap.max"))
        except (OSError, IndexError):
            pass
        self._read_at = 0.0
        self._used = 0
        self._host_available = 0
        self._swap_free = 0

    def _read(self) -> None:
        now = time.time()
        if now - self._read_at < METER_CACHE_SECONDS:
            return
        self._read_at = now
        memory = self._psutil.virtual_memory()
        self._host_available = memory.available
        self._swap_free = _platform.swap_memory().free
        if self._cgroup_dir is None:
            self._used = memory.total - memory.available
            return
        current = _read_int(os.path.join(self._cgroup_dir, "memory.current"))
        if current is None:
            self._used = memory.total - memory.available
            return
        reclaimable = 0
        try:
            with open(os.path.join(self._cgroup_dir, "memory.stat"), encoding="utf-8") as f:
                for line in f:
                    if line.startswith("inactive_file "):
                        reclaimable = int(line.split()[1])
                        break
        except (OSError, ValueError):
            pass
        self._used = max(0, current - reclaimable)
        swap_limit = _read_int(os.path.join(self._cgroup_dir, "memory.swap.max"))
        if swap_limit is not None:
            swapped = _read_int(os.path.join(self._cgroup_dir, "memory.swap.current")) or 0
            self._swap_free = min(self._swap_free, max(0, swap_limit - swapped))

    def used(self) -> int:
        """Bytes of RAM in use: by the cgroup if it has a limit, else by the whole machine. What is swapped out does
        not count: pages that are not used again stay there long after the RAM is free. While running rows do not fit
        in RAM, it stays full (the system only swaps out what does not fit), so no new rows start."""
        self._read()
        return self._used

    def swap_free(self) -> int:
        """Bytes of swap that can still be used (within the limit of the cgroup, if any)."""
        self._read()
        return self._swap_free

    def host_available(self) -> int:
        """Bytes available in the machine."""
        self._read()
        return self._host_available

    def target(self, ram_fraction: float) -> float:
        """Bytes that may be in use while rows run: `ram_fraction` of the RAM of the machine, and not more than
        CGROUP_TARGET_FRACTION of the limit of the cgroup."""
        target = ram_fraction * self.host_total
        if self.cgroup_limit is not None:
            target = min(target, CGROUP_TARGET_FRACTION * self.cgroup_limit)
        return target


def host_swap_total() -> int:
    """Bytes of swap of the machine."""
    import psutil  # pylint: disable=import-outside-toplevel
    return _platform.swap_memory().total


def _unshared_ram(excess: float, excess_squares: float, headroom: float) -> float:
    """How much less than the sum of their peaks is planned for some rows. `excess` and `excess_squares` are the sums
    over the rows of how much their peak is above their typical use, and of its square. Taking the rows as independent,
    all but PEAKS_MARGIN deviations of that excess is not needed at once; the discount is at most `headroom`, the free
    swap that can absorb the times when more rows are at their peaks."""
    return max(0.0, min(excess - PEAKS_MARGIN * math.sqrt(max(0.0, excess_squares)), headroom))


class LocalModel:
    """The model of the last local dispatch (an attribute of a class, so that it is not part of what is sent to the workers)."""
    current = None


def dispatch_within_budget(starters: Sequence[Callable[[], Any]], sizes: Sequence[float], target: float,
                           keys: Sequence[Hashable] | None = None, min_scale: float = 1.0,
                           on_completed: Callable[[int], object] | None = None, poll_period: float = 0.05,
                           on_running: Callable[[int], object] | None = None, meter=None,
                           state: dict[str, Any] | None = None,
                           on_calibration: Callable[[dict[str, Any]], object] | None = None,
                           footprint_of: Callable[[Any], float | None] = result_footprint,
                           on_finished: Callable[[list], object] | None = None, workers: int | None = None,
                           details_of: Callable[[Any], tuple[float | None, float, bool]] = result_details,
                           live: Callable[[], tuple[int | None, float | None]] | None = None,
                           plan_memory: bool = True) -> list:
    """Start the rows `starters[i]()` (each returns a future usable with enb.parallel) in order, as many at once as
    fit in the memory, and wait until all are complete.

    :param starters: list of callables that start one row and return its future.
    :param sizes: list of the input sizes (bytes) of the rows, same length as starters (0 if unknown).
    :param target: bytes that may be in use while rows run (see :meth:`MemoryMeter.target`). A row always runs if
      no other row is running.
    :param keys: list with the kind of each row (see :class:`MemoryModel`), e.g., the task of an experiment; by
      default, all rows are of the same kind.
    :param min_scale: lower bound of the RAM of a row as a factor of its input size (`min_ram_scale`).
    :param on_completed: if not None, called with the number of rows completed so far
      each time that number changes.
    :param on_running: if not None, called with the number of rows running each time that number changes.
    :param meter: object with used(), host_available(), the attribute host_total and, optionally, swap_free() (by
      default a :class:`MemoryMeter`).
    :param state: if not None, a dict where what is measured is kept and from where it is read at the start, so that
      the next calls (e.g., the next chunk of rows of the same table) start knowing the RAM that the rows need.
    :param on_calibration: if not None, called (at most once per REPORT_PERIOD, never per row) with a dict with
      `scale` (the RAM planned for the running rows over the size of their inputs, or None), `row_bytes` (the RAM
      expected for the last row started), `started`, `hold` (why the next row is being held back while a worker is free,
      an :class:`enb._console.reporting.Status`: MEASURING, RAM_FULL or RAM_LOW; else None), `used` and `target`.
    :param footprint_of: function that gives the RAM that the row of a completed future needed, or None.
    :param details_of: function that gives (typical, retained, first) of the row of a completed future (see
      `result_details`).
    :param on_finished: if not None, called after each wait with the list (maybe empty) of the futures that just
      completed (e.g., to store their results).
    :param live: if not None, called at every step to get (`cap`, `target`), the limits that the user may change while the
      rows run (see :mod:`enb.parallel._limits`): `cap` is the most rows that run at once (None for no cap beyond `workers`)
      and `target` replaces the parameter of that name (None to keep it).
    :param plan_memory: if False, the memory does not hold any row back (`target` is not used: the memory of the rows is
      not limited, e.g. `memory_limit` is 0), unless `live` gives a target: from then on, the rows are planned within it.
      The rows that need no memory still do not wait in the pool beyond a few (see `workers`), so that a CPU limit set
      by the user applies soon.

    :param workers: number of rows that can be computed at the same time (the processes of the pool), or None if
      unknown. Rows started beyond that number wait in the pool, where they cannot be held back any more, so only a few
      are queued, unless most of the rows that just finished needed no measurable memory (e.g., they are too quick to
      be sampled: a long queue keeps the workers busy with them).

    A new row is started only if both the RAM in use plus what is expected for the new row, and the RAM in use with no
    rows running plus what is planned for the running and new rows (they may not have allocated it yet), are within
    `target`, and the machine keeps HOST_FLOOR_FRACTION of its RAM available. The RAM in use with no rows running is
    updated with what the workers keep after their rows. What a row is expected to need is learned from the rows that
    finish (see :class:`MemoryModel`). While no row of its kind and size finished, it is assumed to need at least what
    the running rows are using on average, and only PROBING_ROWS such rows run at once, a number that doubles every
    RAMP_SECONDS (so that the memory of the first ones is seen before there are many). What is planned for several rows
    is the sum of what is expected for each, minus what they are not expected to need at the same time, as far as free
    swap can absorb it (see `_unshared_ram`).
    :return: the list of futures, in the order of starters. All of them are complete.
    """
    count = len(starters)
    keys = keys if keys is not None else [None] * count
    meter = meter if meter is not None else MemoryMeter()
    state = state if state is not None else {}
    model = state.setdefault("model", MemoryModel())
    LocalModel.current = model  # what the screen shows of the model when the rows do not go through the gate of ray nodes
    floor_available = HOST_FLOOR_FRACTION * meter.host_total
    futures = [None] * count
    # position -> (future, expected peak RAM, True if started before its kind and size was measured, typical/peak)
    running = {}
    running_ram = 0.0  # sums over the running rows, updated when a row starts or ends (O(1) per row)
    running_excess = 0.0  # of their peaks above their typical use, and of its square
    running_squares = 0.0
    running_size = 0.0
    swap_free = getattr(meter, "swap_free", lambda: 0)
    unmeasured_running = 0
    ramp_start = None
    baseline = 0
    next_position = 0
    completed = 0
    last_report = 0.0
    last_estimate = 0.0
    warned = False
    short_queue = True  # False while most of the rows that finish need no measurable memory

    cap = None
    recent = collections.deque()  # (when, how many) of the rows that finished in the last QUEUE_SECONDS
    while completed < count:
        now = time.time()
        while recent and now - recent[0][0] > QUEUE_SECONDS:
            recent.popleft()
        planning = plan_memory
        if live is not None:
            cap, live_target = live()
            target = target if live_target is None else live_target
            planning = planning or live_target is not None
        used = meter.used()
        # The RAM in use with no rows running (it cannot be more than what is in use now)
        baseline = min(baseline, used) if running else used
        headroom = SWAP_HEADROOM_FRACTION * swap_free()
        # the limit set by the user may be over the processes that the pool had at first (it grows with it)
        pool_workers = None if workers is None else max(workers, cap or 0)
        computing = len(running) if pool_workers is None else min(len(running), pool_workers)
        live_per_row = max(0.0, used - baseline) / computing if running else 0.0
        if pool_workers is None or (not short_queue and live is None):
            max_started = count
        elif short_queue:
            max_started = pool_workers + max(MIN_QUEUED_ROWS, int(pool_workers * QUEUED_ROWS_PER_WORKER))
        else:
            max_started = pool_workers + max(MIN_QUEUED_ROWS, sum(rows for _, rows in recent))
        if cap is not None:  # the user limits the CPUs: no row waits in the pool for one
            max_started = min(max_started, max(1, cap))
        hold = None
        while next_position < count and len(running) < max_started:
            key, size = keys[next_position], sizes[next_position]
            measured = model.is_measured(key, size)
            estimate = model.estimate(key, size, min_scale)
            if not measured:
                estimate = max(estimate, live_per_row)
            ratio = model.typical_ratio(key, size) if measured else 1.0
            excess = estimate * (1.0 - ratio)
            if running and planning:
                if not measured and ramp_start is not None \
                        and unmeasured_running >= PROBING_ROWS * 2 ** min(20, int((now - ramp_start) / RAMP_SECONDS)):
                    hold = Status.MEASURING
                    break
                planned = running_ram + estimate - _unshared_ram(
                    running_excess + excess, running_squares + excess * excess, headroom)
                projected = max(used + estimate, baseline + planned)
                if projected > target:
                    hold = Status.RAM_FULL
                    break
                if meter.host_available() - (projected - used) < floor_available:
                    hold = Status.RAM_LOW
                    break
            elif planning and estimate > target and not warned:
                warned = True
                enb.logger.warn(f"A row is expected to need {estimate / 2 ** 30:.1f} GiB of RAM, more than the "
                                f"{target / 2 ** 30:.1f} GiB the rows may use. It is run alone.")
            futures[next_position] = starters[next_position]()
            running[next_position] = (futures[next_position], estimate, not measured, ratio)
            running_ram += estimate
            running_excess += excess
            running_squares += excess * excess
            running_size += size
            last_estimate = estimate
            if not measured:
                unmeasured_running += 1
                ramp_start = now if ramp_start is None else ramp_start
            next_position += 1
        if on_running is not None:
            on_running(len(running))
        if on_calibration is not None and planning and now - last_report >= REPORT_PERIOD:
            last_report = now
            planned = running_ram - _unshared_ram(running_excess, running_squares, headroom)
            on_calibration(dict(scale=planned / running_size if running_size else None, row_bytes=last_estimate,
                                started=next_position, used=used, target=target,
                                hold=None if workers is not None and len(running) >= workers else hold))
        if not running:
            break
        positions = list(running)
        done, _ = enb.parallel.get_completed_pending_ids([running[p][0] for p in positions], timeout=poll_period)
        done_ids = set(id(f) for f in done)
        finished = [p for p in positions if id(running[p][0]) in done_ids]
        if finished:
            recent.append((time.time(), len(finished)))
        learned = False
        footprints = []
        for position in finished:
            future, estimate, was_unmeasured, ratio = running.pop(position)
            running_ram -= estimate
            running_excess -= estimate * (1.0 - ratio)
            running_squares -= (estimate * (1.0 - ratio)) ** 2
            running_size -= sizes[position]
            unmeasured_running -= was_unmeasured
            footprint = footprint_of(future)
            if footprint is not None:
                footprints.append(footprint)
                typical, retained, first = details_of(future)
                baseline = max(0, baseline + retained)
                learned = model.observe(keys[position], sizes[position], footprint, typical, first) or learned
        if footprints:
            short_queue = 2 * sum(1 for footprint in footprints if footprint) >= len(footprints)
        if not unmeasured_running:
            ramp_start = None
        if not running:
            running_ram = running_excess = running_squares = 0.0
        elif learned:
            # What is now known applies to the rows that are running too
            running_ram = running_excess = running_squares = 0.0
            for position, (future, estimate, was_unmeasured, ratio) in running.items():
                if model.is_measured(keys[position], sizes[position]):
                    estimate = model.estimate(keys[position], sizes[position], min_scale)
                    ratio = model.typical_ratio(keys[position], sizes[position])
                    running[position] = (future, estimate, was_unmeasured, ratio)
                running_ram += estimate
                running_excess += estimate * (1.0 - ratio)
                running_squares += (estimate * (1.0 - ratio)) ** 2
        if on_finished is not None:
            on_finished([f for f in done])
        if finished:
            completed += len(finished)
            if on_completed is not None:
                on_completed(completed)
    if on_running is not None:
        on_running(0)
    return futures
