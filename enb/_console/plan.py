#!/usr/bin/env python3
"""The plan of the stages of an `enb run`, as the stage that runs knows it.

`enb run` tells every stage script which stages it runs, in order, and which one the script is, in two environment
variables of the container. The box of the settings uses them to show a checklist of stages: the ones already run, the
current one and the ones that are still scheduled. A stage that is run by hand, with no such variables, knows only its
own script and the stage scripts next to it.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/17"

import os
import re
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: Comma-separated script names of the stages that this `enb run` runs, in order
STAGES_VARIABLE = "ENB_STAGES"
#: The script name of the stage that is running
STAGE_VARIABLE = "ENB_STAGE"

#: States of a stage in the plan
DONE, CURRENT, SCHEDULED, OTHER = "done", "current", "scheduled", "other"

_STAGE_RE = re.compile(r"^(?:stage|s)(\d+(?:\.\d+)?)_.+\.py$")


def stage_label(script: str) -> str | None:
    """The number of a stage script (`3.4` for `s3.4_search.py`), or None if it is not a stage script."""
    match = _STAGE_RE.match(os.path.basename(script))
    return match.group(1) if match else None


def _order(label: str) -> tuple[int, ...]:
    return tuple(int(part) for part in label.split("."))


def stage_plan(environ: Mapping[str, str] | None = None, argv0: str | None = None) -> list[dict[str, str]]:
    """The stages to show, in order: dictionaries with their `label` (the number) and `state` (DONE, CURRENT,
    SCHEDULED or OTHER). With the variables of `enb run`, the stages that it runs; without them, the stage scripts that
    are next to the running script (only the current one is known, the others are OTHER). Empty if the running script
    is not a stage, or the plan cannot be read."""
    environ = os.environ if environ is None else environ
    argv0 = argv0 if argv0 is not None else (sys.argv[0] if sys.argv else "")
    current = os.path.basename(environ.get(STAGE_VARIABLE) or argv0 or "")
    if stage_label(current) is None:
        return []
    planned = [name for name in environ.get(STAGES_VARIABLE, "").split(",") if stage_label(name)]
    if current in planned:
        position = planned.index(current)
        states = [DONE] * position + [CURRENT] + [SCHEDULED] * (len(planned) - position - 1)
    else:
        planned = _sibling_stages(argv0) or [current]
        states = [CURRENT if name == current else OTHER for name in planned]
    return [{"label": stage_label(name), "state": state} for name, state in zip(planned, states)]


def _sibling_stages(argv0: str) -> list[str]:
    """The names of the stage scripts in the folder of `argv0`, ordered by number."""
    try:
        names = [name for name in os.listdir(os.path.dirname(os.path.abspath(argv0))) if stage_label(name)]
    except OSError:
        return []
    return sorted(names, key=lambda name: (_order(stage_label(name)), name))


def plan_variables(scripts: Sequence[str], current: str) -> list[str]:
    """The `-e NAME=value` options of `<engine> run` that give the stage `current` the plan of `scripts`."""
    return ["-e", f"{STAGES_VARIABLE}={','.join(os.path.basename(script) for script in scripts)}",
            "-e", f"{STAGE_VARIABLE}={os.path.basename(current)}"]
