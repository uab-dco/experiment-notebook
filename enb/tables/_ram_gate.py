#!/usr/bin/env python3
"""Node-wide admission of the rows of a ray cluster: in its worker, a row waits while the memory of its node is low.

With ray, the head does not plan the RAM of the rows (see :mod:`enb.tables._ram_budget`, which does it with the local
pool): ray runs one per CPU of each node, whatever the RAM they need. Instead, all the workers of a node agree among
themselves through the files of a folder of the node (`/tmp/enb_ram_gate_<uid>`, private to its container), so that
rows are admitted one at a time:

- A row always starts if no other row is running in the node, so the computation cannot stop.
- It waits while the free space of /dev/shm is under SHM_FLOOR_FRACTION of its size.
- It waits while the available RAM of the node, minus what it is expected to need and what the running rows are still
  expected to allocate, is under the floor (a fraction of the RAM, see :func:`floor_fraction`). Each running row writes
  in its file the peak of its memory so far, so what it has not allocated yet is kept free for it.
- A machine with a `ram_floor` in the cluster CSV uses that floor instead (see :func:`_request_in_this_node`), of its
  own RAM: see :func:`_machine_headroom`.
- What a row needs is estimated like with the local pool (:class:`enb.tables._ram_budget.MemoryModel`) from the rows
  that finished in the node, and from the peaks of the running ones of its kind.
- Few rows run at once until what they need is known, a number that only grows with what is learned (see
  `_warmed_up`): rows may allocate their memory long after they start. A row of a kind (and input size) that no
  finished row had also waits SETTLE_SECONDS after another such row started.

A waiting row holds the CPU that ray gave it. So that rows that can run are not kept out, one that has waited for
:func:`patience` seconds gives up (:class:`RowDeferred`), and the head starts it again (see :func:`wait_for_rows`):
in another node, if one has a free CPU, so that it does not wait there while other nodes are idle; else behind the
rows in the queue.

Every row holds a lock on its own file while it waits or runs, which the system releases if its worker dies, so a
killed worker leaves nothing locked and is not counted.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/14"

from typing import TYPE_CHECKING
import contextlib
import json
import math
import os
import random
import socket
import stat
import sys
import tempfile
import threading
import time
import uuid

from enb import _platform
import enb
from enb.config import options
from enb.tables import _ram_budget

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from typing import Any

#: With eviction (`Tuning.ram_gate_evict`): a row of the node is killed when less than this fraction of its RAM is available
EVICT_FLOOR_FRACTION = 0.03
#: Seconds between the debug messages of a row that waits, saying what it waits for
WAIT_LOG_SECONDS = 60.0
#: Bytes per second moved to or from the swap (in and out) above which the node is thrashing: no row starts then
SWAP_ACTIVITY_LIMIT = 16 * 2 ** 20
#: Seconds over which the swap activity is measured, and seconds that it must stay over the limit for the youngest row to
#: be evicted: swapping slows all the rows (the disk is busy), so it is worth less than fewer rows
SWAP_WINDOW_SECONDS = 6.0
SWAP_EVICT_SECONDS = 20.0
#: Seconds after an eviction without another one in the node, so that the memory that it frees is seen
EVICT_COOLDOWN_SECONDS = 15.0
#: A row that started less than this ago (seconds) may not have allocated its memory yet
SETTLE_SECONDS = 2.0
#: Seconds (at random in this range) between two looks of a waiting row
POLL_SECONDS = (0.2, 0.4)
#: The free space of /dev/shm below which rows wait, as a fraction of its size
SHM_FLOOR_FRACTION = 0.05
SHM_DIR = "/dev/shm"
#: The memory of a running row is scaled up at most this many times for rows of its kind with bigger inputs, and says
#: nothing about them beyond that while no row of the kind finished
SIMILAR_SIZE_RATIO = 2.0
#: A running row writes its peak again when it grows by this much
PEAK_STEP_BYTES = 2 ** 20
#: The memory of a running row is growing if it grew by GROWTH_BYTES, or by GROWTH_FRACTION of what it held if that is
#: more, within the last enb.tables._ram_budget.RAMP_SECONDS. A row is steady after that long without growing so
GROWTH_BYTES = 64 * 2 ** 20
GROWTH_FRACTION = 0.02
#: Files with what was learned in previous runs are removed after this many seconds
OLD_WEIGHTS_SECONDS = 7 * 24 * 3600
#: Seconds that a row waits before it is handed back to the head the first time; it doubles every time, up to
#: MAX_PATIENCE_SECONDS
PATIENCE_SECONDS = 5.0
MAX_PATIENCE_SECONDS = 15.0
#: Attributes of the sys module (not globals of this module, which unpickling with dill may replace) with the ticket
#: of the row that this worker is computing, and with the name of this run in the head
TICKET_ATTRIBUTE = "_enb_ram_gate_ticket"
RUN_ATTRIBUTE = "_enb_ram_gate_run"
_WAITING, _RUNNING = ".wait", ".run"
#: Environment variable with the gate folder of a node, if it is not the default one (see :func:`gate_folder`)
GATE_FOLDER_VARIABLE = "ENB_RAM_GATE_DIR"


class RowDeferred(Exception):
    """What a row that waited for memory as long as it may returns instead of its result: it was not computed. Its
    argument is the id of the ray node where it waited (or None)."""

    @property
    def node_id(self) -> str | None:
        """The id of the ray node where the row waited, or None if not known."""
        return self.args[0] if self.args else None


#: Times that a row whose worker or machine died is started again right away (more than that, it is reported lost when the
#: rows of the table are collected, see :mod:`enb.tables._failures`)
MAX_LOST_RESTARTS = 3


def patience(deferrals: int) -> float:
    """Seconds that a row that was handed back `deferrals` times may wait this time."""
    return min(MAX_PATIENCE_SECONDS, PATIENCE_SECONDS * 2 ** min(deferrals, 16))


def floor_fraction(ram_fraction: float) -> float | None:
    """The fraction of the RAM of a node that must stay available for one more row to start, for a table with this
    `ram_fraction`: what it leaves free (nothing if it is 1 or more: the user wants the swap to be used). 0 means that
    the RAM is not looked at (only /dev/shm is). None if rows are never held back: `ram_fraction` is 0 (no limits)."""
    tuning = _ram_budget.tuning
    if not tuning.ram_gate or not ram_fraction:
        return None
    if tuning.ram_gate_floor is not None:
        return float(tuning.ram_gate_floor)
    return max(0.0, 1.0 - ram_fraction)


def machine_floors() -> dict[str, float]:
    """The floors of the machines that have their own (the `ram_floor` column of the cluster CSV): a dict node_ip ->
    fraction of the RAM, empty if there are none. They do not depend on `ram_fraction`."""
    return enb.parallel._ray.cluster_ram_floors() if _ram_budget.tuning.ram_gate else {}


def _request_in_this_node(request: dict[str, Any]) -> dict[str, Any] | None:
    """The request of a row (see `Ticket`) with the floor of the node where this process runs: that of its
    `machine_floors`, if it has one, else the one of the run. None if the row is not held back here."""
    floors = request.get("machine_floors")
    if floors:
        node = enb.parallel._ray.worker_node()
        if node and node[1] in floors:
            return dict(request, floor=floors[node[1]], of_machine=True)
    return request if request["floor"] is not None or request.get("live") else None


def run_token() -> str:
    """A name for this run of the head: what nodes learn about its rows is not used by other runs."""
    token = sys.__dict__.get(RUN_ATTRIBUTE)
    if token is None:
        token = sys.__dict__[RUN_ATTRIBUTE] = uuid.uuid4().hex
    return token


def gate_folder() -> str:
    """The folder of this node where its rows coordinate. It is not in /dev/shm, which may be what fills up. The
    environment variable GATE_FOLDER_VARIABLE of the node (of the process that starts its ray workers) replaces it, so
    that several nodes can run in the same machine (e.g., to test a cluster) without sharing their gate."""
    if os.environ.get(GATE_FOLDER_VARIABLE):
        return os.environ[GATE_FOLDER_VARIABLE]
    base = "/tmp" if not _platform.WINDOWS and os.path.isdir("/tmp") else tempfile.gettempdir()
    return os.path.join(base, f"enb_ram_gate_{_platform.user_id()}")


def _mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def _terminate_row() -> None:
    """Kill the programs that this worker runs and then the worker itself (the system releases what it holds). The row is
    computed again by the head, which sees a lost worker."""
    import psutil  # pylint: disable=import-outside-toplevel
    with contextlib.suppress(psutil.Error):
        for child in psutil.Process().children(recursive=True):
            with contextlib.suppress(psutil.Error):
                child.kill()
    _platform.kill_now(os.getpid())


def _node_memory() -> tuple[int, int]:
    """(available, total) bytes of RAM of this node, or of the cgroup of this process if it has a lower limit."""
    meter = _ram_budget.MemoryMeter()
    total = meter.host_total if meter.cgroup_limit is None else min(meter.host_total, meter.cgroup_limit)
    return _ram_budget.available_ram_bytes(), total


class _Swap:
    """What this process saw of the traffic with the swap of the node (an attribute of a class, not of the module, because
    workers may receive the module by value): `samples` are (time, bytes moved in and out so far), `since` is when the
    traffic went over SWAP_ACTIVITY_LIMIT (None if it is not over it)."""
    samples: list[tuple[float, float]] = []
    since: float | None = None
    lock = threading.Lock()


def swap_activity(now: float | None = None) -> float | None:
    """Bytes per second that the node moved to or from its swap over the last SWAP_WINDOW_SECONDS, or None if it has not been
    watched for at least a few seconds. Call it often (the rows that wait and those that run do): it is cheap."""
    import psutil  # pylint: disable=import-outside-toplevel
    now = time.monotonic() if now is None else now
    try:
        swap = psutil.swap_memory()
    except (OSError, RuntimeError):
        return None
    with _Swap.lock:
        _Swap.samples = [(t, b) for t, b in _Swap.samples if now - t <= SWAP_WINDOW_SECONDS]
        _Swap.samples.append((now, float(swap.sin + swap.sout)))
        first, last = _Swap.samples[0], _Swap.samples[-1]
        if last[0] - first[0] < 2.0:
            _Swap.since = None  # not enough watched to say (the start, or a long time without looking)
            return None
        rate = max(0.0, (last[1] - first[1]) / (last[0] - first[0]))
        if rate > SWAP_ACTIVITY_LIMIT:
            _Swap.since = now if _Swap.since is None else _Swap.since
        else:
            _Swap.since = None
        return rate


def swapping_for(now: float | None = None) -> float:
    """Seconds since the swap traffic of the node went over SWAP_ACTIVITY_LIMIT (0 if it is not over it)."""
    swap_activity(now)
    now = time.monotonic() if now is None else now
    return 0.0 if _Swap.since is None else now - _Swap.since


def _machine_headroom(floor: float) -> float:
    """Bytes that rows may still take in this machine so that `floor` (the `ram_floor` of the cluster CSV) of its RAM
    stays available. The RAM and what is available are those of the machine, also in a container (its /proc/meminfo
    is that of the machine). A container with a memory limit must also stay under it (CGROUP_TARGET_FRACTION of it,
    like the rows of the local pool), or it would swap with RAM free in the machine."""
    meter = _ram_budget.MemoryMeter()
    headroom = meter.host_available() - floor * meter.host_total
    if meter.cgroup_limit is not None:
        margin = (1 - _ram_budget.CGROUP_TARGET_FRACTION) * meter.cgroup_limit
        headroom = min(headroom, _ram_budget.available_ram_bytes() - margin)
    return headroom


def _shm_usage() -> tuple[int, int] | None:
    """(free, total) bytes of /dev/shm, or None if it cannot be read."""
    try:
        stats = os.statvfs(SHM_DIR)
    except (OSError, AttributeError):  # Windows has no /dev/shm (nor statvfs)
        return None
    total = stats.f_blocks * stats.f_frsize
    return (stats.f_bavail * stats.f_frsize, total) if total else None


def _prepare(folder: str) -> None:
    """Create the folder of the gate, private to this user."""
    os.makedirs(folder, mode=0o700, exist_ok=True)
    status = os.lstat(folder)
    if not stat.S_ISDIR(status.st_mode) or not _platform.owned_by_user(status):
        raise PermissionError(f"{folder} is not a folder of this user")


@contextlib.contextmanager
def _locked(folder: str) -> Iterator[None]:
    """Only one process of the node at a time runs the block. The system releases the lock of a process that dies."""
    descriptor = os.open(os.path.join(folder, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        _platform.lock_file(descriptor)
        yield
    finally:
        os.close(descriptor)


def _is_alive(path: str, pid: int) -> bool:
    """True if the process that made the file of a row still holds its lock. If not, the file is removed."""
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        try:
            alive = not _platform.lock_file(descriptor, blocking=False)
        except OSError:
            alive = True
        if alive:
            # A process forked by the row holds the lock too, and may outlive a worker that was killed
            alive = _platform.pid_alive(pid)
    finally:
        os.close(descriptor)
    if not alive:  # closed first: Windows does not remove an open file
        with contextlib.suppress(OSError):
            os.remove(path)
    return alive


def _rows(folder: str) -> list[tuple[str, str]]:
    """(path, state) of the rows that are waiting or running in this node. Call with the folder locked."""
    rows = []
    for name in os.listdir(folder):
        stem, state = os.path.splitext(name)
        if state not in (_WAITING, _RUNNING):
            continue
        try:
            pid = int(stem.split("-", 1)[0])
        except ValueError:
            continue
        path = os.path.join(folder, name)
        if _is_alive(path, pid):
            rows.append((path, state))
    return rows


def waiting_count(folder: str | None = None) -> int:
    """Number of rows that are waiting in this node."""
    folder = folder or gate_folder()
    if not os.path.isdir(folder):
        return 0
    try:
        with _locked(folder):
            return sum(1 for _, state in _rows(folder) if state == _WAITING)
    except (OSError, ImportError):
        return 0


def _read_json(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as json_file:
            return json.load(json_file)
    except (OSError, ValueError):
        return {}


def remove_old_weights(folder: str) -> None:
    """Remove from the gate `folder` the models of runs that ended long ago."""
    with contextlib.suppress(OSError):
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            with contextlib.suppress(OSError):
                if name.startswith("weights-") and time.time() - os.path.getmtime(path) > OLD_WEIGHTS_SECONDS:
                    os.remove(path)


def model_summary(percentile: float | None = None) -> list[dict[str, Any]]:
    """What the head has learned of the RAM that its rows need, one dict per kind of row, most rows first: `kind`, `rows`
    (finished), `a` and `b` (the RAM in bytes that a row of an input of `x` bytes is expected to need is `a + b * x`; `b` is 0
    if all the inputs measured have similar sizes, `flat`), `ratio` (the RAM that it uses on average, as a fraction of that
    peak, or None) and `largest` (the biggest input measured). It is that of the rows of the nodes of the cluster or, without
    them, of the local pool. Empty if nothing finished or the weights cannot be read."""
    percentile = _ram_budget.tuning.ram_gate_percentile if percentile is None else percentile
    try:
        found = _summary_of(_load_model(gate_folder(), run_token()), percentile)
    except Exception:  # pylint: disable=broad-except
        found = []
    if not found and _ram_budget.LocalModel.current is not None:
        try:
            found = _summary_of(_ram_budget.LocalModel.current, percentile)
        except Exception:  # pylint: disable=broad-except
            found = []
    return found


def _summary_of(model: _ram_budget.MemoryModel, percentile: float) -> list[dict[str, Any]]:
    """The entries of :func:`model_summary` for `model`."""
    found = []
    for kind in model.keys:
        fit = model._fit(kind, percentile)  # pylint: disable=protected-access
        if fit is None:
            continue
        sizes, largest_so_far, line = fit
        ratios = [ratio for (other, _), ratio in model._typical_ratios.items() if other == kind]  # pylint: disable=protected-access
        found.append(dict(kind=str(kind), rows=model.finished.get(kind, 0), flat=line is None,
                          a=float(line[0] if line else largest_so_far[-1]), b=float(line[1] if line else 0.0),
                          ratio=sum(ratios) / len(ratios) if ratios else None, largest=float(sizes[-1])))
    return sorted(found, key=lambda entry: -entry["rows"])


def _weights_path(folder: str, run: str) -> str:
    return os.path.join(folder, f"weights-{run}.json")


def _load_model(folder: str, run: str) -> _ram_budget.MemoryModel:
    """What the rows that finished in this node in this run needed."""
    model = _ram_budget.MemoryModel()
    data = _read_json(_weights_path(folder, run))
    model.finished.update(data.get("finished", {}))
    for kind, classes in data.get("keys", {}).items():
        model.keys[kind] = {int(size_class): tuple(point) for size_class, point in classes.items()}
    model._first_rows.update((kind, size_class) for kind, size_class in data.get("first", []))
    for kind, classes in data.get("samples", {}).items():
        model.samples[kind] = {int(size_class): list(values) for size_class, values in classes.items()}
    for kind, classes in data.get("bumps", {}).items():
        model.bumps[kind] = {int(size_class): list(point) for size_class, point in classes.items()}
    for kind, classes in data.get("ratios", {}).items():
        for size_class, ratio in classes.items():
            model._typical_ratios[kind, int(size_class)] = ratio  # pylint: disable=protected-access
    model.kills = list(data.get("kills", []))
    return model


def _save_model(folder: str, run: str, model: _ram_budget.MemoryModel) -> None:
    """Write the model of a run. Call with the folder locked."""
    path = _weights_path(folder, run)
    with open(path + ".tmp", "w", encoding="utf-8") as weights_file:
        ratios = {}
        for (kind, size_class), ratio in model._typical_ratios.items():  # pylint: disable=protected-access
            ratios.setdefault(kind, {})[size_class] = ratio
        json.dump(dict(keys=model.keys, first=list(model._first_rows), finished=model.finished, samples=model.samples,
                       bumps=model.bumps, ratios=ratios, kills=model.kills), weights_file)
    os.replace(path + ".tmp", path)


def _warmed_up(request: dict[str, Any], known: bool, finished: int,
               running: Sequence[tuple[dict[str, Any], bool]], now: float) -> bool:
    """True if enough is known about the rows that run in the node for one more row of this request to start, whatever
    memory is free: what rows that have just started use says little about what they will need.

    The rows that count are those of the kind of the new row, if a row like it finished (`known`), else all those of
    kinds not measured yet. PROBING_ROWS of them may always run, twice as many for every row of the kind that finished
    (`finished`). More than that start only while none of them is growing RAMP_SECONDS after it started (see
    GROWTH_BYTES), and then:

    - at most twice as many as are steady (RAMP_SECONDS without growing), and
    - at most a number that doubles each time the oldest one has run twice as long: PROBING_ROWS times 2 after
      RAMP_SECONDS, times 4 after 3 * RAMP_SECONDS, times 8 after 7 * RAMP_SECONDS, ... so that rows that need little
      memory fill the CPUs without any of them finishing, but the later their memory grows, the more likely it is seen
      before there are many of them.

    A kind without any row running may also have one, while fewer than twice PROBING_ROWS rows of unknown kinds run, so
    that its rows are not all held by those of other kinds.

    :param running: (row, True if rows like it finished) of the rows that run in the node.
    """
    def same_kind(row: dict[str, Any]) -> bool:
        return row["run"] == request["run"] and row["kind"] == request["kind"]

    if known:
        cohort = [row for row, _ in running if same_kind(row)]
        allowed = _ram_budget.PROBING_ROWS * 2 ** min(20, finished)
    else:
        cohort = [row for row, measured in running if not measured]
        allowed = _ram_budget.PROBING_ROWS
        if len(cohort) < 2 * _ram_budget.PROBING_ROWS and not any(map(same_kind, cohort)):
            return True
    if len(cohort) < allowed:
        return True
    steady, oldest = 0, 0.0
    for row in cohort:
        age = now - row["started"]
        oldest = max(oldest, age)
        if now - row.get("grew", row["started"]) >= _ram_budget.RAMP_SECONDS:
            steady += 1
        elif age >= _ram_budget.RAMP_SECONDS:
            return False  # its memory keeps growing long after it started
    doublings = int(math.log2(1 + oldest / _ram_budget.RAMP_SECONDS))
    return len(cohort) < min(2 * steady, _ram_budget.PROBING_ROWS * 2 ** min(20, doublings))


class Ticket:
    """The place of one row in the gate of its node: waiting until `try_admit` returns None, running afterwards, and
    gone after `release`."""

    def __init__(self, request: dict[str, Any], folder: str | None = None) -> None:
        """
        :param request: dict with `floor` (see `floor_fraction`), `run` (see `run_token`), `kind` (the kind of row,
          see :meth:`enb.tables.Table.row_ram_key`), `size` (bytes of its input) and `min_scale` (the `min_ram_scale`
          of its table). With `of_machine` True, the floor is the `ram_floor` of the machine (see
          `_machine_headroom`).
        """
        self.request = request
        self.folder = folder or gate_folder()
        self.path = None
        self.descriptor = None
        self.pid = os.getpid()
        #: Bytes that the row needed and True if it was the first one of its worker, set by the caller once computed
        self.footprint, self.first, self.typical = None, False, None
        self._started = 0.0
        self._peak = 0
        #: Why the row does not start now, in words (for the debug log), and what it started with
        self.waiting_for = self.starts_with = ""
        #: The peak when the memory of the row last grew (see GROWTH_BYTES), and when that was
        self._mark, self._grew = 0, 0.0
        #: Held while the file of the row is changed: the thread that measures the row writes in it too
        self._lock = threading.Lock()
        _prepare(self.folder)
        with _locked(self.folder):
            self._create(_WAITING)

    def _create(self, state: str) -> None:
        """Create and lock the file of the row. Call with the folder locked, so that it is not seen unlocked."""
        self.path = os.path.join(self.folder, f"{self.pid}-{uuid.uuid4().hex}{state}")
        self.descriptor = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        _platform.lock_file(self.descriptor)

    def _set_running(self) -> None:
        """Rename the file of a waiting row to that of a running one. Call with the folder locked."""
        new_path = self.path[:-len(_WAITING)] + _RUNNING
        if _platform.WINDOWS:  # an open file cannot be renamed there
            os.close(self.descriptor)
            os.rename(self.path, new_path)
            self.descriptor = os.open(new_path, os.O_RDWR)
            _platform.lock_file(self.descriptor)
        else:
            os.rename(self.path, new_path)
        self.path = new_path

    def _discard(self) -> None:
        """Remove the file of the row and release its lock."""
        if _platform.WINDOWS:  # an open file cannot be removed there
            os.close(self.descriptor)
        with contextlib.suppress(OSError):
            os.remove(self.path)
        if not _platform.WINDOWS:
            os.close(self.descriptor)
        self.descriptor = None

    def _write(self) -> None:
        """Write what the other rows need to know of this one. Call with the folder locked."""
        data = json.dumps(dict(started=self._started, grew=self._grew, peak=self._peak, kind=self.request["kind"],
                               size=self.request["size"], run=self.request["run"],
                               min_scale=self.request["min_scale"])).encode()
        os.ftruncate(self.descriptor, 0)
        os.lseek(self.descriptor, 0, os.SEEK_SET)
        os.write(self.descriptor, data)

    def try_admit(self) -> str | None:
        """Start the row if it may: return None then, else why not ("memory" or "turn")."""
        with self._lock, _locked(self.folder):
            running = [row for row in (_read_json(path) for path, state in _rows(self.folder) if state == _RUNNING)
                       if row]
            if running:
                reason = self._why_not(running)
                if reason:
                    return reason
            self._started = self._grew = time.monotonic()
            self._write()
            self._set_running()
            enb.logger.debug(f"A row of {self.request['kind']} starts in {socket.gethostname()} ({len(running)} run): "
                             f"{self.starts_with or 'no first row to hold back'}")
        return None

    def _why_not(self, running: list[dict[str, Any]]) -> str | None:
        """Why the row cannot start while these others run in the node, or None if it can."""
        shm = _shm_usage()
        if shm is not None and shm[0] < SHM_FLOOR_FRACTION * shm[1]:
            self.waiting_for = "the free space of /dev/shm is low"
            return "memory"
        rate = swap_activity() if self.request.get("swap_stop", True) else None
        if rate is not None and rate > SWAP_ACTIVITY_LIMIT:
            self.waiting_for = (f"the node is swapping ({rate / 2 ** 20:.0f} MiB/s moved to or from the swap): more rows would "
                                f"slow all of them")
            return "memory"
        floor = self.request["floor"]
        # What the user changed while the stage runs (see enb.parallel._limits) for this node: at most that many rows run at
        # once, and the memory limit leaves free the rest of the RAM
        live = enb.parallel._limits.read_in_node(self.folder, self.request["run"]) if self.request.get("live") \
            else {}
        if live.get("cpu") is not None and len(running) >= max(1, int(live["cpu"])):
            self.waiting_for = f"the CPU limit of the node ({int(live['cpu'])}) is reached"
            return "turn"
        if live.get("memory") is not None:
            floor = max(0.0, 1.0 - float(live["memory"]))
            if floor == 0.0 and not self.request.get("of_machine"):
                floor = None
        if not floor:
            self.starts_with = f"no floor (limits of the node: {live or 'none'}; floor of the request {self.request['floor']})"
            return None
        models = {}

        def estimate(row: dict[str, Any]) -> tuple[float, bool]:
            """The bytes that a row is expected to need, and True if rows like it finished."""
            run = row["run"]
            if run not in models:
                models[run] = _load_model(self.folder, run)
            kind, size = row["kind"], row["size"]
            percentile = self.request.get("percentile") or 100.0  # the same for all the rows: that of the new one
            expected = models[run].estimate(kind, size, row["min_scale"], percentile)
            # What the running rows of its kind use so far. A bigger input needs at least as much as a smaller one, and
            # in proportion to it if no finished row was as big. A bigger row only says that a smaller one needs its share
            # in proportion to the input, once finished rows tell what their sizes need
            covered, unfinished = models[run].covers(kind, size), kind not in models[run].keys
            for other in running:
                if other["run"] != run or other["kind"] != kind:
                    continue
                if percentile < 100 and not unfinished:
                    continue  # a typical footprint is wanted: the peak of one running row does not set that of the others
                ratio = size / other["size"] if size and other["size"] else 1.0
                if ratio < 1:
                    scale = 1.0 if unfinished else ratio
                elif unfinished and ratio > SIMILAR_SIZE_RATIO:
                    continue  # nothing is known about an input that much bigger
                else:
                    scale = 1.0 if covered else min(ratio, SIMILAR_SIZE_RATIO)
                expected = max(expected, other["peak"] * scale)
            return expected, models[run].is_measured(kind, size)

        needed, known = estimate(self.request)
        expected = needed_here = 0.0
        if needed or not known:  # rows known to need nothing only look at what is available now
            now = time.monotonic()
            rows = [(row, *estimate(row)) for row in running]
            # What a row of a kind not measured yet needs is not known until it is seen: one at a time. (Those of
            # measured kinds do not hold the others: what they need is kept free for them, see below)
            if any(not measured and now - row["started"] < SETTLE_SECONDS for row, _, measured in rows):
                self.waiting_for = f"a row of a kind not measured yet started less than {SETTLE_SECONDS:g} s ago"
                return "turn"
            run, kind = self.request["run"], self.request["kind"]
            if not _warmed_up(self.request, known, models[run].finished.get(kind, 0),
                              [(row, measured) for row, _, measured in rows], now):
                self.waiting_for = f"too few rows are known for more to start ({len(running)} run: ramp-up rule)"
                return "turn"
            # What this row and the running ones have not allocated yet, of what is reserved for each: its peak, or less
            # (down to what rows of its kind use on average) with `aggressiveness`, which evictions lower (see
            # `MemoryModel.effective_aggressiveness`). The margin of the estimates is for this row only: a running one
            # that reached what its kind needed has nothing more to take
            chosen = live.get("aggressiveness")  # what the user chose while the stage runs, if anything
            aggressive = models[run].effective_aggressiveness(
                self.request.get("aggressiveness", 0.0) if chosen is None else chosen)
            reserve = lambda row, need: models[row["run"]].reserved(row["kind"], row["size"], need, aggressive)
            needed_here = reserve(self.request, needed)
            expected = needed_here + sum(max(0.0, reserve(row, need / _ram_budget.ESTIMATE_MARGIN) - row["peak"])
                                         for row, need, _ in rows)
        if self.request.get("of_machine") and live.get("memory") is None:
            headroom = _machine_headroom(floor)
        else:
            available, total = _node_memory()
            headroom = available - floor * total
        if expected > headroom:
            self.waiting_for = (f"it is expected to need {needed_here / 2 ** 30:.1f} GiB and the {len(running)} running rows "
                                f"{(expected - needed_here) / 2 ** 30:.1f} GiB more, over the {max(0.0, headroom) / 2 ** 30:.1f} GiB "
                                f"that may be used (floor {floor:.0%} of the RAM kept free)")
            return "memory"
        self.starts_with = (f"it is expected to need {needed_here / 2 ** 30:.1f} GiB and the running rows {(expected - needed_here) / 2 ** 30:.1f}"
                            f" GiB more, under the {max(0.0, headroom) / 2 ** 30:.1f} GiB that may be used (floor {floor:.0%}; "
                            f"limits of the node: {live or 'none'})")
        return None

    def _evict_if_needed(self, peak: float) -> None:
        """With `evict` in the request: if the RAM available in the node is under EVICT_FLOOR_FRACTION of it and another
        row runs, the row that most exceeds what it was expected to need (else the youngest, which loses the least work)
        is killed, with its worker and the programs it runs, after the gate learned that rows of its kind need at least
        what it had needed (see `MemoryModel.bump`). The head computes the row again (see `RowLost`), planned for that.
        Every running row decides the same way, so only the victim kills itself, and no other is chosen again for
        EVICT_COOLDOWN_SECONDS, so that the memory that it frees is seen."""
        if not self.request.get("evict") or self.descriptor is None or os.getpid() != self.pid:
            return
        available, total = _node_memory()
        thrashing = self.request.get("swap_stop", True) and swapping_for() >= SWAP_EVICT_SECONDS
        if available >= EVICT_FLOOR_FRACTION * total and not thrashing:
            return
        with contextlib.suppress(OSError), _locked(self.folder):
            running = [(path, row) for path, state in _rows(self.folder) if state == _RUNNING
                       for row in [_read_json(path)] if row]
            cooldown = os.path.join(self.folder, "evicted")
            if len(running) < 2 or time.time() - _mtime(cooldown) < EVICT_COOLDOWN_SECONDS:
                return
            models, percentile = {}, self.request.get("percentile") or 100.0

            def overage(item: tuple[str, dict[str, Any]]) -> float:
                path, row = item
                if row["run"] not in models:
                    models[row["run"]] = _load_model(self.folder, row["run"])
                needed = peak if path == self.path else row["peak"]
                chunk = models[row["run"]].estimate(row["kind"], row["size"], row["min_scale"], percentile)
                return needed - chunk / _ram_budget.ESTIMATE_MARGIN

            over = [item for item in running if overage(item) > 0]
            youngest = max(running, key=lambda item: item[1]["started"])
            # Swapping with RAM still available: too many rows run, and the one that lost the least work goes
            victim = max(over, key=overage) if over and not thrashing else youngest
            if victim[0] != self.path:
                return
            model = _load_model(self.folder, self.request["run"])
            model.bump(self.request["kind"], self.request["size"], max(peak, self._peak))
            _save_model(self.folder, self.request["run"], model)
            with open(cooldown, "w", encoding="utf-8") as marker:
                marker.write(str(time.time()))
        enb.logger.debug(f"The row of {self.request['kind']} is killed to free memory (available {available / 2 ** 30:.1f} "
                         f"GB of {total / 2 ** 30:.1f}" + (", and the node is swapping" if thrashing else "") +
                         "): it is computed again, planned for at least what it needed")
        _terminate_row()

    def note_memory(self, peak: float) -> None:
        """The running row has needed up to `peak` bytes so far: tell the other rows."""
        self._evict_if_needed(peak)
        with self._lock:
            if self.descriptor is None or peak < self._peak + PEAK_STEP_BYTES or os.getpid() != self.pid:
                return
            self._peak = peak
            if peak >= self._mark + max(GROWTH_BYTES, GROWTH_FRACTION * self._mark):
                self._mark, self._grew = peak, time.monotonic()
            with contextlib.suppress(OSError), _locked(self.folder):
                self._write()

    def release(self) -> None:
        """The row ended (or gave up waiting): learn what it needed and remove it."""
        with self._lock:
            if self.descriptor is None:
                return
            try:
                if self.footprint is not None:
                    self._learn()
            finally:
                self._discard()

    def _learn(self) -> None:
        run = self.request["run"]
        with contextlib.suppress(OSError), _locked(self.folder):
            if not os.path.exists(_weights_path(self.folder, run)):
                self._remove_old_weights()
            model = _load_model(self.folder, run)
            model.observe(self.request["kind"], self.request["size"], self.footprint, typical=self.typical, first=self.first)
            _save_model(self.folder, run, model)

    def _remove_old_weights(self) -> None:
        remove_old_weights(self.folder)

    @contextlib.contextmanager
    def suspended(self) -> Iterator[None]:
        """While the block runs, the row does not count as running: it waits for other rows or tasks, which must not
        wait for it. It does nothing if it does not count already."""
        with self._lock:
            counted = self.descriptor is not None
            if counted:
                self._discard()
        try:
            yield
        finally:
            if counted:
                with self._lock, contextlib.suppress(OSError), _locked(self.folder):
                    self._create(_RUNNING)
                    # Its memory has been seen: other rows need not wait SETTLE_SECONDS for it
                    self._started = min(self._started, time.monotonic() - SETTLE_SECONDS)
                    self._write()


def _wait_for_turn(request: dict[str, Any]) -> Ticket:
    """Wait until the row may start and return its ticket. Raise RowDeferred after `request["patience"]` seconds, if
    that is given and not None."""
    ticket = Ticket(request)
    try:
        longest = request.get("patience")
        deadline = None if longest is None else time.monotonic() + longest
        logged = None
        while ticket.try_admit() is not None:
            now = time.monotonic()
            if logged is None or now - logged >= WAIT_LOG_SECONDS:
                logged = now
                enb.logger.debug(f"A row of {request['kind']} waits in {socket.gethostname()}: {ticket.waiting_for}")
            if deadline is not None and time.monotonic() >= deadline:
                node = enb.parallel._ray.worker_node()
                raise RowDeferred(node[0] if node else None)
            time.sleep(random.uniform(*POLL_SECONDS))
        return ticket
    except BaseException:
        ticket.release()
        raise


@contextlib.contextmanager
def admitted(request: dict[str, Any] | None) -> Iterator[Ticket | None]:
    """Run the block (the computation of a row, in its worker) once the row may start in this node (see the module).
    With a None request, in a node that does not hold it back (see `_request_in_this_node`), or if the files of the
    gate cannot be used, it starts at once and None is yielded. Raise RowDeferred, without running the block, if the
    row waited as long as it may."""
    ticket = None
    if request is not None:
        request = _request_in_this_node(request)
    if request is not None:
        try:
            ticket = _wait_for_turn(request)
        except (OSError, ImportError) as ex:
            enb.logger.warn(f"Rows are not held back when the memory of this node is low: {ex!r}")
    previous = sys.__dict__.get(TICKET_ATTRIBUTE)
    sys.__dict__[TICKET_ATTRIBUTE] = ticket
    try:
        yield ticket
    finally:
        sys.__dict__[TICKET_ATTRIBUTE] = previous
        if ticket is not None:
            ticket.release()


def waiting_for_other_rows() -> contextlib.AbstractContextManager:
    """The context of a row that waits for other tasks (e.g., it computes a table): see `Ticket.suspended`. It does
    nothing outside a row (nor in a process forked by one)."""
    ticket = sys.__dict__.get(TICKET_ATTRIBUTE)
    if ticket is None or ticket.descriptor is None or ticket.pid != os.getpid():
        return contextlib.nullcontext()
    return ticket.suspended()


def wait_for_rows(row_ids: Sequence, restart: Callable[[int, int, str | None], Any], poll_period: float = 0.5,
                  on_running: Callable[[int], object] | None = None,
                  on_completed: Callable[[int], object] | None = None,
                  on_finished: Callable[[list], object] | None = None) -> list:
    """In the head, wait until the rows of these ids are complete, starting again those that were handed back (see
    :class:`RowDeferred`).

    :param row_ids: ids of the rows, already started (see :mod:`enb.parallel`).
    :param restart: function that starts again the row at a position of `row_ids`, given how many times it has been
      handed back and the id of the ray node where it should run (None for any), and returns its new id.
    :param on_running: if not None, called after each wait with the number of rows that are not complete.
    :param on_completed: if not None, called with the number of complete rows each time that number changes.
    :param on_finished: if not None, called after each wait with the list (maybe empty) of the ids of the rows that just
      completed.
    :return: the ids of the computation of every row, in the order of `row_ids`. All of them are complete.
    """
    row_ids = list(row_ids)
    pending = {row_id: position for position, row_id in enumerate(row_ids)}
    deferrals = [0] * len(row_ids)
    losses = [0] * len(row_ids)
    while pending:
        done, _ = enb.parallel.get_completed_pending_ids(list(pending), timeout=poll_period)
        finished, free_cpus = [], None
        for row_id in done:
            position = pending.pop(row_id)
            deferred = _deferred(row_id)
            if deferred is None:
                reason = _lost(row_id) if losses[position] < MAX_LOST_RESTARTS else None
                if reason is None:
                    finished.append(row_id)
                    continue
                # The worker or machine of the row died (e.g., it was killed for using too much RAM): it is not done. Start it
                # again now, not when all the rows are done, so that it is neither counted as done nor lost for hours
                losses[position] += 1
                enb.logger.warn(f"A row was lost, so it is not done ({reason}); starting it again "
                                f"({losses[position]} of {MAX_LOST_RESTARTS})")
                row_ids[position] = restart(position, deferrals[position], None)
                pending[row_ids[position]] = position
                continue
            if free_cpus is None:
                free_cpus = {node["node_id"]: _usable_cpus(node) - node["running"]
                             for node in enb.parallel._ray.nodes_snapshot() or []}
            # The node with most free CPUs, other than the one where the row waited, if any has one
            target = max((node for node in free_cpus if node != deferred.node_id and free_cpus[node] >= 1),
                         key=free_cpus.get, default=None)
            if target is not None:
                free_cpus[target] -= 1
            deferrals[position] += 1
            row_ids[position] = restart(position, deferrals[position], target)
            pending[row_ids[position]] = position
        if on_running is not None:
            on_running(len(pending))
        if on_finished is not None:
            on_finished(finished)
        if finished and on_completed is not None:
            on_completed(len(row_ids) - len(pending))
    return row_ids


def _usable_cpus(node: dict[str, Any]) -> int:
    """The CPUs of a node of `enb.parallel._ray.nodes_snapshot` that its rows may use: those of ray, or fewer if the user
    set a lower CPU limit for it while the stage runs (see :mod:`enb.parallel._limits`), so that rows handed back are
    not sent to a node that would hold them too."""
    chosen = enb.parallel._limits.effective("cpu", node.get("name"))
    return node["cpus"] if chosen is None else min(node["cpus"], max(1, int(chosen)))


def _lost(row_id: object) -> str | None:
    """Why the complete row of this id was lost (the process or machine that was computing it died), None if it was not."""
    try:
        enb.parallel.get([row_id])
    except Exception as ex:  # pylint: disable=broad-except
        if enb.parallel.is_lost_error(ex):
            return enb.tables._failures.reason_of(ex)
    return None


def _deferred(row_id: object) -> RowDeferred | None:
    """What the complete row of this id returned if it was handed back without being computed, else None."""
    try:
        result = enb.parallel.get([row_id])[0]
    except Exception:  # pylint: disable=broad-except
        return None  # it failed or was lost, which is seen when the results are collected
    return result if isinstance(result, RowDeferred) else None
