#!/usr/bin/env python3
"""RAM-aware dispatching of table rows, to prevent out-of-memory events.

Each row that is dispatched to a worker has a weight in bytes (see :meth:`enb.atable.ATable.row_input_bytes`,
scaled by `input_ram_scale`). Rows are started in the given order (which keeps rows that share input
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


def validate_parameters(ram_fraction, input_ram_scale):
    """Return (ram_fraction, input_ram_scale) with the values of the `ram_fraction` and `input_ram_scale`
    options (0.8 and 1 by default) applied for None values. ram_fraction == 0 disables the limit."""
    ram_fraction = options.ram_fraction if ram_fraction is None else float(ram_fraction)
    input_ram_scale = options.input_ram_scale if input_ram_scale is None else float(input_ram_scale)
    if ram_fraction < 0:
        raise ValueError(f"Invalid ram_fraction {ram_fraction}: it cannot be negative (0 disables the limit).")
    if input_ram_scale < 0:
        raise ValueError(f"Invalid input_ram_scale {input_ram_scale}: it cannot be negative.")
    return ram_fraction, input_ram_scale


#: Rows whose (scaled) input is at least this big are the ones that decide how many can run at the same time
BIG_ROW_BYTES = 64 * 2 ** 20
#: Until the RAM actually used by the workers has been measured, a big row is assumed to need at least this times its
#: (scaled) input size (decoding to floating point and a few copies of the data are typical)
UNMEASURED_BIG_ROW_SCALE = 4.0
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
                           probe=None):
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

    The weights are only a first estimate of the RAM of a row: the RAM used by the worker processes is measured while
    the rows run, and the largest ratio found between the RAM used (above what an idle worker uses) and the weights of
    the rows running (when they are big) multiplies the weights from then on, so that rows that need many times their
    input size do not run all at the same time. Until a big row completes, big rows count for at least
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
    factor = 1.0  # largest measured ratio between the RAM used by the workers and the weights of the running rows
    idle_rss = None  # smallest resident memory seen in a worker: what an idle worker uses
    last_probe = 0.0
    announced = False
    big_completed = False  # once a big row is done, its measured factor replaces the assumed one
    hold_big = False  # a big row was started since the last measurement: wait for it before starting another

    # Sums of the weights of the running rows, small and big (updated when a row starts or ends), so that the cost
    # of everything that is running is O(1) to get however many rows are queued
    small_weight, big_weight = 0.0, 0.0

    def cost(weight):
        """RAM that a row is assumed to need: its weight times the measured (or, if big and nothing big completed yet,
        assumed) factor."""
        assumed = UNMEASURED_BIG_ROW_SCALE if weight >= BIG_ROW_BYTES and not big_completed else 1.0
        return weight * max(factor, assumed)

    def running_cost():
        """RAM that the rows being computed are assumed to need."""
        return small_weight * max(factor, 1.0) + big_weight * max(
            factor, 1.0 if big_completed else UNMEASURED_BIG_ROW_SCALE)

    while completed < len(starters):
        if not running:
            hold_big = False
        if running and time.time() - last_probe >= PROBE_PERIOD:
            last_probe = time.time()
            hold_big = False
            sizes = probe.children_rss()
            if sizes:
                idle_rss = min(sizes) if idle_rss is None else min(idle_rss, min(sizes))
                if running_weight >= BIG_ROW_BYTES:
                    ratio = sum(max(0, size - idle_rss) for size in sizes) / running_weight
                    if ratio > factor:
                        factor = ratio
                        if factor >= 2 and not announced:
                            announced = True
                            enb.logger.verbose(
                                "The rows being computed use about "
                                f"{factor:.1f} times their input size in RAM: limiting how many run at once.")
        while next_position < len(starters):
            weight = weights[next_position]
            if running and hold_big and weight >= BIG_ROW_BYTES and not big_completed:
                break
            if running:
                if running_cost() + cost(weight) > budget:
                    break
                if probe.available() < cost(weight) + RAM_FLOOR_FRACTION * probe.total():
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
            else:
                small_weight -= weights[position]
            del running[position]
        if finished:
            completed += len(finished)
            if on_completed is not None:
                on_completed(completed)
    if on_running is not None:
        on_running(0)
    return futures
