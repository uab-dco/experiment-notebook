#!/usr/bin/env python3
"""The settings of a run, as an object that reports itself.

``enb.settings()`` returns a :class:`Settings`: what the run will use (paths, datasets and their cohorts, computing
limits, run switches). ``print(enb.settings())`` shows a short summary, ``.as_dict()`` gives the same as data. With
``-v`` (verbose) or more, enb shows it in a box (see :mod:`enb._console.boxes`), together with the machines of the
cluster if there is one, once, before the first table is computed.

Paths are shown as they will be used, relative to the project root when they are inside it (or as `~/...` when they
are in the home folder outside of it), and no host or user names are included, so the summary can be pasted
in a report or a bug report as it is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import os
import sys
import threading

import multiprocess

import enb
from enb import _platform
from enb.config import options

if TYPE_CHECKING:
    from typing import Any

_lock = threading.Lock()
_shown = False


def _memory_text(limit: "Any") -> str:
    from enb._console import boxes  # pylint: disable=import-outside-toplevel
    return boxes.memory_text(limit)


def _display(path: object) -> str:
    """The path as it will really be used, in a form that is safe to paste in a report: relative to the project root
    if it is inside it; `~/...` if it is outside it but inside the home folder (so the user name is never shown);
    otherwise absolute (the home of any other user is shown as `/home/<user>`).

    A relative path is relative to the working dir, as everywhere else (that is the project root for the scripts,
    see `enb.config.options.project_root`, and the folder where `enb` was run for the `enb` command).
    """
    if not path:
        return str(path)
    try:
        full = os.path.realpath(os.path.abspath(os.path.expanduser(str(path))))
        root = os.path.realpath(os.getcwd() if enb.is_enb_cli else options.project_root)
        home = os.path.realpath(os.path.expanduser("~"))
        for base, prefix in ((root, ""), (home, "~")):
            if full == base or full.startswith(base.rstrip(os.sep) + os.sep):
                relative = os.path.relpath(full, base)
                if prefix:
                    return prefix if relative == "." else os.path.join(prefix, relative)
                return relative
        full = _platform.familiar_path(full)
        parts = full.split(os.sep)
        if len(parts) > 2 and parts[1] in ("home", "Users"):
            parts[2] = "<user>"
        return os.sep.join(parts)
    except (ValueError, TypeError, OSError):
        return str(path)


_relative = _display

#: Files counted at most in a dataset folder when no stage declares a dataset (the count is then "N+")
FOLDER_COUNT_LIMIT = 100000


def _folder_counts(folder: str) -> dict[str, int | None]:
    """What there is in a dataset folder that no stage declares: `{"files": N}` with the number of files in it (at most
    `FOLDER_COUNT_LIMIT`; `-N` is "N or more"), or `{"not found": 0}` if it is not a folder."""
    if not os.path.isdir(folder):
        return {"not found": 0}
    count = 0
    for _, _, names in os.walk(folder):
        count += len(names)
        if count >= FOLDER_COUNT_LIMIT:
            return {"files": -FOLDER_COUNT_LIMIT}
    return {"files": count}


def _sizes(paths: "Any") -> int | None:
    """Total size in bytes of the files `paths` (those that cannot be read count nothing)."""
    total = 0
    for path in paths:
        try:
            total += os.path.getsize(path)
        except OSError:
            pass
    return total


def _folder_size(folder: str) -> int | None:
    """Size in bytes of the files in a folder, looking at the same files that `_folder_counts` counts."""
    if not os.path.isdir(folder):
        return None
    total, count = 0, 0
    for base, _, names in os.walk(folder):
        total += _sizes(os.path.join(base, name) for name in names)
        count += len(names)
        if count >= FOLDER_COUNT_LIMIT:
            break
    return total


def counts_text(counts: dict[str, int | None]) -> str:
    """The text for the cohorts of a dataset and their number of files: `3 files`, `scenes 2, masks 1`, `not found`;
    `all files` if they are not known."""
    if list(counts.values()) == [None]:
        return "all files"
    parts = []
    for name, count in counts.items():
        if name == "files":
            parts.append(f"{abs(count):,}{'+' if count < 0 else ''} file{'' if count == 1 else 's'}")
        elif count == 0 and name == "not found":
            parts.append("folder not found")
        else:
            parts.append(f"{name} {count}")
    return ", ".join(parts)


class Settings:
    """A snapshot of the settings of the run (see the module documentation)."""

    def __init__(self) -> None:
        self.sections = self._collect()

    @staticmethod
    def _datasets() -> list[tuple[str, dict[str, int], int | None, str]]:
        """One `(root, {cohort: files}, bytes, cohorts)` item per dataset declared so far, with the size in bytes of its
        files (None if it is not known) and `all` or the names of the cohorts that `--cohort` chose; unreadable ones are
        reported as such."""
        found = []
        for dataset in list(enb._stages._registry["datasets"]):  # pylint: disable=protected-access
            try:
                cohorts = dataset.active_cohorts()
                counts = {cohort.name: len(cohort.abspaths()) for cohort in cohorts}
                size = _sizes(path for cohort in cohorts for path in cohort.abspaths())
            except Exception as ex:  # pylint: disable=broad-except
                counts, size = {f"(error: {ex})": 0}, None
            found.append((_relative(dataset.root), counts, size, ",".join(options.cohort) if options.cohort else "all"))
        return found

    def _collect(self) -> dict[str, Any]:
        sections = {}
        stage = os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] else ""
        sections["stage"] = stage or "interactive"
        sections["project"] = _relative(options.project_root) if _relative(options.project_root) != "." else "."
        datasets = self._datasets()
        if datasets:
            sections["datasets"] = {root: counts for root, counts, _, _ in datasets}
            sections["dataset_sizes"] = {root: size for root, _, size, _ in datasets}
            sections["dataset_cohorts"] = {root: cohorts for root, _, _, cohorts in datasets}
        else:
            folder = _relative(options.base_dataset_dir)
            sections["datasets"] = {folder: _folder_counts(options.base_dataset_dir)}
            sections["dataset_sizes"] = {folder: _folder_size(options.base_dataset_dir)}
            sections["dataset_cohorts"] = {folder: ",".join(options.cohort) if options.cohort else "all"}
        sections["persistence"] = dict(
            folder=_relative(options.persistence_dir), save_period_s=options.save_period)
        sections["outputs"] = dict(plots=_relative(options.plot_dir) if hasattr(options, "plot_dir") else None,
                                   analysis=_relative(options.analysis_dir))
        sections["computing"] = dict(
            cpu_limit=options.cpu_limit if options.cpu_limit else "all",
            memory_limit=options.ram_fraction if options.ram_fraction is not None else options.memory_limit,
            cluster=_relative(options.ssh_cluster_csv_path) if options.ssh_cluster_csv_path else "none")
        sections["run"] = dict(
            quick=options.quick or "off",
            force=bool(options.force),
            render_only=bool(options.no_new_results),
            cohort=",".join(options.cohort) if options.cohort else "all")
        return sections

    def as_dict(self) -> dict[str, Any]:
        """The settings as a dictionary of sections (a copy)."""
        return {name: (dict(value) if isinstance(value, dict) else value) for name, value in self.sections.items()}

    def lines(self) -> list[str]:
        """The summary, as a list of lines."""
        s = self.sections
        lines = ["enb settings"]

        def row(label: str, text: str) -> None:
            lines.append(f"  {label:<13}{text}")

        row("stage", s["stage"])
        row("project", s["project"])
        for root, counts in s["datasets"].items():
            row("datasets", f"{root}: {counts_text(counts)}")
        row("persistence", f"{s['persistence']['folder']} (saved every {s['persistence']['save_period_s']:g} s)")
        row("outputs", f"plots {s['outputs']['plots']}, analysis {s['outputs']['analysis']}")
        c = s["computing"]
        row("computing", f"CPUs {c['cpu_limit']}, memory limit {_memory_text(c['memory_limit'])}, cluster {c['cluster']}")
        r = s["run"]
        row("run", f"quick {r['quick']}, force {'yes' if r['force'] else 'no'}, "
                   f"render only {'yes' if r['render_only'] else 'no'}, cohort {r['cohort']}")
        return lines

    def __str__(self) -> str:
        return "\n".join(self.lines())

    def __repr__(self) -> str:
        return f"Settings({self.as_dict()!r})"


def settings() -> Settings:
    """The :class:`Settings` of the run right now."""
    return Settings()


_cache: dict = {}


def _signature() -> tuple:
    """What the settings read, cheaply: the settings are collected again (the datasets are counted) only if it changes."""
    names = ("project_root", "base_dataset_dir", "persistence_dir", "save_period", "plot_dir", "analysis_dir",
             "cpu_limit", "memory_limit", "ram_fraction", "ssh_cluster_csv_path", "quick", "force", "no_new_results",
             "cohort")
    datasets = tuple((id(dataset), tuple(cohort.name for cohort in dataset.active_cohorts()))
                     for dataset in list(enb._stages._registry["datasets"]))  # pylint: disable=protected-access
    return tuple(str(getattr(options, name, None)) for name in names) + (datasets,)


def current_dict() -> dict[str, Any]:
    """The settings as a dictionary (see `Settings.as_dict`) that follows `enb.config.options`: it is collected again
    only when what it reads changes, so that it is cheap to ask for it every time that a box is drawn."""
    try:
        signature = _signature()
    except Exception:  # pylint: disable=broad-except
        signature = None
    with _lock:
        if signature is None or _cache.get("signature") != signature:
            _cache.update(signature=signature, value=settings().as_dict())
        return _cache["value"]


def live_box_is_shown() -> bool:
    """True if the box of the settings is drawn above the progress of the tables, and so it is not written to the log
    (it is drawn again whenever the progress is, so that it follows the options): with `-v` or more, if the progress is
    live in a terminal."""
    from enb._console import screen  # pylint: disable=import-outside-toplevel
    from enb._console.progress import is_progress_enabled  # pylint: disable=import-outside-toplevel
    return (enb.logger.is_wanted(enb.logger.level_verbose) and is_progress_enabled()
            and bool(options.force_live_progress or sys.stdout.isatty() or screen.current().active))


#: The machines of the cluster as the live box drew them last, for the box that ends the stage
last_nodes: list[dict] = []
#: What each machine did in the tables of the stage, by name, for the box that ends it (see `add_summary`)
last_summary: dict[str, dict] = {}


def add_summary(entries: list[dict], seconds: float) -> None:
    """Add what the machines did in a table that took `seconds` (`entries`: see `TableProgress.summary`) to what they did
    in the stage: the rows they computed, the time of the tables and the averages of the CPU and the workers, weighted
    by the time of each table."""
    with _lock:
        for entry in entries:
            total = last_summary.setdefault(entry["name"], dict(head=entry["head"], rows=0, seconds=0.0, cpu=0.0,
                                                                  cpu_seconds=0.0, jobs=0.0, jobs_seconds=0.0))
            total["rows"] += entry.get("rows") or 0
            total["seconds"] += seconds
            if entry.get("cpu") is not None:
                total["cpu"] += entry["cpu"] * seconds
                total["cpu_seconds"] += seconds
            if entry.get("jobs") is not None:
                total["jobs"] += entry["jobs"] * seconds
                total["jobs_seconds"] += seconds


def final_nodes() -> list[dict]:
    """The machines of `last_nodes` with, in `final`, what each did in the stage: the averages of its `workers` and `cpu` (a
    fraction, or None), the `rows` it computed and the rows per second (`speed`, or None)."""
    nodes = []
    for node in last_nodes:
        total = last_summary.get(node["name"])
        final = None
        if total is not None:
            final = dict(workers=total["jobs"] / total["jobs_seconds"] if total["jobs_seconds"] else None,
                         cpu=total["cpu"] / total["cpu_seconds"] if total["cpu_seconds"] else None,
                         rows=total["rows"], speed=total["rows"] / total["seconds"] if total["seconds"] and total["rows"] else None)
        nodes.append(dict(node, final=final))
    return nodes


def _finished(stages: list[dict]) -> list[dict]:
    """The stages of the plan at the end of the run: the current one is done, unless it failed."""
    if enb._stages._failed[0]:  # pylint: disable=protected-access
        return stages
    return [dict(stage, state="done", fraction=1.0) if stage["state"] == "current" else stage for stage in stages]


def show_final() -> None:
    """When the stage ends, and its progress was drawn live (see `live_box_is_shown`), write the box of the settings once
    with everything that the stage did (the live one is cleared with each table): the stages and steps checked, with
    their times."""
    if enb.parallel._ray.is_parallel_process() or multiprocess.parent_process() is not None:
        return
    from enb._console import screen  # pylint: disable=import-outside-toplevel
    shown = live_box_is_shown()  # asked before the screen is given back: then the terminal is no longer the live one
    screen.stop_screen()  # the terminal is given back, with the log written to it
    try:
        if not shown:
            return
        from enb._console import plan  # pylint: disable=import-outside-toplevel
        if not enb._stages._failed[0] and plan.run_continues():  # pylint: disable=protected-access
            return  # `enb run` goes on: the one box that ends the run is drawn by the last thing that it does
        stages = _finished(plan.stage_plan())
        # the stages are the summary of the experiment: the tables are below them only if a single stage was run
        single = sum(stage["state"] in ("done", "current") for stage in stages) == 1
        steps = [dict(step, fraction=1.0 if step["state"] == "done" else step.get("fraction"))
                 for step in enb._console.steps.steps()] if single else []
        if not stages and not steps and not final_nodes():
            return  # nothing to say (e.g. the process of `enb run` itself)
        enb._console.boxes.log_box(
            dict(kind="startup", settings=current_dict(), stages=stages, steps=steps, steps_title="Tables",
                 expanded=True, nodes=final_nodes(), project_path=plan.project_path()), enb.logger.level_verbose)
    except Exception as ex:  # pylint: disable=broad-except
        enb.logger.debug(f"Cannot show the final box of the stage: {ex!r}")


def show_once() -> None:
    """With `-v` or more, show the box of the settings the first time that this is called in the main process, unless
    the progress shows it (see `live_box_is_shown`). Call it once ray is started, if it is used."""
    global _shown  # pylint: disable=global-statement
    if enb.parallel._ray.is_parallel_process() or multiprocess.parent_process() is not None:
        return  # a worker, e.g. of a table that a column function computes
    with _lock:
        if _shown:
            return
        _shown = True
    from enb._console import plan  # pylint: disable=import-outside-toplevel
    level = enb.logger.level_verbose
    if not enb.logger.is_wanted(level) or live_box_is_shown():
        return
    try:
        enb._console.boxes.log_box(
            dict(kind="startup", settings=settings().as_dict(), stages=plan.stage_plan(), nodes=[],
                 project_path=plan.project_path()), level)
    except Exception as ex:  # pylint: disable=broad-except
        enb.logger.debug(f"Cannot show the settings of the run: {ex!r}")
