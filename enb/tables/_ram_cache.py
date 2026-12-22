#!/usr/bin/env python3
"""Private: keep what the nodes of a cluster learn of the RAM that the rows need (see :mod:`enb.tables._ram_gate`) from one
run to the next, so that a restart does not start the ramp-up of rows again.

`enb run` gives the head container a folder kept with the container definition of the project (the environment variable
RAM_MODEL_DIR_VARIABLE; `enb clean` removes it with the rest of it). While the head runs, a thread

- writes what the cache says in the gate folder of every node that joins the cluster, for the run of the head, and
- every SAVE_SECONDS (and when the head ends) reads what each node learned, saves it merged with the cache and gives the
  result to every node, so that each one knows what all the others learned.

Without that variable (e.g., a script that is not started by `enb run`) nothing is kept.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

from typing import TYPE_CHECKING
import atexit
import json
import os
import threading
import time

import enb

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any

#: Environment variable with the folder (of the head container) where the model is kept
RAM_MODEL_DIR_VARIABLE = "ENB_RAM_MODEL_DIR"
#: Name of the file in that folder
FILE_NAME = "ram_model.json"
#: Where the head container finds that folder
DIR_IN_CONTAINER = "/enb_ram_model"
#: Seconds between two looks for nodes that joined, and between two savings of what the nodes learned
PUSH_SECONDS = 5.0
SAVE_SECONDS = 30.0
#: Seconds that the head waits for a node to answer
NODE_TIMEOUT = 30


def cache_file() -> str | None:
    """The file where the model is kept, or None if it is not (see the module)."""
    folder = os.environ.get(RAM_MODEL_DIR_VARIABLE)
    return os.path.join(folder, FILE_NAME) if folder else None


def read() -> dict[str, Any]:
    """The model that was kept (see `merge` for its format), or an empty dict."""
    path = cache_file()
    try:
        with open(path, encoding="utf-8") as model_file:
            data = json.load(model_file)
        return data if isinstance(data, dict) else {}
    except (TypeError, OSError, ValueError):
        return {}


def write(data: dict[str, Any]) -> None:
    """Keep this model."""
    path = cache_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as model_file:
        json.dump(data, model_file)
    os.replace(path + ".tmp", path)


def merge(parts: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The model that has all that these (in the format of the weights files of the gate, see
    :func:`enb.tables._ram_gate._save_model`) know: the largest point of every size class, the most rows that were seen
    of each kind, the footprints of finished rows without repeating those that several parts have (the last ones that
    fit are kept). What an eviction asks for is not kept: it is only good for a while."""
    keys, finished, first, samples, ratios = {}, {}, set(), {}, {}
    for part in parts:
        for kind, classes in (part.get("keys") or {}).items():
            merged = keys.setdefault(kind, {})
            for size_class, point in classes.items():
                old = merged.get(size_class)
                merged[size_class] = list(point) if old is None else [max(old[0], point[0]), max(old[1], point[1])]
        for kind, count in (part.get("finished") or {}).items():
            finished[kind] = max(finished.get(kind, 0), count)
        first.update((kind, size_class) for kind, size_class in part.get("first") or [])
        for kind, classes in (part.get("ratios") or {}).items():
            for size_class, ratio in classes.items():
                ratios.setdefault(kind, {}).setdefault(size_class, []).append(ratio)
        for kind, classes in (part.get("samples") or {}).items():
            for size_class, values in classes.items():
                kept = samples.setdefault(kind, {}).setdefault(size_class, [])
                kept.extend(values)
    kept_samples = enb.tables._ram_budget.SAMPLES_KEPT
    samples = {kind: {size_class: list(dict.fromkeys(values))[-kept_samples:] for size_class, values in classes.items()}
               for kind, classes in samples.items()}
    ratios = {kind: {size_class: sum(values) / len(values) for size_class, values in classes.items()}
              for kind, classes in ratios.items()}
    return dict(keys=keys, first=[list(pair) for pair in sorted(first)], finished=finished, samples=samples, bumps={},
                ratios=ratios, kills=[])


