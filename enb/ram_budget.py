#!/usr/bin/env python3
"""RAM-aware dispatching of table rows, to run as many rows at once as the memory allows without running out of it.

Every row that is computed in a worker measures the RAM it needed: the peak of the memory of the worker and of the
programs it runs (e.g., a codec), above what the worker used before its first row. The main process learns from the
rows that finish how much RAM a row needs (a fixed part plus a part proportional to the size of its input, for each
kind of row, see :class:`MemoryModel` and :meth:`enb.atable.ATable.row_ram_key`), and starts rows, in the given order
(which keeps rows that share input files together, so that the page cache stays fresh), only while the RAM in use plus
what the new row is expected to need stays within `ram_fraction` of the RAM (see :func:`dispatch_within_budget`).
A row is always started if no other row is running, so the computation always progresses. Rows are weighed with at
least their input size times `min_ram_scale`.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/06"

import bisect
import math
import os
import threading
import time

from .reporting import Status

import enb
import enb.parallel
from enb.config import options



def _read_int(path):
    try:
        with open(path) as f:
            text = f.read().strip()
        return None if text == "max" else int(text)
    except (OSError, ValueError):
        return None


def available_ram_bytes():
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
                with open(os.path.join(cgroup_dir, "memory.stat")) as f:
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


def validate_parameters(ram_fraction, min_ram_scale=None, input_ram_scale=None):
    """Return (ram_fraction, min_ram_scale) with the values of the `ram_fraction` and `min_ram_scale` options (0.8 and
    1 by default) applied for None values. ram_fraction == 0 disables the limit.

    `input_ram_scale` is the deprecated name of `min_ram_scale`: it is used (and a warning is issued, once) if
    min_ram_scale is not given, either as the parameter or as the `input_ram_scale` option."""
    ram_fraction = options.ram_fraction if ram_fraction is None else float(ram_fraction)
    deprecated = input_ram_scale if input_ram_scale is not None else options.input_ram_scale
    if deprecated is not None and not _deprecation_issued[0]:
        _deprecation_issued[0] = True
        enb.logger.warn("input_ram_scale is deprecated: it was renamed min_ram_scale, and it is only a lower bound "
                        "of the scale: enb raises it by itself if the rows use more RAM than that.")
    if min_ram_scale is None:
        min_ram_scale = deprecated if deprecated is not None else options.min_ram_scale
    elif input_ram_scale is not None and float(input_ram_scale) != float(min_ram_scale):
        raise ValueError(f"min_ram_scale={min_ram_scale} and its deprecated name input_ram_scale={input_ram_scale} "
                         "were both given with different values: use only min_ram_scale.")
    min_ram_scale = float(min_ram_scale)
    if ram_fraction < 0:
        raise ValueError(f"Invalid ram_fraction {ram_fraction}: it cannot be negative (0 disables the limit).")
    if min_ram_scale < 0:
        raise ValueError(f"Invalid min_ram_scale {min_ram_scale}: it cannot be negative.")
    return ram_fraction, min_ram_scale


#: Rows whose input is at least this big are assumed to need several times their input before anything is measured
BIG_ROW_BYTES = 64 * 2 ** 20
#: RAM assumed for a big row, as a factor of its input size, before any row of its kind finished
UNMEASURED_BIG_ROW_SCALE = 4.0
#: RAM per extra input byte assumed beyond the largest measured input, while only one input size was measured
EXTRAPOLATION_SCALE = 2.0
#: Margin applied to the estimates made from measurements
ESTIMATE_MARGIN = 1.1
#: Rows of a kind and size not measured yet that may run at once at first; the number doubles every RAMP_SECONDS
PROBING_ROWS = 2
RAMP_SECONDS = 30.0
#: Rows that may wait in the queue of the pool, as a factor of its workers (at least MIN_QUEUED_ROWS), when the
#: rows use memory. There is no such limit for rows too quick or small for their memory to be measured
QUEUED_ROWS_PER_WORKER = 0.25
MIN_QUEUED_ROWS = 2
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
#: Attribute of the result of a row with the RAM it needed, in bytes above what its worker used before any row
FOOTPRINT_ATTRIBUTE = "enb_ram_footprint"


# ---------------------------------------------------------------------------------------------------------------------
# In the workers: how much RAM each row needs


def _process_memory(pid):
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


def _child_pids(pid):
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


def process_tree_memory(pid):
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

    def __init__(self):
        self.pid = os.getpid()
        self.idle = None  # memory of the worker and its descendants before its first row
        self.started = None
        self.peak = None
        self._lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True, name="enb-row-memory").start()

    def _run(self):
        while True:
            time.sleep(SAMPLE_PERIOD)
            started = self.started
            if started is not None and time.time() - started >= SAMPLE_AFTER_SECONDS:
                self._sample(started)

    def _sample(self, started):
        size = process_tree_memory(self.pid)
        with self._lock:
            if self.started == started:
                self.peak = max(self.peak or 0, size)

    def row_started(self):
        """Call right before computing a row."""
        if self.idle is None:
            self.idle = process_tree_memory(self.pid)
        self.peak = None
        self.started = time.time()

    def row_finished(self):
        """Call right after computing a row. Return the RAM it needed in bytes (the peak above what the worker used
        before its first row), or 0 if the row was too short to be sampled."""
        started = self.started
        if started is not None and time.time() - started >= SAMPLE_AFTER_SECONDS:
            self._sample(started)
        with self._lock:
            peak, self.started = self.peak, None
        return 0 if peak is None else max(0, peak - self.idle)


_samplers = []


def run_measured(compute):
    """Return `compute()`, the result of a row, with the RAM that computing it needed in its attributes
    (FOOTPRINT_ATTRIBUTE, see `_RowMemorySampler`), which is read by `dispatch_within_budget`."""
    if not _samplers or _samplers[0].pid != os.getpid():
        _samplers[:] = [_RowMemorySampler()]
    sampler = _samplers[0]
    sampler.row_started()
    try:
        result = compute()
    finally:
        footprint = sampler.row_finished()
    attributes = getattr(result, "attrs", None)
    if isinstance(attributes, dict):
        attributes[FOOTPRINT_ATTRIBUTE] = footprint
    return result


def result_footprint(future):
    """The RAM that the row of a completed future needed (see `run_measured`), or None if unknown."""
    try:
        return future.get().attrs.get(FOOTPRINT_ATTRIBUTE)
    except Exception:  # pylint: disable=broad-except
        return None  # e.g., the row failed: the error is raised when its result is collected


# ---------------------------------------------------------------------------------------------------------------------
# In the main process: estimates and dispatch


class MemoryModel:
    """Estimates the RAM that a row needs from the rows that finished: roughly a fixed amount plus a part proportional
    to the size of its input, learned separately for each key (kind of row, e.g., the task of an experiment)."""

    def __init__(self):
        #: key -> {power-of-two size class: (largest input size, largest footprint)}
        self.keys = {}
        self._fits = {}  # key -> what `_fit` computes, until a new measurement of that key

    def observe(self, key, size, footprint):
        """Record that a row of the given key and input size needed `footprint` bytes. Return True if that changed how
        much RAM rows are known to need."""
        size_class = int(math.log2(size)) if size >= 1 else -1
        classes = self.keys.setdefault(key, {})
        previous = classes.get(size_class)
        new = (size, footprint) if previous is None else (max(previous[0], size), max(previous[1], footprint))
        if new != previous:
            classes[size_class] = new
            self._fits.pop(key, None)
        return previous is None or new[1] != previous[1]

    def _fit(self, key):
        """Return (sizes, largest footprint up to each size, line), where sizes is the sorted list of the largest input of
        each size class and line is (intercept, slope) of a line above every measurement, or None if all the inputs
        measured have similar sizes. Return None if nothing of this key was measured."""
        try:
            return self._fits[key]
        except KeyError:
            pass
        points = sorted(self.keys.get(key, {}).values())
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
        self._fits[key] = fit
        return fit

    def is_measured(self, key, size):
        """True if a row of this kind with an input at least half as big already finished."""
        fit = self._fit(key)
        return fit is not None and fit[0][-1] >= size / 2

    def estimate(self, key, size, min_scale=1.0):
        """RAM in bytes that a row of the given key and input size is expected to need, at least `min_scale * size`."""
        floor = size * min_scale
        fit = self._fit(key)
        if fit is None:
            # Nothing finished: assume the input is expanded, if it is big enough for that to matter
            return max(floor, size * UNMEASURED_BIG_ROW_SCALE if size >= BIG_ROW_BYTES else 0)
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
        return max(floor, ESTIMATE_MARGIN * max(observed, expected))


class MemoryMeter:
    """The memory of the machine, or of the cgroup (e.g., container) of this process if it has a lower limit."""

    def __init__(self):
        import psutil  # pylint: disable=import-outside-toplevel
        self._psutil = psutil
        self.host_total = psutil.virtual_memory().total
        self._cgroup_dir, self.cgroup_limit = None, None
        try:
            with open("/proc/self/cgroup") as f:
                path = [l.strip().split("::", 1)[1] for l in f if l.startswith("0::")][0]
            directory = os.path.join("/sys/fs/cgroup", path.lstrip("/"))
            limit = _read_int(os.path.join(directory, "memory.max"))
            if limit is not None and limit < self.host_total:
                self._cgroup_dir, self.cgroup_limit = directory, limit
        except (OSError, IndexError):
            pass
        #: Swap in use in the machine when the meter was created: what others had swapped out does not count
        self._initial_host_swap = psutil.swap_memory().used
        self._read_at = 0.0
        self._used = 0
        self._host_available = 0

    def _read(self):
        now = time.time()
        if now - self._read_at < METER_CACHE_SECONDS:
            return
        self._read_at = now
        memory = self._psutil.virtual_memory()
        self._host_available = memory.available
        if self._cgroup_dir is None:
            swapped = max(0, self._psutil.swap_memory().used - self._initial_host_swap)
            self._used = memory.total - memory.available + swapped
            return
        current = _read_int(os.path.join(self._cgroup_dir, "memory.current"))
        if current is None:
            self._used = memory.total - memory.available
            return
        reclaimable = 0
        try:
            with open(os.path.join(self._cgroup_dir, "memory.stat")) as f:
                for line in f:
                    if line.startswith("inactive_file "):
                        reclaimable = int(line.split()[1])
                        break
        except (OSError, ValueError):
            pass
        swapped = _read_int(os.path.join(self._cgroup_dir, "memory.swap.current")) or 0
        self._used = max(0, current - reclaimable) + swapped

    def used(self):
        """Bytes in use, in RAM or swapped out: by the cgroup if it has a limit, else by the whole machine (of the
        swap, only what was added since the meter was created). It may exceed the RAM while rows are in swap, so that no
        new rows start until they fit in RAM again."""
        self._read()
        return self._used

    def host_available(self):
        """Bytes available in the machine."""
        self._read()
        return self._host_available

    def target(self, ram_fraction):
        """Bytes that may be in use while rows run: `ram_fraction` of the RAM of the machine, and not more than
        CGROUP_TARGET_FRACTION of the limit of the cgroup."""
        target = ram_fraction * self.host_total
        if self.cgroup_limit is not None:
            target = min(target, CGROUP_TARGET_FRACTION * self.cgroup_limit)
        return target


def dispatch_within_budget(starters, sizes, target, keys=None, min_scale=1.0, on_completed=None, poll_period=0.05,
                           on_running=None, meter=None, state=None, on_calibration=None,
                           footprint_of=result_footprint, on_finished=None, workers=None):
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
    :param meter: object with used(), host_available() and the attribute host_total (by default a
      :class:`MemoryMeter`).
    :param state: if not None, a dict where what is measured is kept and from where it is read at the start, so that
      the next calls (e.g., the next chunk of rows of the same table) start knowing the RAM that the rows need.
    :param on_calibration: if not None, called (at most once per REPORT_PERIOD, never per row) with a dict with
      `scale` (the RAM expected for the running rows over the size of their inputs, or None), `row_bytes` (the RAM
      expected for the last row started), `started`, `hold` (why the next row is being held back while a worker is free,
      an :class:`enb.reporting.Status`: MEASURING, RAM_FULL or RAM_LOW; else None), `used` and `target`.
    :param footprint_of: function that gives the RAM that the row of a completed future needed, or None.
    :param on_finished: if not None, called after each wait with the list (maybe empty) of the futures that just
      completed (e.g., to store their results).

    :param workers: number of rows that can be computed at the same time (the processes of the pool), or None if
      unknown. Rows started beyond that number wait in the pool, where they cannot be held back any more, so only a few
      are queued, unless most of the rows that just finished needed no measurable memory (e.g., they are too quick to
      be sampled: a long queue keeps the workers busy with them).

    A new row is started only if the RAM in use (or what it was with no rows running plus what is expected for the
    running ones, if that is more: they may not have allocated it yet) plus what is expected for the new row is within
    `target`, and the machine keeps HOST_FLOOR_FRACTION of its RAM available. What a row is expected to need is learned
    from the rows that finish (see :class:`MemoryModel`). While no row of its kind and size finished, it is assumed to
    need at least what the running rows are using on average, and only PROBING_ROWS such rows run at once, a number
    that doubles every RAMP_SECONDS (so that the memory of the first ones is seen before there are many).
    :return: the list of futures, in the order of starters. All of them are complete.
    """
    count = len(starters)
    keys = keys if keys is not None else [None] * count
    meter = meter if meter is not None else MemoryMeter()
    state = state if state is not None else {}
    model = state.setdefault("model", MemoryModel())
    floor_available = HOST_FLOOR_FRACTION * meter.host_total
    futures = [None] * count
    running = {}  # position -> (future, expected RAM, True if started before its kind and size was measured)
    running_ram = 0.0  # sums over the running rows, updated when a row starts or ends (O(1) per row)
    running_size = 0.0
    unmeasured_running = 0
    ramp_start = None
    baseline = 0
    next_position = 0
    completed = 0
    last_report = 0.0
    last_estimate = 0.0
    warned = False
    short_queue = True  # False while most of the rows that finish need no measurable memory

    while completed < count:
        now = time.time()
        used = meter.used()
        if not running:
            baseline = used
        computing = len(running) if workers is None else min(len(running), workers)
        live_per_row = max(0.0, used - baseline) / computing if running else 0.0
        max_started = count if workers is None or not short_queue \
            else workers + max(MIN_QUEUED_ROWS, int(workers * QUEUED_ROWS_PER_WORKER))
        hold = None
        while next_position < count and len(running) < max_started:
            key, size = keys[next_position], sizes[next_position]
            measured = model.is_measured(key, size)
            estimate = model.estimate(key, size, min_scale)
            if not measured:
                estimate = max(estimate, live_per_row)
            if running:
                if not measured and ramp_start is not None \
                        and unmeasured_running >= PROBING_ROWS * 2 ** min(20, int((now - ramp_start) / RAMP_SECONDS)):
                    hold = Status.MEASURING
                    break
                expected = max(used, baseline + running_ram)
                if expected + estimate > target:
                    hold = Status.RAM_FULL
                    break
                if meter.host_available() - (expected - used) - estimate < floor_available:
                    hold = Status.RAM_LOW
                    break
            elif estimate > target and not warned:
                warned = True
                enb.logger.warn(f"A row is expected to need {estimate / 2 ** 30:.1f} GiB of RAM, more than the "
                                f"{target / 2 ** 30:.1f} GiB the rows may use. It is run alone.")
            futures[next_position] = starters[next_position]()
            running[next_position] = (futures[next_position], estimate, not measured)
            running_ram += estimate
            running_size += size
            last_estimate = estimate
            if not measured:
                unmeasured_running += 1
                ramp_start = now if ramp_start is None else ramp_start
            next_position += 1
        if on_running is not None:
            on_running(len(running))
        if on_calibration is not None and now - last_report >= REPORT_PERIOD:
            last_report = now
            on_calibration(dict(scale=running_ram / running_size if running_size else None, row_bytes=last_estimate,
                                started=next_position, used=used, target=target,
                                hold=None if workers is not None and len(running) >= workers else hold))
        if not running:
            break
        positions = list(running)
        done, _ = enb.parallel.get_completed_pending_ids([running[p][0] for p in positions], timeout=poll_period)
        done_ids = set(id(f) for f in done)
        finished = [p for p in positions if id(running[p][0]) in done_ids]
        learned = False
        footprints = []
        for position in finished:
            future, estimate, was_unmeasured = running.pop(position)
            running_ram -= estimate
            running_size -= sizes[position]
            unmeasured_running -= was_unmeasured
            footprint = footprint_of(future)
            if footprint is not None:
                footprints.append(footprint)
                learned = model.observe(keys[position], sizes[position], footprint) or learned
        if footprints:
            short_queue = 2 * sum(1 for footprint in footprints if footprint) >= len(footprints)
        if not unmeasured_running:
            ramp_start = None
        if learned and running:
            # What is now known applies to the rows that are running too
            running_ram = 0.0
            for position, (future, estimate, was_unmeasured) in running.items():
                if model.is_measured(keys[position], sizes[position]):
                    estimate = model.estimate(keys[position], sizes[position], min_scale)
                    running[position] = (future, estimate, was_unmeasured)
                running_ram += estimate
        if on_finished is not None:
            on_finished([f for f in done])
        if finished:
            completed += len(finished)
            if on_completed is not None:
                on_completed(completed)
    if on_running is not None:
        on_running(0)
    return futures
