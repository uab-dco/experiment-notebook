#!/usr/bin/env python3
"""RAM-aware dispatching of table rows, to prevent out-of-memory events.

Each row that is dispatched to a worker has a weight in bytes (see :meth:`enb.atable.ATable.row_input_bytes`,
scaled by `min_ram_scale`, or by what is measured if larger). Rows are started in the given order (which keeps rows that share input
files together, so that the page cache stays fresh), but a new row is only started when the
weight of the rows being processed plus its own weight is within `ram_fraction` of the available RAM.
A row is always started if no other row is running, so the computation always progresses.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/06"

import os
import time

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


#: Rows whose (scaled) input is at least this big are the ones that decide how many can run at the same time
BIG_ROW_BYTES = 64 * 2 ** 20
#: Until the RAM actually used by the workers has been measured, a big row is assumed to need at least this times its
#: (scaled) input size (decoding to floating point and a few copies of the data are typical)
UNMEASURED_BIG_ROW_SCALE = 4.0
#: A row that needs at least this much RAM above an idle worker (whatever its input size) counts for it in the budget
MIN_ROW_OVERHEAD_BYTES = 64 * 2 ** 20
#: A new row is only started if the available RAM stays above this fraction of the total RAM
RAM_FLOOR_FRACTION = 0.05
#: Seconds between two measurements of the RAM used by the workers
PROBE_PERIOD = 0.5


class MemoryProbe:
    """Measures the memory of the machine and of the worker processes (the children of this process)."""

    def __init__(self):
        import psutil  # pylint: disable=import-outside-toplevel
        self._psutil = psutil
        self._available_at = 0
        self._available = None
        self._total = None

    def children_rss(self):
        """List of the resident memory (bytes) of each child process of this process."""
        sizes = []
        for child in self._psutil.Process().children(recursive=True):
            try:
                sizes.append(child.memory_info().rss)
            except self._psutil.Error:
                continue
        return sizes

    def available(self):
        """RAM available for new processes (bytes), cached for a fraction of a second."""
        now = time.time()
        if self._available is None or now - self._available_at > 0.2:
            self._available = available_ram_bytes()
            self._available_at = now
        return self._available

    def total(self):
        """Total RAM of the machine (bytes), measured once (it is constant and reading it is slow)."""
        if self._total is None:
            self._total = self._psutil.virtual_memory().total
        return self._total


def dispatch_within_budget(starters, weights, budget, on_completed=None, poll_period=0.05, on_running=None,
                           probe=None, state=None, on_calibration=None):
    """Start the rows `starters[i]()` (each returns a future usable with enb.parallel) in order, keeping the sum
    of the weights of the running ones within `budget`, and wait until all are complete.

    :param starters: list of callables that start one row and return its future.
    :param weights: list of the weights (bytes) of the rows, same length as starters.
    :param budget: maximum total weight of rows running at the same time (except that a row can always
      run alone).
    :param on_completed: if not None, called with the number of rows completed so far
      each time that number changes.
    :param on_running: if not None, called with the number of rows running each time that number changes.
    :param probe: object with children_rss(), available() and total() (see :class:`MemoryProbe`, the default).
    :param on_calibration: if not None, called (at most once per PROBE_PERIOD, never per row) with a dict with what the
      dispatcher knows: `factor` (largest measured ratio of the RAM used to the weights of the big rows),
      `row_overhead` (bytes a worker uses above idle for small rows), `big_running` (number of big rows running),
      `big_completed`, `started` (rows started so far) and `held` (True if the next row is being held back).
    :param state: if not None, a dict where what is measured is kept and from where it is read at the start, so that
      the next calls (e.g., the next chunk of rows of the same table) start knowing the RAM that the rows need.

    The weights (the input sizes times `min_ram_scale`, the lower bound of the scale) are only a first estimate of the
    RAM of a row: the RAM used by the worker processes is measured while the rows run, and (1) the largest ratio found
    between the RAM used (above what an idle worker uses) and the weights of the big rows running multiplies the
    weights from then on, so that rows that need many times their input size do not run all at the same time, and
    (2) when only small rows are running, the largest RAM above idle that a worker uses is the cost of any row
    that starts afterwards, so that small inputs that expand a lot are limited too (rows already handed to the
    workers cannot be held back: a stage whose small inputs expand a lot should also set `min_ram_scale`, which
    weighs the rows from the first one). The effective scale
    is therefore the larger of `min_ram_scale` and what is measured. If the RAM of the workers cannot be read, only
    the weights are used, and that is logged once. Until a big row completes, big rows count for at least
    UNMEASURED_BIG_ROW_SCALE times their weight, and no more than one big row is started between two measurements
    (PROBE_PERIOD, only until the first big row completes), so that the memory of the first ones is seen before more are started. A row is also held while the available RAM would fall below
    RAM_FLOOR_FRACTION of the total.
    :return: the list of futures, in the order of starters. All of them are complete.
    """
    futures = [None] * len(starters)
    running = {}  # position -> future
    next_position = 0
    running_weight = 0.0
    completed = 0
    warned = False
    probe = probe or MemoryProbe()
    state = state if state is not None else {}
    factor = state.get("factor", 1.0)  # largest measured ratio of the RAM used by the workers to the running weights
    idle_rss = state.get("idle_rss")  # smallest resident memory seen in a worker: what an idle worker uses
    last_probe = 0.0
    announced = factor >= 2
    workers = 0  # number of worker processes seen
    row_overhead = state.get("row_overhead", 0.0)  # largest RAM above idle used by a worker running small rows only
    unreadable_probes = 0
    unreadable_noted = state.get("unreadable_noted", False)
    overhead_announced = row_overhead >= MIN_ROW_OVERHEAD_BYTES
    big_completed = state.get("big_completed", False)  # once a big row is done, its measured factor replaces the assumed one
    big_running = 0
    held = False
    hold_big = False  # a big row was started since the last measurement: wait for it before starting another

    # Sums of the weights of the running rows, small and big (updated when a row starts or ends), so that the cost
    # of everything that is running is O(1) to get however many rows are queued
    small_weight, big_weight = 0.0, 0.0

    def cost(weight):
        """RAM that a row is assumed to need: its weight times the measured (or, if big and nothing big completed yet,
        assumed) factor."""
        assumed = UNMEASURED_BIG_ROW_SCALE if weight >= BIG_ROW_BYTES and not big_completed else 1.0
        return weight * max(factor, assumed)

    def overhead_cost(rows):
        """RAM of the fixed part (independent of the input size) of `rows` rows."""
        if row_overhead < MIN_ROW_OVERHEAD_BYTES:
            return 0.0
        return rows * row_overhead

    def running_cost():
        """RAM that the rows being computed are assumed to need."""
        return small_weight * max(factor, 1.0) + big_weight * max(
            factor, 1.0 if big_completed else UNMEASURED_BIG_ROW_SCALE) + overhead_cost(len(running))

    while completed < len(starters):
        if not running:
            hold_big = False
        if running and time.time() - last_probe >= PROBE_PERIOD:
            last_probe = time.time()
            hold_big = False
            try:
                sizes = probe.children_rss()
            except Exception:  # pylint: disable=broad-except
                sizes = []
            if sizes:
                unreadable_probes = 0
                workers = max(workers, len(sizes))
                idle_rss = min(sizes) if idle_rss is None else min(idle_rss, min(sizes))
                excess = [max(0, size - idle_rss) for size in sizes]
                if big_weight >= BIG_ROW_BYTES:
                    ratio = sum(excess) / big_weight
                    if ratio > factor:
                        factor = ratio
                        if factor >= 2 and not announced:
                            announced = True
                            enb.logger.verbose(
                                "The rows being computed use about "
                                f"{factor:.1f} times their input size in RAM: limiting how many run at once.")
                elif big_weight == 0 and max(excess) > row_overhead:
                    row_overhead = max(excess)
                    if row_overhead >= MIN_ROW_OVERHEAD_BYTES and not overhead_announced:
                        overhead_announced = True
                        enb.logger.verbose(
                            f"Each row being computed uses about {row_overhead / 2 ** 20:.0f} MiB of RAM, "
                            "whatever the size of its input: limiting how many run at once.")
                if on_calibration is not None:
                    on_calibration(dict(factor=factor, row_overhead=row_overhead, big_running=big_running,
                                        big_completed=big_completed, started=next_position, held=held))
            else:
                unreadable_probes += 1
                if unreadable_probes >= 3 and not unreadable_noted:
                    unreadable_noted = True
                    enb.logger.verbose("The RAM used by the worker processes cannot be read: the rows are weighed "
                                       "only with their input size times min_ram_scale.")
        held = False
        while next_position < len(starters):
            weight = weights[next_position]
            if running and hold_big and weight >= BIG_ROW_BYTES and not big_completed:
                held = True
                break
            if running:
                extra = cost(weight) + overhead_cost(len(running) + 1) - overhead_cost(len(running))
                if running_cost() + extra > budget:
                    held = True
                    break
                if probe.available() < extra + RAM_FLOOR_FRACTION * probe.total():
                    held = True
                    break
            if weight > budget and not warned:
                warned = True
                enb.logger.warn(f"A row needs {weight / 2 ** 20:.0f} MiB (scaled input size), more than the "
                                f"RAM budget of {budget / 2 ** 20:.1f} MiB. It is run alone.")
            futures[next_position] = starters[next_position]()
            running[next_position] = futures[next_position]
            running_weight += weight
            if weight >= BIG_ROW_BYTES:
                big_weight += weight
                big_running += 1
                hold_big = True
            else:
                small_weight += weight
            next_position += 1
        if on_running is not None:
            on_running(len(running))
        if not running:
            break
        positions = list(running)
        done, _ = enb.parallel.get_completed_pending_ids([running[p] for p in positions], timeout=poll_period)
        done_ids = set(id(f) for f in done)
        finished = [p for p in positions if id(running[p]) in done_ids]
        for position in finished:
            big_completed = big_completed or weights[position] >= BIG_ROW_BYTES
            running_weight -= weights[position]
            if weights[position] >= BIG_ROW_BYTES:
                big_weight -= weights[position]
                big_running -= 1
            else:
                small_weight -= weights[position]
            del running[position]
        if finished:
            completed += len(finished)
            if on_completed is not None:
                on_completed(completed)
    if on_running is not None:
        on_running(0)
    state.update(factor=factor, idle_rss=idle_rss, row_overhead=row_overhead, big_completed=big_completed,
                 unreadable_noted=unreadable_noted)
    return futures
