#!/usr/bin/env python3
"""How far along each stage and table of a project are, estimated without computing anything, for the live box of
`enb run`.

The estimate of a table is the rows stored in its persistence (read from the manifest of its folder, which is quick)
over the rows that it needs. How many rows it needs depends on its dataset and tasks, so it is learned: every table that
runs records the rows that it computed in a small file of the persistence folder, tied to the content of the stage
script. While the script does not change, that record is used as is and nothing has to be checked. A stage that has no
record yet (never run, or its script changed) is checked once in the background, in a low priority process that runs the
script in check mode (see :func:`enb._stages.is_check_mode`), which stops at the first table that it would compute and
reports the tables that it declared and the rows that they need, when that is known from their datasets. The check never
delays the run: it is a single process with the lowest priority and a time limit, and it can be turned off with the
option `estimate_progress`.

Everything is an estimate: a stage that does not report anything has no bar.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from typing import TYPE_CHECKING

from enb import _platform
import enb
from enb._console import plan

if TYPE_CHECKING:
    from typing import Any

#: Name of the file with the records, in the persistence folder
RECORDS_NAME = "_stage_estimates.json"
#: Name of the manifest of a persistence folder of a table (see :mod:`enb.tables._storage`)
MANIFEST_NAME = "_manifest.json"
#: Seconds that a stage may take to be checked
CHECK_TIMEOUT = 300
#: Seconds that what was read is used for (the manifests and the records change slowly)
CACHE_SECONDS = 5.0


def script_hash(path: str) -> str | None:
    """The content hash of the script (so a change in its code drops what was recorded for it), None if unreadable."""
    try:
        with open(path, "rb") as file:
            return hashlib.sha256(file.read()).hexdigest()[:16]
    except OSError:
        return None


def stored_rows(folder: str) -> int:
    """The rows in the persistence folder of a table, from its manifest (0 if it has none)."""
    try:
        with open(os.path.join(folder, MANIFEST_NAME), encoding="utf-8") as file:
            return sum(block["rows"] for block in json.load(file)["blocks"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


class Records:
    """What is known about the stages of a project: for each stage script, the hash of its content and the tables that
    it computes, with their persistence folder and the rows that they need. It is a JSON file, written atomically."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._stages: dict[str, dict[str, Any]] = {}
        self._read_at = 0.0
        self._memo: dict[tuple, tuple[float, Any]] = {}

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as file:
                self._stages = json.load(file).get("stages", {})
        except (OSError, ValueError, AttributeError):
            self._stages = {}
        self._read_at = time.monotonic()

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=os.path.dirname(self.path), suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump({"stages": self._stages}, file, indent=1)
            os.replace(temporary, self.path)
        except OSError as ex:
            enb.logger.debug(f"The estimates of the stages cannot be stored: {ex!r}")

    def entry(self, script: str, hash_: str | None) -> dict[str, Any] | None:
        """What is recorded of the stage `script` if it is for the same content (`hash_`), else None."""
        with self._lock:
            if time.monotonic() - self._read_at > CACHE_SECONDS:
                self._load()
            found = self._stages.get(os.path.basename(script))
        return found if found is not None and hash_ is not None and found.get("hash") == hash_ else None

    def record(self, script: str, hash_: str | None, tables: dict[str, dict[str, Any]], replace: bool = False) -> None:
        """Record `tables` (name -> `folder`, `expected` rows) of the stage `script`. Those of another content of the
        script are forgotten; the tables already recorded are kept unless `replace`."""
        if hash_ is None:
            return
        with self._lock:
            self._load()
            name = os.path.basename(script)
            found = self._stages.get(name)
            if found is None or found.get("hash") != hash_ or replace:
                found = {"hash": hash_, "tables": {}}
            found["tables"].update(tables)
            found["checked"] = time.time()
            self._stages[name] = found
            self._save()

    def table_fraction(self, script: str, hash_: str | None, name: str) -> float | None:
        """How much of the table `name` of the stage is stored, from 0 to 1, or None if it is not known."""
        found = self.entry(script, hash_)
        info = (found or {}).get("tables", {}).get(name)
        return None if info is None else _fraction(info)

    def fraction(self, script: str, hash_: str | None) -> float | None:
        """How much of the rows that the stage needs are stored, from 0 to 1, or None if it is not known."""
        found = self.entry(script, hash_)
        infos = [info for info in (found or {}).get("tables", {}).values() if info.get("expected")]
        if not infos:
            return None
        key = (os.path.basename(script), hash_)
        now = time.monotonic()
        with self._lock:
            memo = self._memo.get(key)
            if memo is not None and now - memo[0] < CACHE_SECONDS:
                return memo[1]
        value = sum(min(stored_rows(info["folder"]), info["expected"]) for info in infos) \
            / sum(info["expected"] for info in infos)
        with self._lock:
            self._memo[key] = (now, value)
        return value

    def needs_check(self, script: str, hash_: str | None) -> bool:
        """True if nothing is recorded for this content of the script, so it should be checked."""
        return hash_ is not None and self.entry(script, hash_) is None


def _fraction(info: dict[str, Any]) -> float | None:
    expected = info.get("expected")
    if not expected:
        return None
    return min(1.0, stored_rows(info["folder"]) / expected)


class _State:
    """What this process keeps: in the attributes of a class, not as names of the module, so that it is not part of what is
    sent to the workers (dill copies the global names of the functions that it sends, and the checker has a thread and a
    process that cannot be pickled)."""
    records: Records | None = None
    checker: _Checker | None = None
    #: The most rows that each table needed in this run (a table can be computed several times, on different rows)
    needed: dict[str, int] = {}


