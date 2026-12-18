#!/usr/bin/env python3
"""The box that `enb run` shows while it prepares the first stage: one box, redrawn in place, for the container and the
machines of the cluster, instead of a message per step. When the stage starts it is cleared from the screen, so that no box of it is left
behind: the progress of the stage shows the machines live. What it said that is not there (the machines that do not
answer) is then logged as warnings.

It is shown from `-v`, like the progress box. Where the output is not a terminal it is printed once, when the stage
starts.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/17"

import glob
import os
import socket
import threading
from typing import TYPE_CHECKING

import rich.console
import rich.live

import enb
from enb._console import boxes, terminal

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from typing import Any


#: What a machine runs to tell its CPUs, the bytes of its RAM and its NVIDIA GPUs, one number per line
HARDWARE_PROBE = "nproc; awk '/MemTotal/ {print $2 * 1024}' /proc/meminfo; ls /dev/nvidia[0-9]* 2>/dev/null | wc -l"
#: Seconds that a machine has to answer the probe
PROBE_TIMEOUT_SECONDS = 20


def parse_hardware(output: str) -> dict[str, int] | None:
    """The `cpus`, `ram` (bytes) and `gpus` that the output of HARDWARE_PROBE tells, or None if it does not."""
    try:
        cpus, ram, gpus = (int(float(line)) for line in output.split()[:3])
    except ValueError:
        return None
    return dict(cpus=cpus, ram=ram, gpus=gpus)


def local_hardware() -> dict[str, int]:
    """The CPUs, RAM (bytes) and NVIDIA GPUs of this machine."""
    try:
        ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError):
        ram = 0
    gpus = len(glob.glob("/dev/nvidia[0-9]*"))
    return dict(cpus=os.cpu_count() or 0, ram=ram, gpus=gpus)


def probe_nodes(remote_cluster: enb.parallel._cluster.Cluster, absent: Iterable[str] = ()) -> dict[str, dict[str, int]]:
    """The hardware of the remote machines of a cluster, by their address, asked by ssh in parallel. Those that do not
    answer (or are in `absent`) are not in the result."""
    found = {}

    def probe(node: enb.parallel._cluster.ClusterNode) -> None:
        try:
            status, output = enb.parallel._cluster.run_ssh(node, HARDWARE_PROBE)
            hardware = parse_hardware(output) if status == 0 else None
            if hardware:
                found[node.address] = hardware
        except Exception as ex:  # pylint: disable=broad-except
            enb.logger.debug(f"Cannot read the hardware of {node.address}: {ex!r}")

    threads = [threading.Thread(target=probe, args=(node,), daemon=True) for node in remote_cluster.nodes
               if node.address not in absent]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(PROBE_TIMEOUT_SECONDS)
    return found


def node_data(remote_cluster: enb.parallel._cluster.Cluster | None) -> list[dict[str, Any]]:
    """The machines of a cluster for the data of the box (see :mod:`enb._console.boxes`): the head first."""
    if remote_cluster is None:
        return []
    head = getattr(remote_cluster, "head_node", None)
    machines = [dict(name=socket.gethostname(), head=True, cpus=getattr(head, "cpu_limit", None),
                     ram_floor=getattr(head, "ram_floor", None), datasets=getattr(head, "pattern", ".*"), note=None,
                     hardware=local_hardware())]
    machines += [dict(name=node.address, head=False, cpus=node.cpu_limit, ram_floor=node.ram_floor,
                      datasets=node.pattern, note=None, hardware=None) for node in remote_cluster.nodes]
    return machines


class RunBox:
    """The box of `enb run` before the first stage: use :meth:`start`, :meth:`update` as the steps go, and
    :meth:`finish` when the stage starts or something fails (also if the box was not started: it is idempotent)."""

    def __init__(self, title: str, nodes: Iterable[Mapping[str, Any]] = ()) -> None:
        self.data = dict(kind="run", title=title, container="checking", nodes=[dict(node) for node in nodes])
        #: False if the verbosity does not ask for the box (the warnings that it would hold are then logged)
        self.shown = enb.logger.is_wanted(enb.logger.level_verbose)
        self._live = None
        self._finished = False

    def start(self) -> None:
        """Start drawing the box in place, if the output is a terminal."""
        if not self.shown or self._live is not None:
            return
        console = rich.console.Console(color_system=terminal.color_system())
        if console.is_terminal:
            self._live = rich.live.Live(boxes.box(self.data), console=console, auto_refresh=False, transient=True)
            self._live.start(refresh=True)

    def update(self, container: str | None = None, notes: Mapping[str, str] | None = None,
               progress: float | None = None, hardware: Mapping[str, Mapping[str, int]] | None = None) -> None:
        """Change what the container is doing (`progress` is how much of its build is done, from 0 to 1), the notes of
        the machines (name -> text) and/or their hardware (name -> `cpus`, `ram` and `gpus`)."""
        if container is not None:
            self.data["container"] = container
            self.data["container_progress"] = progress
        for node in self.data["nodes"]:
            if notes and node["name"] in notes:
                node["note"] = notes[node["name"]]
            if hardware and node["name"] in hardware:
                node["hardware"] = dict(hardware[node["name"]])
        if self._live is not None:
            self._live.update(boxes.box(self.data), refresh=True)

    def say(self, text: str) -> None:
        """Add a line about what `enb run` does (it is a row of the box; when a live box is cleared, it is logged)."""
        self.data.setdefault("messages", []).append(text)
        if self._live is not None:
            self._live.update(boxes.box(self.data), refresh=True)

    def finish(self) -> None:
        """The box drawn in place is cleared (what it noted about machines that do not answer is logged as warnings).
        Where it was not drawn in place, it is printed now."""
        if self._finished:
            return
        self._finished = True
        if self._live is not None:
            self._live.stop()
            for message in self.data.get("messages", []):
                enb.logger.verbose(f"enb run: {message}")
            for node in self.data["nodes"]:
                if node.get("note"):
                    enb.logger.warn(f"enb cluster: {node['name']} {node['note']}.")
        elif self.shown:
            boxes.log_box(self.data, enb.logger.level_verbose)
