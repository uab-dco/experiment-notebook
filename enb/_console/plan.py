#!/usr/bin/env python3
"""The plan of the stages of an `enb run`, as the stage that runs knows it.

`enb run` tells every stage script which stages it runs, in order, and which one the script is, in two environment
variables of the container. The box of the settings uses them to show a checklist of the stages of the project: the ones already run, the
current one, the ones that are still scheduled and the ones that this run does not run (discarded). A stage that is run
by hand, with no such variables, knows only its own script: the other stage scripts next to it are shown as discarded.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/17"

import ast
import os
import re
import sys
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Any

#: Comma-separated script names of the stages that this `enb run` runs, in order
STAGES_VARIABLE = "ENB_STAGES"
#: The script name of the stage that is running
STAGE_VARIABLE = "ENB_STAGE"
#: Comma-separated `script=seconds` of the stages that `enb run` already finished, and when (seconds since the epoch) the
#: running one was started: the checklist shows how long each stage took
STAGE_TIMES_VARIABLE = "ENB_STAGE_TIMES"
STAGE_STARTED_VARIABLE = "ENB_STAGE_STARTED"
#: Absolute path of the project folder (in the host: the stage sees it as /work)
PROJECT_VARIABLE = "ENB_PROJECT"
#: "1" when `enb run` builds the reports after the last stage: they draw the one box that ends the run, so the stages do not
REPORTS_FOLLOW_VARIABLE = "ENB_REPORTS_FOLLOW"
#: What the implicit last stage (the reports) is called in the list of stages
REPORTS_LABEL = "R"
#: Epoch seconds when `enb run` started (the time of the log is counted from it)
RUN_STARTED_VARIABLE = "ENB_RUN_STARTED"

#: States of a stage in the plan
DONE, CURRENT, SCHEDULED, DISCARDED = "done", "current", "scheduled", "discarded"
#: The stages X.1, X.2, ... of a group that are all discarded are shown as X if there are at least this many
COLLAPSE_MIN = 3

_STAGE_RE = re.compile(r"^(?:stage|s)(\d+(?:\.\d+)?)_.+\.py$")


def stage_label(script: str) -> str | None:
    """The number of a stage script (`3.4` for `s3.4_search.py`), or None if it is not a stage script."""
    match = _STAGE_RE.match(os.path.basename(script))
    return match.group(1) if match else None


def stage_number(script: str) -> str:
    """The number of a stage script, as the roadmap writes it: `3.4` for `s3.4_search.py`; empty if it has none."""
    match = re.match(r"^(?:stage|s)(\d+(?:\.\d+)?)_", os.path.basename(script))
    return match.group(1) if match else ""


def stage_title(script: str) -> str:
    """The name of a stage script without its number and extension: `search` for `s1.5_search.py`."""
    return re.sub(r"^(?:stage|s)\d+(?:\.\d+)?_", "", os.path.basename(script)).removesuffix(".py")


def _order(label: str) -> tuple[int, ...]:
    return tuple(int(part) for part in label.split("."))


def run_continues(environ: Mapping[str, str] | None = None, argv0: str | None = None) -> bool:
    """True if `enb run` shows more after this stage ends (another stage runs, or the reports are built): the box that ends
    the run is then drawn once, by the last thing that it does, and not by each stage."""
    environ = os.environ if environ is None else environ
    if environ.get(REPORTS_FOLLOW_VARIABLE) == "1":
        return True
    return any(stage["state"] == SCHEDULED for stage in stage_plan(environ, argv0))


def stage_plan(environ: Mapping[str, str] | None = None, argv0: str | None = None,
               now: float | None = None) -> list[dict[str, Any]]:
    """The stages to show, in order: dictionaries with their `label` (the number) and `state` (DONE, CURRENT,
    SCHEDULED or DISCARDED). They are the stage scripts that are next to the running script, those that `enb run` runs
    (see STAGES_VARIABLE) being DONE, CURRENT or SCHEDULED and the others DISCARDED. A group of at least COLLAPSE_MIN
    stages X.* that are all discarded is one item with the label X (and `count` of them). Empty if the running script is
    not a stage, or the plan cannot be read. Each stage has its `name` (see :func:`stage_title`) and its `seconds` (see
    STAGE_TIMES_VARIABLE): what the finished ones took and what the current one has taken so far, else None; a collapsed
    group has none of them."""
    environ = os.environ if environ is None else environ
    argv0 = argv0 if argv0 is not None else (sys.argv[0] if sys.argv else "")
    current = os.path.basename(environ.get(STAGE_VARIABLE) or argv0 or "")
    if stage_label(current) is None:
        return []
    planned = [name for name in environ.get(STAGES_VARIABLE, "").split(",") if stage_label(name)]
    if current not in planned:
        planned = [current]
    position = planned.index(current)
    states = {name: DONE if index < position else CURRENT if index == position else SCHEDULED
              for index, name in enumerate(planned)}
    names = sorted(set(_sibling_stages(argv0)) | set(planned), key=lambda name: (_order(stage_label(name)), name))
    times = _read_times(environ.get(STAGE_TIMES_VARIABLE, ""))
    try:
        started = float(environ.get(STAGE_STARTED_VARIABLE, ""))
    except ValueError:
        started = None
    now = time.time() if now is None else now
    seconds = {name: times.get(name) if states.get(name) == DONE else None for name in names}
    if started is not None:
        seconds[current] = max(0.0, now - started)
    folder = os.path.dirname(os.path.abspath(argv0))
    from enb._console import estimate  # pylint: disable=import-outside-toplevel
    fractions = estimate.stage_fractions({name: os.path.join(folder, name) for name in names})
    stages = [{"label": stage_label(name), "state": states.get(name, DISCARDED), "seconds": seconds.get(name),
               "name": stage_title(name), "description": describe_stage(os.path.join(folder, name)),
               "fraction": 1.0 if states.get(name) == DONE else fractions.get(name)}
              for name in names]
    if environ.get(REPORTS_FOLLOW_VARIABLE) == "1":  # the reports are the last, implicit stage of the run
        stages.append({"label": REPORTS_LABEL, "state": SCHEDULED, "seconds": None, "name": "reports",
                       "description": "Build the documents of report/ whose inputs changed.", "fraction": None})
    return _collapse(stages)


_descriptions: dict[tuple[str, float], str | None] = {}


def describe_stage(path: str) -> str | None:
    """The first line of the docstring of the stage script `path`, which says what the stage does (None if it has no
    docstring or it cannot be read). It is remembered while the file does not change."""
    try:
        key = (path, os.stat(path).st_mtime)
    except OSError:
        return None
    if key in _descriptions:
        return _descriptions[key]
    try:
        with open(path, encoding="utf-8") as file:
            docstring = ast.get_docstring(ast.parse(file.read()))
    except (OSError, SyntaxError, ValueError):
        docstring = None
    found = next((line.strip() for line in (docstring or "").splitlines() if line.strip()), None)
    _descriptions[key] = found
    return found


def _read_times(text: str) -> dict[str, float]:
    times = {}
    for item in text.split(","):
        name, _, value = item.partition("=")
        try:
            times[name] = float(value)
        except ValueError:
            pass
    return times


def _mean(values: list[float | None]) -> float | None:
    """The mean of the values, or None if one of them is not known."""
    return None if not values or any(value is None for value in values) else sum(values) / len(values)


def _collapse(stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The stages with each group of COLLAPSE_MIN or more discarded ones of the same number X shown as one (`X`)."""
    groups: dict[str, list[dict[str, str]]] = {}
    for stage in stages:
        groups.setdefault(stage["label"].split(".")[0], []).append(stage)
    collapsed, done = [], set()
    for stage in stages:
        group = stage["label"].split(".")[0]
        members = groups[group]
        if len(members) >= COLLAPSE_MIN and all(member["state"] == DISCARDED for member in members):
            if group not in done:
                done.add(group)
                collapsed.append({"label": group, "state": DISCARDED, "seconds": None, "name": None, "description": None,
                                  "fraction": _mean([member.get("fraction") for member in members]),
                                  "count": len(members)})
        else:
            collapsed.append(stage)
    return collapsed