def records() -> Records:
    """The records of this project (in the persistence folder)."""
    path = os.path.join(os.path.abspath(enb.config.options.persistence_dir), RECORDS_NAME)
    if _State.records is None or _State.records.path != path:
        _State.records = Records(path)
    return _State.records


def enabled() -> bool:
    """True if the progress of the stages is estimated (the option `estimate_progress`)."""
    try:
        return bool(enb.config.options.estimate_progress)
    except AttributeError:
        return False


def current_script() -> str | None:
    """The path of the running stage script, None if it is not a stage."""
    name = os.environ.get(plan.STAGE_VARIABLE) or (sys.argv[0] if sys.argv else "")
    if not plan.stage_label(os.path.basename(name or "")):
        return None
    return os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), os.path.basename(name))


def record_table(name: str, folder: str | None, rows: int) -> None:
    """A table of the running stage ended: remember the rows that it needs."""
    script = current_script()
    if not enabled() or script is None or folder is None or rows <= 0:
        return
    try:
        _State.needed[name] = max(_State.needed.get(name, 0), int(rows))
        records().record(script, script_hash(script),
                         {name: {"folder": os.path.abspath(folder), "expected": _State.needed[name]}})
    except Exception as ex:  # pylint: disable=broad-except
        enb.logger.debug(f"The rows of {name} cannot be recorded: {ex!r}")


def stage_fractions(scripts: dict[str, str]) -> dict[str, float | None]:
    """The estimate of each stage (name -> path of its script)."""
    if not enabled():
        return {}
    found = {}
    for name, path in scripts.items():
        try:
            found[name] = records().fraction(path, script_hash(path))
        except Exception:  # pylint: disable=broad-except
            found[name] = None
    return found


def table_fraction(table: str) -> float | None:
    """The estimate of a table of the running stage."""
    script = current_script()
    if not enabled() or script is None:
        return None
    try:
        return records().table_fraction(script, script_hash(script), table)
    except Exception:  # pylint: disable=broad-except
        return None


# ---------------------------------------------------------------------------------------------------------------------
# The check of the stages that nothing is known about

def _lowest_priority() -> None:
    """In the check process: the lowest scheduling priority, so that the run is not slowed down."""
    try:
        os.nice(19)
    except (OSError, AttributeError):
        pass


def _low_priority_options() -> dict:
    """Options of subprocess.Popen to start a process with the lowest priority."""
    if _platform.WINDOWS:
        return dict(creationflags=subprocess.IDLE_PRIORITY_CLASS)
    return dict(preexec_fn=_lowest_priority)


class _Checker(threading.Thread):
    """Checks, one after the other and with the lowest priority, the stages that have no record."""

    def __init__(self, scripts: list[str]) -> None:
        super().__init__(daemon=True, name="enb-estimates")
        self.scripts = scripts
        self.processes: list[subprocess.Popen] = []

    def run(self) -> None:
        for script in self.scripts:
            try:
                self.check(script)
            except Exception as ex:  # pylint: disable=broad-except
                enb.logger.debug(f"The check of {script} failed: {ex!r}")

    def check(self, script: str) -> None:
        hash_ = script_hash(script)
        if not records().needs_check(script, hash_):
            return
        environment = {key: value for key, value in os.environ.items()
                       if not key.startswith("ENB_") or key in ("ENB_PROJECT",)}
        with tempfile.TemporaryDirectory() as folder:
            manifest = os.path.join(folder, "manifest.json")
            environment.update({"ENB_CHECK": "1", "ENB_REPORT_MANIFEST": manifest})
            try:
                process = subprocess.Popen([sys.executable, script], cwd=os.path.dirname(script), env=environment, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                           **_low_priority_options())
            except OSError:
                return
            self.processes.append(process)
            try:
                process.wait(timeout=CHECK_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            tables = {}
            try:
                with open(manifest, encoding="utf-8") as file:
                    for table in json.load(file).get("tables", []):
                        if table.get("expected_rows") and table.get("folder"):
                            tables[table["name"]] = {"folder": table["folder"], "expected": int(table["expected_rows"])}
            except (OSError, ValueError, KeyError, TypeError):
                pass
        # Also when nothing is known, so that it is not checked again until the script changes
        records().record(script, hash_, tables)

    def stop(self) -> None:
        """Stop the check that is running (the process ends, the rest are not started)."""
        self.scripts = []
        for process in self.processes:
            if process.poll() is None:
                process.kill()


def start_checks() -> None:
    """Start, once per process, the check of the stages of the plan that have no record (not the finished ones)."""
    if _State.checker is not None or not enabled() or plan.stage_label(os.path.basename(sys.argv[0] if sys.argv else "")) is None:
        return
    try:
        stages = plan.stage_plan()
    except Exception:  # pylint: disable=broad-except
        return
    folder = os.path.dirname(os.path.abspath(sys.argv[0]))
    scripts = []
    for stage in stages:
        if stage["state"] == plan.DONE or stage.get("count"):
            continue
        for name in _names_of(stage, folder):
            scripts.append(os.path.join(folder, name))
    scripts = [path for path in scripts if records().needs_check(path, script_hash(path))]
    if scripts:
        _State.checker = _Checker(scripts)
        _State.checker.start()


def _names_of(stage: dict[str, Any], folder: str) -> list[str]:
    """The file names of the scripts of a stage of the plan."""
    label = stage["label"]
    try:
        return [name for name in os.listdir(folder) if plan.stage_label(name) == label]
    except OSError:
        return []


def stop_checks() -> None:
    """Stop the checks, if they are running (when the stage ends)."""
    if _State.checker is not None:
        _State.checker.stop()
