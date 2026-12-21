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
import sys
import threading
import time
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


def _console(hosted: bool) -> rich.console.Console:
    """The console of the boxes of `enb run`. On its own screen, the standard output goes to the transcript (see
    :mod:`enb._console.hosted`), so the box is drawn on the output that the process was started with."""
    return rich.console.Console(file=sys.__stdout__ if hosted else None, color_system=terminal.color_system())


class RunBox:
    """The box of `enb run` before the first stage: use :meth:`start`, :meth:`update` as the steps go, and
    :meth:`finish` when the stage starts or something fails (also if the box was not started: it is idempotent)."""

    def __init__(self, title: str, nodes: Iterable[Mapping[str, Any]] = (), hosted: bool = False) -> None:
        #: True if `enb run` owns the screen: the box is drawn on it and left there, for the stage to draw over it
        self.hosted = hosted
        self.data = dict(kind="run", title=title, container="checking", nodes=[dict(node) for node in nodes])
        #: False if the verbosity does not ask for the box (the warnings that it would hold are then logged)
        self.shown = enb.logger.is_wanted(enb.logger.level_verbose)
        self._live = None
        self._finished = False

    def start(self) -> None:
        """Start drawing the box in place, if the output is a terminal."""
        if not self.shown or self._live is not None:
            return
        console = _console(self.hosted)
        if console.is_terminal:
            self._live = rich.live.Live(boxes.box(self.data), console=console, auto_refresh=False,
                                        transient=not self.hosted)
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


class ReportsBox:
    """The box that `enb run` draws after the last stage while it builds the reports: the stages, all done with the time that
    each took, and under them a checklist with a row per report (a bar of the build, estimated with the time of the last one;
    the reports that are up to date are not built). When it ends, the box stays on the screen with the path of each rendered
    file. Use :meth:`start`, :meth:`event` (a function of the build, see :func:`enb.reports.build_reports`) and :meth:`finish`."""

    def __init__(self, project_dir: str, stages: Iterable[Mapping[str, Any]], names: Iterable[str],
                 hosted: bool = False) -> None:
        #: True if `enb run` owns the screen: the box is drawn on it, and written again once it is given back
        self.hosted = hosted
        self.project_dir = project_dir
        self.data = dict(kind="startup", title="enb", project_path=project_dir, expanded=True, stages=[dict(s) for s in stages],
                         steps_title="Reports", steps=[dict(kind="step", label=name, detail="waiting", state="planned",
                                                            seconds=None, runs=0) for name in names])
        self.shown = enb.logger.is_wanted(enb.logger.level_verbose)
        self._live = None
        self._lock = threading.Lock()
        self._started: dict[str, tuple[float, float | None]] = {}
        self._ticker: threading.Thread | None = None
        self._stop = threading.Event()

    def _step(self, name: str) -> dict[str, Any]:
        return next(step for step in self.data["steps"] if step["label"] == name)

    def _view(self) -> dict[str, Any]:
        """The data to draw: if the rows of the reports do not fit in the terminal (a live box taller than the screen is drawn
        again and again), the reports that are up to date become one row that counts them."""
        if self._live is None:
            return self.data
        room = self._live.console.height - len(self.data["stages"]) - 8
        steps = self.data["steps"]
        if len(steps) <= room:
            return self.data
        quiet = [step for step in steps if step["state"] == "done" and str(step.get("detail", "")).startswith("up to date")]
        if len(quiet) < 2:
            return self.data
        shown = [step for step in steps if step not in quiet]
        shown.append(dict(kind="step", label=f"{len(quiet)} reports", state="done", detail="up to date", seconds=None, runs=1))
        return dict(self.data, steps=shown)

    def _draw(self) -> None:
        if self._live is not None:
            self._live.update(boxes.box(self._view()), refresh=True)

    def start(self) -> None:
        """Start drawing in place, if the output is a terminal (the box is kept at the end), and refresh the bars."""
        if not self.shown or self._live is not None:
            return
        console = _console(self.hosted)
        if console.is_terminal:
            self._live = rich.live.Live(boxes.box(self.data), console=console, auto_refresh=False, transient=self.hosted)
            self._live.start(refresh=True)
            self._ticker = threading.Thread(target=self._tick, daemon=True)
            self._ticker.start()

    def _tick(self) -> None:
        while not self._stop.wait(0.5):
            with self._lock:
                now = time.time()
                for name, (started, previous) in self._started.items():
                    step = self._step(name)
                    step["seconds"] = now - started
                    step["fraction"] = min(0.95, (now - started) / previous) if previous else None
                self._draw()

    def event(self, name: str, state: str, info: Mapping[str, Any]) -> None:
        """What the build of the report `name` does (called from the threads of :func:`enb.reports.build_reports`)."""
        with self._lock:
            step = self._step(name)
            if state == "running":
                self._started[name] = (time.time(), info.get("previous"))
                step.update(state="running", detail="building", seconds=0.0, runs=1,
                            fraction=0.0 if info.get("previous") else None)
            else:
                self._started.pop(name, None)
                result = info["result"]
                where = ", ".join(os.path.relpath(p, self.project_dir) for p in result.pdfs)
                # a report that failed keeps its empty box (a checked one would say that it is done)
                step.update(state="planned" if state == "failed" else "done", fraction=None, runs=1, seconds=info.get("seconds"),
                            detail=("up to date: " if state == "up to date" else "FAILED: " if state == "failed" else "")
                            + (where or "; ".join(result.messages[-1:])))
            self._draw()

    def write(self) -> None:
        """Write the box, as it ended, to the terminal (after `enb run` gave its screen back)."""
        _console(False).print(boxes.box(self.data))

    def finish(self) -> None:
        """Stop drawing; where the box was not drawn in place, print it now."""
        self._stop.set()
        if self._live is not None:
            with self._lock:
                self._draw()
                self._live.stop()
        elif self.shown:
            boxes.log_box(self.data, enb.logger.level_verbose)