def _sibling_stages(argv0: str) -> list[str]:
    """The names of the stage scripts in the folder of `argv0`, ordered by number."""
    try:
        names = [name for name in os.listdir(os.path.dirname(os.path.abspath(argv0))) if stage_label(name)]
    except OSError:
        return []
    return sorted(names, key=lambda name: (_order(stage_label(name)), name))


def plan_variables(scripts: Sequence[str], current: str, project_dir: str | None = None) -> list[str]:
    """The `-e NAME=value` options of `<engine> run` that give the stage `current` the plan of `scripts` and, if it is
    given, the path of the project folder."""
    return ["-e", f"{STAGES_VARIABLE}={','.join(os.path.basename(script) for script in scripts)}",
            "-e", f"{STAGE_VARIABLE}={os.path.basename(current)}",
            *(["-e", f"{PROJECT_VARIABLE}={os.path.abspath(project_dir)}"] if project_dir else [])]


def project_path(environ: Mapping[str, str] | None = None) -> str:
    """The absolute path of the project folder: the one that `enb run` says, else the working folder."""
    environ = os.environ if environ is None else environ
    return environ.get(PROJECT_VARIABLE) or os.getcwd()


def run_started(environ: Mapping[str, str] | None = None) -> float | None:
    """The epoch time at which `enb run` started, as it told the stage, or None."""
    try:
        return float((os.environ if environ is None else environ).get(RUN_STARTED_VARIABLE))
    except (TypeError, ValueError):
        return None


def timing_variables(times: Mapping[str, float], started: float, run_started: float | None = None) -> list[str]:
    """The `-e NAME=value` options of `<engine> run` that tell a stage how long the stages `times` (script name ->
    seconds) took and that it starts at `started` (seconds since the epoch)."""
    return ["-e", f"{STAGE_TIMES_VARIABLE}={','.join(f'{os.path.basename(name)}={seconds:.3f}' for name, seconds in times.items())}",
            "-e", f"{STAGE_STARTED_VARIABLE}={started:.3f}",
            *(["-e", f"{RUN_STARTED_VARIABLE}={run_started:.3f}"] if run_started else [])]
