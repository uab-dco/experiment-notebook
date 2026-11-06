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


def dispatch_within_budget(starters, weights, budget, on_completed=None, poll_period=0.05, on_running=None):
    """Start the rows `starters[i]()` (each returns a future usable with enb.parallel) in order, keeping the sum
    of the weights of the running ones within `budget`, and wait until all are complete.

    :param starters: list of callables that start one row and return its future.
    :param weights: list of the weights (bytes) of the rows, same length as starters.
    :param budget: maximum total weight of rows running at the same time (except that a row can always
      run alone).
    :param on_completed: if not None, called with the number of rows completed so far
      each time that number changes.
    :param on_running: if not None, called with the number of rows running each time that number changes.
    :return: the list of futures, in the order of starters. All of them are complete.
    """
    futures = [None] * len(starters)
    running = {}  # position -> future
    next_position = 0
    running_weight = 0.0
    completed = 0
    warned = False
    while completed < len(starters):
        while next_position < len(starters):
            weight = weights[next_position]
            if running and running_weight + weight > budget:
                break
            if weight > budget and not warned:
                warned = True
                enb.logger.warn(f"A row needs {weight / 2 ** 20:.0f} MiB (scaled input size), more than the "
                                f"RAM budget of {budget / 2 ** 20:.1f} MiB. It is run alone.")
            futures[next_position] = starters[next_position]()
            running[next_position] = futures[next_position]
            running_weight += weight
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
            running_weight -= weights[position]
            del running[position]
        if finished:
            completed += len(finished)
            if on_completed is not None:
                on_completed(completed)
    if on_running is not None:
        on_running(0)
    return futures
