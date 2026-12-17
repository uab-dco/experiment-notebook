#!/usr/bin/env python3
"""The box that `enb run` shows while it prepares the first stage: one box, redrawn in place, for the container and the
machines of the cluster, instead of a message per step. When the stage starts it stays as it is, as a record of what was
booted (the machines as configured, not their state, which the progress box of the stage shows live).

It is shown from `-v`, like the progress box. Where the output is not a terminal it is printed once, when the stage
starts.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/17"

import socket
from typing import TYPE_CHECKING

import rich.console
import rich.live

import enb
from enb._console import boxes

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from typing import Any


def node_data(remote_cluster: enb.parallel._cluster.Cluster | None) -> list[dict[str, Any]]:
    """The machines of a cluster for the data of the box (see :mod:`enb._console.boxes`): the head first."""
    if remote_cluster is None:
        return []
    head = getattr(remote_cluster, "head_node", None)
    machines = [dict(name=socket.gethostname(), head=True, cpus=getattr(head, "cpu_limit", None),
                     ram_floor=getattr(head, "ram_floor", None), datasets=getattr(head, "pattern", ".*"), note=None)]
    machines += [dict(name=node.address, head=False, cpus=node.cpu_limit, ram_floor=node.ram_floor,
                      datasets=node.pattern, note=None) for node in remote_cluster.nodes]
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
        console = rich.console.Console()
        if console.is_terminal:
            self._live = rich.live.Live(boxes.box(self.data), console=console, auto_refresh=False, transient=False)
            self._live.start(refresh=True)

    def update(self, container: str | None = None, notes: Mapping[str, str] | None = None) -> None:
        """Change what the container is doing, and/or the notes of the machines (name -> text)."""
        if container is not None:
            self.data["container"] = container
        for node in self.data["nodes"]:
            if notes and node["name"] in notes:
                node["note"] = notes[node["name"]]
        if self._live is not None:
            self._live.update(boxes.box(self.data), refresh=True)

    def finish(self) -> None:
        """The box stays as it is. Where it was not drawn in place, it is printed now."""
        if self._finished:
            return
        self._finished = True
        if self._live is not None:
            self._live.stop()
        elif self.shown:
            boxes.log_box(self.data, enb.logger.level_verbose)
