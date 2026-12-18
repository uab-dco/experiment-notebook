#!/usr/bin/env python3
"""Limits that the user changes while a stage runs (see :mod:`enb._console.controls`): the CPUs that the rows may use and
the memory that they may take, for all the machines or for one of them. They apply to the stage that is running, from the
rows that start after the change, and are not recorded anywhere: the next run starts with the options.

The state is in the attribute of a class, not of the module, so that it is not part of what a table sends to its workers.

- With the local pool, the dispatcher of the rows reads them at every step (see :func:`local_workers` and
  :func:`local_memory_fraction`).
- With ray, the head writes them in a file of the gate folder of each node (see :func:`publish` and
  :mod:`enb.tables._ram_gate`), which the rows that wait there read.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import json
import os
import socket
import threading
import time

#: Name of the file, in the gate folder of each node, with the limits that apply there
FILE_NAME = "limits.json"
#: Seconds that a node keeps what it read from that file
CACHE_SECONDS = 0.5
#: Most (fraction of the RAM) that the memory limit can be set to, and the step of the keys
MAX_MEMORY, MEMORY_STEP, MIN_MEMORY = 2.0, 0.05, 0.05
#: What the limits of all the machines are called in the editor
EVERYWHERE = "all machines"


class Limits:
    """The limits set while the stage runs: `cpu` (a number of CPUs) and `memory` (a fraction of the RAM) of all the machines,
    and `nodes`, name -> dict with `cpu` and `memory`, of those that have their own. None means: the one of the options."""
    cpu: int | None = None
    memory: float | None = None
    nodes: dict[str, dict[str, float | int | None]] = {}
    lock = threading.RLock()
    #: Increases with every change
    version = 0


def get(kind: str, node: str | None = None) -> float | int | None:
    """The limit of `kind` ("cpu" or "memory") set for `node` (its name), or for all the machines if `node` is None. None
    if there is none."""
    with Limits.lock:
        if node is None:
            return getattr(Limits, kind)
        return Limits.nodes.get(node, {}).get(kind)


def effective(kind: str, node: str | None) -> float | int | None:
    """The limit of `kind` that applies to the machine `node`: the one set for it, else the one set for all, else None."""
    own = get(kind, node) if node else None
    return own if own is not None else get(kind)


def set_limit(kind: str, value: float | int | None, node: str | None = None) -> None:
    """Set the limit of `kind` ("cpu" or "memory") of `node` (all the machines if None); None removes it."""
    if kind not in ("cpu", "memory"):
        raise ValueError(f"Unknown limit {kind!r}")
    with Limits.lock:
        if node is None:
            setattr(Limits, kind, value)
        else:
            Limits.nodes.setdefault(node, {})[kind] = value
        Limits.version += 1


def this_machine() -> str:
    """The name under which the limits of this machine are kept."""
    return socket.gethostname()


def local_workers(pool_size: int | None) -> int | None:
    """The most rows that the local pool may compute at once because of the limit set by the user, or None if there is none.
    It is not over the processes of the pool (`pool_size`, the CPUs of the machine by default)."""
    value = effective("cpu", this_machine())
    if value is None:
        return None
    return max(1, min(int(value), pool_size or os.cpu_count() or 1))


def max_memory(ram_total: float | None, swap_total: float | None) -> float:
    """The most that the memory limit of a machine can be, as a fraction of its RAM: all the RAM and all of its swap (so it
    depends on the swap that the machine has: 1 without swap). MAX_MEMORY if the sizes are not known."""
    if not ram_total:
        return MAX_MEMORY
    return round(1.0 + (swap_total or 0) / ram_total, 4)


def local_memory_fraction() -> float | None:
    """The fraction of the RAM that the rows of the local pool may use because of the limit set by the user (not over what the
    RAM and the swap of this machine allow), or None."""
    value = effective("memory", this_machine())
    if value is None:
        return None
    try:
        import psutil  # pylint: disable=import-outside-toplevel
        return min(float(value), max_memory(psutil.virtual_memory().total, psutil.swap_memory().total))
    except Exception:  # pylint: disable=broad-except
        return float(value)


def node_limits(node: str) -> dict[str, float | int | None]:
    """What applies to the machine `node`: a dict with `cpu` and `memory`."""
    return dict(cpu=effective("cpu", node), memory=effective("memory", node))


def publish(run: str) -> None:
    """With ray, write the limits that apply to each node in the file of its gate folder (see :mod:`enb.tables._ram_gate`),
    for the rows of the run with the token `run`. It does nothing if ray is not in use. Call it from a thread: it waits for
    the nodes."""
    import enb  # pylint: disable=import-outside-toplevel
    import enb.parallel._ray  # pylint: disable=import-outside-toplevel
    if not enb.parallel._ray.is_ray_enabled():
        return
    try:
        import ray  # pylint: disable=import-outside-toplevel
        from ray.util.scheduling_strategies import NodeAffinitySchedulingStrategy  # pylint: disable=import-outside-toplevel
        write = ray.remote(num_cpus=0)(_write_in_node)
        names = enb.parallel._ray.cluster_node_names()
        pending = []
        for node in ray.nodes():
            if not node.get("Alive"):
                continue
            head = node.get("NodeManagerAddress") == enb.parallel._ray.own_node_ip()
            name = this_machine() if head else names.get(node.get("NodeManagerAddress"), node.get("NodeManagerHostname"))
            pending.append(write.options(scheduling_strategy=NodeAffinitySchedulingStrategy(
                node_id=node["NodeID"], soft=False)).remote(run, node_limits(name)))
        ray.get(pending, timeout=30)
    except Exception as ex:  # pylint: disable=broad-except
        enb.logger.debug(f"The limits could not be sent to the nodes: {ex!r}")


def _write_in_node(run: str, limits: dict[str, float | int | None]) -> None:
    """In a node: write the limits for the rows of `run` in the gate folder."""
    import enb.tables._ram_gate  # pylint: disable=import-outside-toplevel
    folder = enb.tables._ram_gate.gate_folder()
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, FILE_NAME)
    with open(path + ".tmp", "w") as limits_file:
        json.dump(dict(limits, run=run, time=time.time()), limits_file)
    os.replace(path + ".tmp", path)


class _Cache:
    """What a node read from its file, and when."""
    read: dict[str, tuple[float, dict]] = {}


def read_in_node(folder: str, run: str) -> dict[str, float | int | None]:
    """In a node: the limits in the file of the gate `folder` for the rows of `run` (`cpu` and `memory`; None if there is
    none)."""
    now = time.monotonic()
    cached = _Cache.read.get(folder)
    if cached is None or now - cached[0] > CACHE_SECONDS:
        try:
            with open(os.path.join(folder, FILE_NAME)) as limits_file:
                data = json.load(limits_file)
        except (OSError, ValueError):
            data = {}
        _Cache.read[folder] = cached = (now, data)
    data = cached[1]
    if data.get("run") != run:
        return dict(cpu=None, memory=None)
    return dict(cpu=data.get("cpu"), memory=data.get("memory"))