def _install_in_node(run: str, data: dict[str, Any], learn: bool = False) -> None:
    """In a node: start the model of the rows of `run` with `data`, unless it has one. With `learn`, add what `data` knows
    to the one that it has (what the other nodes learned, so that a node that ran few rows of a kind does not take them
    for unknown)."""
    import enb.tables._ram_gate as gate  # pylint: disable=import-outside-toplevel
    folder = gate.gate_folder()
    os.makedirs(folder, mode=0o700, exist_ok=True)
    gate.remove_old_weights(folder)
    path = gate._weights_path(folder, run)  # pylint: disable=protected-access
    with gate._locked(folder):  # pylint: disable=protected-access
        if os.path.exists(path):
            if not learn:
                return
            data = merge([gate._read_json(path), data])  # pylint: disable=protected-access
        with open(path + ".tmp", "w", encoding="utf-8") as weights_file:
            json.dump(data, weights_file)
        os.replace(path + ".tmp", path)


def _read_in_node(run: str) -> dict[str, Any]:
    """In a node: what its rows of `run` learned."""
    import enb.tables._ram_gate  # pylint: disable=import-outside-toplevel
    folder = enb.tables._ram_gate.gate_folder()
    return enb.tables._ram_gate._read_json(enb.tables._ram_gate._weights_path(folder, run))  # pylint: disable=protected-access


class _Keeper(threading.Thread):
    """In the head: sends the model that was kept to the nodes and keeps what they learn (see the module)."""
    #: The only one of this process
    current = None

    def __init__(self, run: str) -> None:
        super().__init__(daemon=True, name="enb-ram-model")
        self.run_token = run
        self.initial = read()
        self.sent = set()  # ids of the ray nodes that got it
        self.stopped = threading.Event()
        self._lock = threading.Lock()

    def _nodes(self) -> list[dict[str, Any]]:
        import ray  # pylint: disable=import-outside-toplevel
        return [node for node in ray.nodes() if node.get("Alive")] if ray.is_initialized() else []

    def _on_each(self, function: Any, nodes: Sequence[dict[str, Any]], *args: Any) -> list:
        import ray  # pylint: disable=import-outside-toplevel
        from ray.util.scheduling_strategies import NodeAffinitySchedulingStrategy  # pylint: disable=import-outside-toplevel
        remote = ray.remote(num_cpus=0)(function)
        pending = [remote.options(scheduling_strategy=NodeAffinitySchedulingStrategy(node_id=node["NodeID"], soft=False))
                   .remote(self.run_token, *args) for node in nodes]
        return ray.get(pending, timeout=NODE_TIMEOUT)

    def send(self) -> None:
        """Give the model to the nodes that do not have it yet."""
        new = [node for node in self._nodes() if node["NodeID"] not in self.sent]
        if new and self.initial.get("keys"):
            self._on_each(_install_in_node, new, self.initial)
        self.sent.update(node["NodeID"] for node in new)

    def save(self) -> None:
        """Keep what the nodes know, with what was kept."""
        with self._lock:
            nodes = self._nodes()
            learned = self._on_each(_read_in_node, nodes) if nodes else []
            merged = merge([self.initial, *[part for part in learned if part]])
            if merged != self.initial and (merged["keys"] or merged["finished"]):
                write(merged)
                self.initial = merged
                # Each node learns what the others did: with few rows of its own, it would take the rows of a kind and size for
                # unknown, and reserve for them what the table says at most (min_ram_scale)
                if nodes and len(nodes) > 1:
                    self._on_each(_install_in_node, nodes, merged, True)

    def run(self) -> None:
        saved = time.monotonic()
        while not self.stopped.wait(PUSH_SECONDS):
            try:
                self.send()
                if time.monotonic() - saved >= SAVE_SECONDS:
                    saved = time.monotonic()
                    self.save()
            except Exception as ex:  # pylint: disable=broad-except
                enb.logger.debug(f"The model of the RAM of the rows could not be kept or sent: {ex!r}")

    def finish(self) -> None:
        """When the head ends: stop and keep what the nodes know now."""
        self.stopped.set()
        try:
            self.save()
        except Exception as ex:  # pylint: disable=broad-except
            enb.logger.debug(f"The model of the RAM of the rows could not be kept: {ex!r}")


def start(run: str) -> None:
    """In the head, keep the model of the rows of the run with this token (see the module). It does nothing if it is not
    to be kept, if ray is not in use or it was already started."""
    if _Keeper.current is not None or cache_file() is None:
        return
    import enb.parallel._ray  # pylint: disable=import-outside-toplevel
    if not enb.parallel._ray.is_ray_enabled():
        return
    _Keeper.current = keeper = _Keeper(run)
    keeper.start()
    atexit.register(keeper.finish)
