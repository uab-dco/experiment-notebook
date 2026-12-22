#!/usr/bin/env python3
"""Tools to execute functions in remote using the ray library
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2019/11/21"

from typing import TYPE_CHECKING
import os
import sys
import json
import re
import glob
import logging
import time
import builtins
import ast
import shlex
import shutil
import socket
import string
import subprocess
import random
import platform
import importlib
import psutil
import contextlib
import errno
import threading

import enb
from .. import config, _platform
from ..config import options
from .._console import log
from .._console.log import logger

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from typing import Any

# Ray is only expected to be available on linux nodes when clustering is desired.
# pylint: disable=invalid-name
try:
    import ray

    _ray_present = True
except ImportError as ex:
    _ray_present = False

# Flags indicating whether external tools are present
_ray_cli_present = shutil.which("ray") is not None
_ray_disabled_warning_issued = False


#: Environment variable that `enb run` sets in the stage container when the remote nodes of the cluster are managed
#: by the host (see enb.parallel._cluster): its value is the address that the head advertises.
CLUSTER_HEAD_IP_VARIABLE = "ENB_CLUSTER_HEAD_IP"
#: Number of remote nodes of the cluster, and the file where `enb run` writes what each one is doing
CLUSTER_NODES_VARIABLE = "ENB_CLUSTER_NODES"
CLUSTER_NODES_FILE_VARIABLE = "ENB_CLUSTER_NODES_FILE"
#: The states of a remote node, as `enb run` sees it (see enb.parallel._cluster.NodeLink)
NODE_STATES = (NODE_CONNECTING, NODE_BUILDING, NODE_JOINING, NODE_JOINED, NODE_DOWN, NODE_ERROR) = (
    "connecting", "building", "joining", "joined", "down", "error")
#: Seconds that the head waits at the start for the first answer of a node before going on without it
CONTACT_WAIT_SECONDS = 5
#: CPUs of the head, from the cpu_limit of its row in the cluster CSV (the option ray_head_cpus has priority)
CLUSTER_HEAD_CPUS_VARIABLE = "ENB_CLUSTER_HEAD_CPUS"
#: JSON list, one item per remote node in the order of the cluster CSV, with the "node_ip" of the node and the
#: "pattern" (a regular expression, see :func:`path_matches`) of the dataset entries that the node may run; set by
#: `enb run`
CLUSTER_FILTERS_VARIABLE = "ENB_CLUSTER_FILTERS"
#: JSON dict node_ip -> ram_floor (see the column of the cluster CSV) of the machines that have one, the head included;
#: set by `enb run`
CLUSTER_RAM_FLOORS_VARIABLE = "ENB_CLUSTER_RAM_FLOORS"
#: Scheduling of rows by dataset: a custom ray resource per subset of the remote nodes (bit i of the number of the
#: subset is the i-th remote node of the cluster CSV). The head has all of them, a node those of the subsets that
#: contain it, and a row asks for the one of the nodes whose filter its dataset entry matches.
GROUP_RESOURCE_PREFIX = "enb_grp_"
GROUP_RESOURCE_AMOUNT = 1000
GROUP_RESOURCE_DEMAND = 0.01
MAX_FILTERED_NODES = 8
#: Seconds that the head waits for the remote nodes started by `enb run` to join before going on without them
NODE_WAIT_SECONDS = 300
#: Where the project is mounted in the containers of all the nodes of a cluster managed by `enb run`
MANAGED_PROJECT_DIR = "/work"
#: File, next to the one of CLUSTER_NODES_FILE_VARIABLE, where the head writes which nodes ray has, so that `enb run`
#: knows when a node is missing without asking the node
ALIVE_FILE_NAME = "ray_alive.json"
#: Seconds between two writes of that file
ALIVE_PERIOD_SECONDS = 5


def managed_head_ip() -> str | None:
    """Return the address the head advertises if the remote nodes are started by `enb run` on the host, else None."""
    return os.environ.get(CLUSTER_HEAD_IP_VARIABLE) or None


def remote_project_path() -> str:
    """Return the path of the project in the remote nodes (the same as in the head: they run the same image)."""
    return MANAGED_PROJECT_DIR


def not_managed_message(csv_path: str) -> str:
    """Return the error message for a script that selects a cluster CSV but was not started by `enb run`."""
    return (f"A cluster CSV is selected (ssh_cluster_csv_path={csv_path!r}, from --ssh_csv or --ssh_cluster_csv_path, "
            "or an .ini file), but this script was not started by `enb run`, which is the only way to use a cluster "
            "of several hosts. Run it with `enb run <stage> --ssh_csv <file>` (the file has one row per node, the "
            "head included, with the columns address and node_ip), or deselect the cluster (remove the option, or "
            "set ssh_cluster_csv_path = None) to run on this computer only.")


#: Parts of the messages that ray prints in the head when a node leaves the cluster
NODE_LOSS_MESSAGES = ("the node it was running on is dead or unavailable", "has been marked dead",
                      "Raylet is terminated")
#: What a message of ray that is not about one row has when it is a minor one (a warning or information, or a row that is tried
#: again) and what makes it severe, so that it is always printed
_RETRY_MESSAGE = re.compile(r"There are [1-9]\d* retries remaining")
_MINOR_LEVEL = re.compile(r"^\W*(\[?\d{4}-\d\d-\d\d[^\]]*\]?\s*)?(INFO|WARNING|WARN|DEBUG)\b")
_SEVERE_PARTS = ("fatal", "critical", "out of memory", "oom", "killed", "segmentation", "core dumped", "traceback",
                 "panic", "check failed", "cannot allocate", "no space left", "0 retries remaining")


def is_minor_ray_message(pid: object, lines: Sequence[object]) -> bool:
    """True if a message that ray prints in the head is not worth the log: it comes from a process of ray itself (`pid` is a
    name, like `raylet` or `gcs_server`, not the number of a worker) and it is about a node that left, a row that is tried
    again or is only information or a warning, and it says nothing severe. What the code of the rows prints is never minor."""
    if not isinstance(pid, str):
        return False
    text = [str(line) for line in lines]
    if any(part in line.lower() for line in text for part in _SEVERE_PARTS):
        return False
    return any(part in line for line in text for part in NODE_LOSS_MESSAGES) \
        or any(_RETRY_MESSAGE.search(line) for line in text) \
        or (bool(text) and all(_MINOR_LEVEL.match(line) for line in text if line.strip()))


def ray_message_lines(data: Mapping[str, Any]) -> list[str]:
    """The lines that ray prints in the head for a message of a process (`data` as ray gets it: `lines`, `pid`, `ip`,
    `localhost`, ...), without the `(task pid=123, ip=10.0.0.2)` prefix, its colors and the markers of its own log format:
    only the message, and the node (`[10.0.0.2] `) if it was not computed in this machine."""
    where = data.get("ip")
    where = "" if not where or where == data.get("localhost") else f"[{where}] "
    lines = []
    for line in data.get("lines") or []:
        line = re.sub(r"\x1b\[[0-9;]*m", "", str(line))
        if line.strip():
            lines.append(where + line.rstrip())
    return lines


def route_autoscaler_output_to_debug() -> None:
    """Ray prints in the driver the status that its autoscaler reports every few seconds (the resources of the cluster, the pending
    demands, ...). It is not a message of the experiment: it goes to the debug level of the log instead of the screen."""
    try:
        import ray._private.worker as ray_worker  # pylint: disable=import-outside-toplevel
        original = ray_worker.print_to_stdstream
    except (ImportError, AttributeError):
        return
    if getattr(original, "enb_routes_autoscaler", False):
        return

    def print_to_stdstream(data, ignore_prefix):
        if data.get("pid") == "autoscaler":
            for line in data.get("lines") or []:
                logger.debug(f"ray autoscaler: {line}")
            return
        original(data, ignore_prefix)

    print_to_stdstream.enb_routes_autoscaler = True
    ray_worker.print_to_stdstream = print_to_stdstream


def quiet_node_loss_messages() -> None:
    """In the head of a cluster of `enb run`, send the minor messages of ray (see `is_minor_ray_message`: a node that leaves,
    a row that is tried again, warnings and information of its processes) to the debug log: nodes come and go there, and the
    progress box tells their state. Everything else that ray prints is left as it is."""
    try:
        import ray._private.worker as ray_worker  # pylint: disable=import-outside-toplevel
        original = ray_worker.print_to_stdstream
    except (ImportError, AttributeError):
        return  # another version of ray: its messages are printed
    if getattr(original, "enb_quiet", False):
        return

    def print_to_stdstream(data: Mapping[str, Any], *args, **kwargs) -> None:
        lines = data.get("lines") or []
        if is_minor_ray_message(data.get("pid"), lines):
            for line in lines:
                logger.debug(f"({data.get('pid')}) {line}")
        else:
            for line in ray_message_lines(data):
                (logger.warn if data.get("is_err") else logger.message)(line)

    print_to_stdstream.enb_quiet = True
    ray_worker.print_to_stdstream = print_to_stdstream


def cluster_node_states() -> list[dict[str, Any]]:
    """Return what `enb run` knows about each remote node: dicts with `name` (its address in the cluster CSV), `ip`,
    `state` (one of NODE_STATES), `since` (when it entered that state, seconds since the epoch), `error` (the last one,
    or None) and `next_retry` (seconds since the epoch, or None). An empty list if the cluster is not managed by
    `enb run` or it cannot be read."""
    try:
        with open(os.environ[CLUSTER_NODES_FILE_VARIABLE], encoding="utf-8") as states_file:
            return json.load(states_file)
    except (KeyError, OSError, ValueError):
        return []


def write_alive_nodes(path: str, nodes: Sequence[Mapping[str, Any]], now: float) -> None:
    """Write in `path` the addresses of the nodes (as `ray.nodes()` describes them) that are alive, with the time."""
    with open(path + ".tmp", "w", encoding="utf-8") as alive_file:
        json.dump(dict(time=now, alive=[n["NodeManagerAddress"] for n in nodes if n.get("Alive")]), alive_file)
    os.replace(path + ".tmp", path)  # `enb run` never reads half a file


class _AliveReporter(threading.Thread):
    """In the head of a cluster of `enb run`, writes every few seconds which nodes ray has (see ALIVE_FILE_NAME)."""

    def __init__(self, path: str) -> None:
        super().__init__(daemon=True, name="enb-cluster-alive")
        self.path = path
        self.stopped = threading.Event()

    def run(self) -> None:
        while not self.stopped.is_set():
            try:
                write_alive_nodes(self.path, ray.nodes(), time.time())
            except Exception as ex:  # pylint: disable=broad-except
                logger.debug(f"Cannot write the nodes of the ray cluster: {ex!r}")
            self.stopped.wait(ALIVE_PERIOD_SECONDS)

    def stop(self) -> None:
        self.stopped.set()
        self.join(ALIVE_PERIOD_SECONDS)


def is_lost_task_error(error: BaseException) -> bool:
    """True if the exception that `ray.get` raised for a task tells that its machine or worker was lost (the task can be
    run again elsewhere), not that the task failed."""
    if not _ray_present:
        return False
    exceptions = ray.exceptions
    if isinstance(error, exceptions.RayTaskError):
        # The function raised: that is the loss of the machine only if the project folder mounted in it was lost
        return _is_dead_mount_error(getattr(error, "cause", None))
    if isinstance(error, (exceptions.TaskCancelledError, exceptions.TaskUnschedulableError)):
        return False
    return isinstance(error, exceptions.RayError)


def _is_dead_mount_error(error: BaseException | None) -> bool:
    """True if the exception (or one that caused it) is that of a dead FUSE mount."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, OSError) and error.errno == errno.ENOTCONN:
            return True
        error = error.__cause__ or error.__context__
    return False


def project_mount_broken(path: str | None = None) -> bool:
    """In a worker of a remote node of a cluster of `enb run`, True if the project folder mounted from the head cannot
    be read anymore (e.g., the connection with the head was lost)."""
    if path is None:
        if not (managed_head_ip() and is_remote_node()):
            return False
        path = MANAGED_PROJECT_DIR
    try:
        os.statvfs(path)
        return not os.listdir(path)  # the project has at least the stage script
    except OSError:
        return True


def count_absent_nodes(states: Sequence[Mapping[str, Any]], waited_seconds: float) -> int:
    """The number of nodes that are not about to join: those down or in error, those that are building their image
    (that can take long: they join when it is ready) and those that did not answer the first time within
    CONTACT_WAIT_SECONDS."""
    return sum(1 for node in states if node["state"] in (NODE_DOWN, NODE_ERROR, NODE_BUILDING)
               or (node["state"] == NODE_CONNECTING and waited_seconds >= CONTACT_WAIT_SECONDS))


def wait_until_nodes_joined(count_joined: Callable[[], int], count_failed: Callable[[], int], expected: int,
                            timeout_seconds: float = NODE_WAIT_SECONDS, poll_seconds: float = 2,
                            sleep: Callable[[float], object] = time.sleep,
                            now: Callable[[], float] = time.time) -> tuple[int, int]:
    """Wait until `expected` nodes joined or failed to start (count_joined() + count_failed() >= expected), or the
    timeout expires. Return (joined, failed) at that moment."""
    deadline = now() + timeout_seconds
    while True:
        joined, failed = count_joined(), count_failed()
        if joined + failed >= expected or now() >= deadline:
            return joined, failed
        sleep(poll_seconds)


def is_ray_enabled() -> bool:
    """Return True if and only if ray is available and the current platform
    is one of the supported for ray clustering (currently only linux).
    """
    # pylint: disable=global-statement
    global _ray_disabled_warning_issued

    # ray is only enabled if an ssh cluster configuration file is provided
    if not options.ssh_cluster_csv_path:
        return False

    # The nodes are started by `enb run` (on the host), which makes the stage container the head: a script that is
    # started by other means cannot use a cluster. `enb run` itself (the enb command) does not run ray. (With
    # `python -m enb`, enb is imported while sys.argv[0] is still "-m".)
    if not managed_head_ip():
        if enb.is_enb_cli or sys.argv[0] == "-m":
            return False
        raise RuntimeError(not_managed_message(options.ssh_cluster_csv_path))

    # ray is disabled if the ray command cannot be found
    if not _ray_present:
        if not _ray_disabled_warning_issued:
            enb.logger.warn(
                "An enb cluster configuration was selected "
                f"({repr(options.ssh_cluster_csv_path)}) "
                "but 'ray' could not be found in the path. "
                "Please install with `pip install ray[default]` "
                "and/or fix the path")
            _ray_disabled_warning_issued = True
        return False

    # ray is disabled on windows (it does not seem to work)
    if platform.system().lower() == "windows":
        if not _ray_disabled_warning_issued:
            enb.logger.warn(
                "An enb cluster configuration was selected "
                f"({repr(options.ssh_cluster_csv_path)}) "
                "but ray is not currently supported on Windows.")
            _ray_disabled_warning_issued = True
        return False

    return True


#: A node filter that starts with this lists cohorts of the datasets of the script, e.g. `cohort:scenes|masks`
COHORT_PREFIX = "cohort:"


def filter_cohorts(pattern: str) -> list[str] | None:
    """The names of the cohorts of a `cohort:` filter, or None if the filter is a regular expression."""
    if not pattern.startswith(COHORT_PREFIX):
        return None
    return [name.strip().removeprefix(COHORT_PREFIX).strip() for name in pattern.split("|")]


#: A regular expression of a node filter can start with its name and an equal sign, e.g. `lowres=^raw/lowres`: the name is
#: what the boxes show of it (not the expression)
NAMED_FILTER = re.compile(r"^([A-Za-z_][\w-]*)=(.+)$", re.DOTALL)


def filter_name(pattern: str | None) -> str | None:
    """The name of a node filter that is a named regular expression (`name=expression`), or None."""
    match = NAMED_FILTER.match((pattern or "").strip())
    return match.group(1) if match else None


def filter_regex(pattern: str | None) -> str:
    """The regular expression of a node filter that is not a `cohort:` filter, without its name if it has one."""
    pattern = (pattern or "").strip()
    match = NAMED_FILTER.match(pattern)
    return match.group(2) if match else pattern


def filter_label(pattern: str | None) -> str:
    """The name that the boxes show for the dataset entries that a node runs: `all`, the names of its cohorts, the name of
    its regular expression, or `custom` if it has none (the expression itself is never shown)."""
    pattern = normalized_pattern(pattern)
    if pattern == ".*":
        return "all"
    names = filter_cohorts(pattern)
    if names is not None:
        return ",".join(names)
    return filter_name(pattern) or "custom"


def normalized_pattern(pattern: str | None) -> str:
    """Return the node filter: empty or a lone `*` mean every dataset entry (`.*`); otherwise a `cohort:` filter or a
    regular expression, which may have a name (`name=expression`). Raise ValueError if it is neither."""
    pattern = (pattern or "").strip()
    if pattern in ("", "*"):
        return ".*"
    names = filter_cohorts(pattern)
    if names is not None:
        if not all(names):
            raise ValueError(f"Missing cohort name in the datasets filter of a cluster node: {pattern!r} (write, "
                             "e.g., cohort:scenes or cohort:scenes|masks).")
        return pattern
    if COHORT_PREFIX in pattern:
        raise ValueError(f"The datasets filter of a cluster node cannot mix cohorts and a regular expression: "
                         f"{pattern!r} (write, e.g., cohort:scenes|masks, or only the regular expression).")
    try:
        re.compile(filter_regex(pattern))
    except re.error as ex:
        raise ValueError(f"Invalid regular expression {pattern!r} in the datasets filter of a cluster node: "
                         f"{ex}") from ex
    return pattern


def default_pattern(pattern: str | None) -> bool:
    """True if the filter allows every dataset entry."""
    return normalized_pattern(pattern) == ".*"


def cluster_filters() -> list[dict[str, str]]:
    """Return the list of dicts (node_ip, pattern) of the remote nodes of the cluster, or [] if no node has a filter
    (or the cluster is not managed by `enb run`)."""
    try:
        return json.loads(os.environ[CLUSTER_FILTERS_VARIABLE])
    except (KeyError, ValueError):
        return []


def cluster_ram_floors() -> dict[str, float]:
    """Return the dict node_ip -> ram_floor of the machines of the cluster (the head included) that have one in the
    cluster CSV, or an empty one (also if the cluster is not managed by `enb run`)."""
    try:
        return json.loads(os.environ[CLUSTER_RAM_FLOORS_VARIABLE])
    except (KeyError, ValueError):
        return {}


def group_resources(node_count: int, bit: int | None = None) -> dict[str, int]:
    """Return the dict of custom ray resources of a node (bit is its position in the cluster CSV) or, if bit is
    None, of the head: one per subset of the remote nodes (the subsets that contain the node)."""
    if node_count > MAX_FILTERED_NODES:
        raise ValueError(f"At most {MAX_FILTERED_NODES} remote nodes are supported when some node has a "
                         f"dataset filter (found {node_count}).")
    return {f"{GROUP_RESOURCE_PREFIX}{mask}": GROUP_RESOURCE_AMOUNT for mask in range(2 ** node_count)
            if bit is None or (mask >> bit) & 1}


def dataset_relative_path(path: str) -> str:
    """Return `path` (a dataset entry) relative to the base dataset dir, with '/' as separator, trying also the real
    paths (the dataset dir is usually a symbolic link); `path` itself if it is not inside it."""
    base = options.base_dataset_dir
    for candidate, reference in ((os.path.abspath(path), os.path.abspath(base)),
                                 (os.path.realpath(path), os.path.realpath(base))):
        relative = _platform.relpath(candidate, reference)
        if not os.path.isabs(relative) and relative != os.pardir and not relative.startswith(os.pardir + os.sep):
            return relative.replace(os.sep, "/")
    return path.replace(os.sep, "/")


def path_matches(relative_path: str, pattern: str | None) -> bool:
    """True if the regular expression (searched, not anchored) matches the path of the dataset entry relative to the
    base dataset dir, with '/' as separator, e.g. `raw/cohort2/landsat8_biome/scene.raw`. Alternatives can be joined with
    `|`, e.g. `mhdc|aviris_moffett`."""
    return re.search(filter_regex(normalized_pattern(pattern)), relative_path) is not None


#: (cohort name, number of datasets declared) -> real paths of the files of the cohort
_cohort_files = {}


def cohort_files(name: str) -> set[str]:
    """The real paths of the files of the cohort `name` of the datasets that the script declared (enb.Dataset)."""
    datasets = enb.datasets.dataset.declared_datasets()
    key = (name, len(datasets))
    if key not in _cohort_files:
        found = [dataset.cohorts[name] for dataset in datasets if name in dataset.cohorts]
        if not found:
            known = sorted({c for dataset in datasets for c in dataset.cohorts})
            enb.logger.warn(f"The cluster file asks for the cohort {name!r}, which no enb.Dataset of this script has "
                            f"(cohorts: {', '.join(known) or 'none'}): it adds no rows to that node.")
        _cohort_files[key] = {os.path.realpath(path) for cohort in found for path in cohort.abspaths()}
    return _cohort_files[key]


def entry_matches(path: str, pattern: str) -> bool:
    """True if the node filter (see normalized_pattern) lets the node run the dataset entry `path`."""
    names = filter_cohorts(pattern)
    if names is None:
        return path_matches(dataset_relative_path(path), pattern)
    real = os.path.realpath(path)
    return any(real in cohort_files(name) for name in names)


def row_resources(index: object) -> dict[str, float] | None:
    """Return the custom ray resources that the row with the given index asks for, so that only the head and the
    nodes whose filter matches its dataset entry (the index, or its first element if it is a tuple or list) can run
    it; None if there is no restriction."""
    filters = cluster_filters()
    if not filters:
        if options.ray_head_cpus == 0 and managed_head_ip() and os.environ.get(CLUSTER_NODES_VARIABLE, "0") == "0":
            raise RuntimeError("ray_head_cpus=0 but the cluster has no remote node to compute the rows.")
        return None
    candidate = index[0] if isinstance(index, (tuple, list)) and index else index
    if not isinstance(candidate, (str, os.PathLike)):
        return None
    relative = dataset_relative_path(os.fspath(candidate))
    mask = sum(1 << i for i, f in enumerate(filters)
               if entry_matches(os.fspath(candidate), normalized_pattern(f.get("pattern"))))
    if mask == 0 and options.ray_head_cpus == 0:
        raise RuntimeError(f"No node of the cluster can run the dataset entry {relative!r}: it matches the `datasets` "
                           "filter of no node and the head has no CPUs (ray_head_cpus=0), so it would wait forever. "
                           "Remove it from the experiment or change the filters.")
    if mask == 2 ** len(filters) - 1:
        return None
    return {f"{GROUP_RESOURCE_PREFIX}{mask}": GROUP_RESOURCE_DEMAND}


#: Environment variable of ray's scheduler: a node is filled up to this fraction of its CPUs before the tasks it
#: submits go to other nodes (ray's default is 0.5). With 0, the tasks go to the least used node.
SPREAD_THRESHOLD_VARIABLE = "RAY_scheduler_spread_threshold"


#: Ray's default temporary dir, which holds one `session_*` folder per ray instance
DEFAULT_RAY_TEMP_DIR = "/tmp/ray"
#: A warning is issued if the disk of the ray temp dir has less than this free (fraction of its capacity, and GB)
LOW_SPACE_FRACTION = 0.10
LOW_SPACE_GB = 20
#: `session_*` folders younger than this (seconds) are never removed
STALE_SESSION_SECONDS = 3600


def clean_stale_sessions(temp_dir: str | None = None) -> int:
    """Remove the `session_*` folders of the ray temp dir that belong to ray instances that are not running anymore
    (they keep the objects they spilled to disk, and fill the disk if ray was killed). A folder is kept if it is the
    target of `session_latest`, was modified less than an hour ago, or any running process mentions it.
    Return the number of folders removed."""
    base = temp_dir or DEFAULT_RAY_TEMP_DIR
    if not os.path.isdir(base):
        return 0
    try:
        command_lines = " ".join(" ".join(p.info["cmdline"] or []) for p in psutil.process_iter(["cmdline"]))
    except Exception:  # pylint: disable=broad-except
        return 0
    removed = 0
    latest = os.path.realpath(os.path.join(base, "session_latest"))
    for name in os.listdir(base):
        path = os.path.join(base, name)
        if not name.startswith("session_") or name == "session_latest" or os.path.islink(path) \
                or not os.path.isdir(path) or os.path.realpath(path) == latest or name in command_lines:
            continue
        try:
            if time.time() - os.path.getmtime(path) < STALE_SESSION_SECONDS:
                continue
        except OSError:
            continue
        shutil.rmtree(path, ignore_errors=True)
        removed += 1
    if removed:
        logger.debug(f"Removed {removed} stale ray session folder(s) of {base}")
    return removed


def warn_if_low_space(temp_dir: str | None = None) -> bool:
    """Warn, once, if the disk of the ray temp dir is almost full: ray spills objects there, and fails to create
    them when it is over 95% full. Return True if the warning was issued."""
    base = temp_dir or DEFAULT_RAY_TEMP_DIR
    probe = base
    while probe and not os.path.exists(probe):
        probe = os.path.dirname(probe)
    try:
        usage = shutil.disk_usage(probe or os.sep)
    except OSError:
        return False
    free_gb = usage.free / 2 ** 30
    if usage.free / usage.total >= LOW_SPACE_FRACTION and free_gb >= LOW_SPACE_GB:
        return False
    logger.warn(f"The disk of the ray temporary folder {base} has only {free_gb:.1f} GB free "
                f"({100 * usage.free / usage.total:.1f}% of {usage.total / 2 ** 30:.0f} GB). Ray spills objects there and "
                "fails when it is over 95% full: free space, or set another folder (--ray_temp_dir; in a container, "
                "mount a bigger disk at /tmp/ray with --engine-opts) and/or a smaller --ray_object_store_gb.")
    return True


def head_start_command(ray_port: int, ray_port_count: int, node_ip: str | None = None, cpu_limit: int | None = None,
                       resources: Mapping[str, float] | None = None, spread: bool = False, temp_dir: str | None = None,
                       object_store_gb: float | None = None) -> str:
    """Return the `ray start --head` command line (a string) of the head node, with the options of the current
    ray command line: the port is the one of the head (GCS) and the rest of ports are consecutive, up to
    ray_port + ray_port_count - 1. node_ip is the address that the head advertises (ray decides if None). If spread
    is True, the tasks submitted by the head go to the least used node instead of filling the head first."""
    return ((f"{SPREAD_THRESHOLD_VARIABLE}=0 " if spread else "")
            + f"ray start --head --include-dashboard false "
            + (f"--node-ip-address {node_ip} " if node_ip else "")
            + f"--port {ray_port} "
              f"--node-manager-port {ray_port + 2} "
              f"--object-manager-port {ray_port + 3} "
              f"--min-worker-port {ray_port + 5} "
              f"--max-worker-port {ray_port + ray_port_count - 1}"
            + (f" --num-cpus {cpu_limit}" if cpu_limit is not None else "")
            + (f" --resources {shlex.quote(json.dumps(resources))}" if resources else "")
            + (f" --temp-dir {shlex.quote(temp_dir)}" if temp_dir else "")
            + (f" --object-store-memory {int(object_store_gb * 2 ** 30)}" if object_store_gb else ""))


class HeadNode:
    """Class used to initialize and stop a ray head node.

    The stop() method must be called after start(), or a ray cluster will
    remain active.
    """

    def __init__(self, ray_port: int, ray_port_count: int) -> None:
        if not is_ray_enabled():
            raise RuntimeError(
                "The ray module is not present or is not available. "
                "Please see "
                "https://uab-dco.github.io/experiment-notebook/cluster_setup.html "
                "for information about how to configure it.")

        assert ray_port == int(ray_port), ray_port
        assert ray_port_count == int(ray_port_count), ray_port_count
        assert 1025 <= ray_port, ray_port
        assert ray_port_count >= 1
        assert ray_port + ray_port_count - 1 <= 65535, (
            ray_port, ray_port_count, ray_port + ray_port_count - 1)
        self.ray_port = int(ray_port)
        self.ray_port_count = int(ray_port_count)
        #: While the head of a cluster of `enb run` runs, the thread that writes which nodes it has
        self.alive_reporter = None
        self.session_password = ''.join(
            random.choices(string.ascii_letters, k=128))
        self.address = managed_head_ip() or self.get_node_ip()

    def start(self) -> None:
        """Start or restart a ray head node.
        """
        with logger.debug_context("Stoping any previous instance of ray..."):
            invocation = "ray stop --force"
            status, output = subprocess.getstatusoutput(invocation)
            if status != 0:
                raise Exception(f"Status = {status} != 0.\n"
                                f"Input={repr(invocation)}].\n"
                                f"Output={repr(output)}")

        clean_stale_sessions(options.ray_temp_dir)
        warn_if_low_space(options.ray_temp_dir)
        managed = managed_head_ip()
        with logger.debug_context(f"Starting ray on port {self.ray_port}"):
            filters = cluster_filters() if managed else []
            row_cpus = int(os.environ.get(CLUSTER_HEAD_CPUS_VARIABLE) or 0) or None
            head_cpus = options.ray_head_cpus if managed and options.ray_head_cpus is not None \
                else (row_cpus if managed and row_cpus else (options.cpu_limit or None))
            invocation = head_start_command(self.ray_port, self.ray_port_count, managed, head_cpus,
                                            group_resources(len(filters)) if filters else None,
                                            spread=bool(managed), temp_dir=options.ray_temp_dir,
                                            object_store_gb=options.ray_object_store_gb)
            status, output = subprocess.getstatusoutput(invocation)
            if status != 0:
                raise RuntimeError(f"Error starting head ray process\n"
                                   f"Command: {repr(invocation)}.\n"
                                   f"Output:{repr(output)}")

        with logger.debug_context(f"Initializing ray client on local port {self.ray_port}"):
            # pylint: disable=protected-access
            # A list of modules imported after initializing enb is passed to the
            # remote workers so that they can replicate the imports.
            modules_needed_remotely = [
                m.__name__ for m in sys.modules.values()
                if hasattr(m, "__name__")
                   and m.__name__ not in options._initial_module_names
                   and not m.__name__.startswith("_")]

            # Workers of nodes started by `enb run` do not have the environment of the head: the path of the project
            # in the nodes is computed here and sent, with the variable that tells that the nodes are managed
            project_path = remote_project_path()
            quiet_node_loss_messages()
            route_autoscaler_output_to_debug()  # before ray.init: it registers the printing function when it connects
            ray.init(address=f"{managed or 'localhost'}:{self.ray_port}",
                     runtime_env=dict(
                         env_vars=dict(
                             **({CLUSTER_HEAD_IP_VARIABLE: managed} if managed else {}),
                             # List of modules to import when enb is imported remotely
                             _needed_modules=str(modules_needed_remotely),
                             # Easy way to determine whether a worker is on a remote node or not
                             _head_node_ip=self.address,
                             # Add the remotely mounted project to sys.path so that ray
                             # can perform adequate deserialization
                             PYTHONPATH=str(project_path),
                         ),
                         # Workers need to chdir to the remotely mounted dir so that
                         # all imports work as expected
                         worker_process_setup_hook=lambda: os.chdir(project_path),
                     ),
                     logging_level=logging.CRITICAL)

        nodes_file = os.environ.get(CLUSTER_NODES_FILE_VARIABLE) if managed else None
        if nodes_file:
            self.alive_reporter = _AliveReporter(os.path.join(os.path.dirname(nodes_file), ALIVE_FILE_NAME))
            self.alive_reporter.start()

        expected = int(os.environ.get(CLUSTER_NODES_VARIABLE, 0)) if managed else 0
        if expected:
            self.wait_for_managed_nodes(expected)


    @staticmethod
    def _joined_nodes() -> int:
        """Number of nodes, besides the head, that are alive in the cluster."""
        return max(0, len([n for n in ray.nodes() if n.get("Alive")]) - 1)

    def wait_for_managed_nodes(self, expected: int) -> None:
        """Wait (up to NODE_WAIT_SECONDS) until the nodes that `enb run` is joining are in the cluster, so that they
        take part from the start. Missing nodes are not waited for: `enb run` keeps trying to join them, and the
        progress box shows their state. Report the cluster."""
        started = time.time()
        with enb._console.startup.phase(f"Waiting for the nodes of the cluster to join (0 of {expected})",
                                        section="cluster") as waiting:
            def joined_nodes() -> int:
                count = self._joined_nodes()
                waiting.update(f"Waiting for the nodes of the cluster to join ({count} of {expected})")
                return count

            joined, absent = wait_until_nodes_joined(
                joined_nodes, lambda: count_absent_nodes(cluster_node_states(), time.time() - started),
                expected)
        if joined < expected:
            logger.debug(f"enb cluster: {joined} of {expected} remote node(s) joined so far "
                         f"({absent} missing).")
        logger.debug(self.status_str)

    def stop(self) -> None:
        """Stop the ray head node. The remote nodes are stopped by `enb run`.
        """
        if self.alive_reporter is not None:
            self.alive_reporter.stop()  # before ray stops, so that the nodes are not seen as gone
            self.alive_reporter = None
        with logger.info_context("Disconnecting from ray"):
            ray.shutdown()

        with logger.info_context("Stopping ray server."):
            # This tiny delay allows error messages from child processes to reach the
            # orchestrating process for logging.
            # It might need to be tuned for distributed computation across networks.
            time.sleep(options.preshutdown_wait_seconds)

            invocation = "ray stop --force"
            status, output = subprocess.getstatusoutput(invocation)
            if status != 0:
                logger.error(
                    "Error stopping ray process. You might need to run `ray stop` manually.\n"
                    f"Command: {repr(invocation)}.\nOutput: {repr(output)}")

    def get_node_ip(self) -> str:
        """The address of the head: the one that `enb run` makes it advertise, if it is managed.
        """
        assert not is_parallel_process()

        try:
            return self._head_node_address
        except AttributeError:
            self._head_node_address = managed_head_ip() or enb._misc.get_node_ip()
            return self._head_node_address

    @property
    def status_str(self) -> str:
        """Return a string reporting the status of the cluster"""
        cpu_str = f"{int(ray.cluster_resources()['CPU'])} virtual CPU cores"
        gpu_str = str(int(ray.cluster_resources()['GPU'])
                      if 'GPU' in ray.cluster_resources() else 0) + \
                  " GPU devices"
        nodes = [n for n in ray.nodes() if n.get("Alive")]
        patterns = {f["node_ip"]: f["pattern"] for f in cluster_filters()}

        def describe(node: Mapping[str, Any]) -> str:
            restriction = patterns.get(node["NodeManagerAddress"])
            return (f"{node['NodeManagerAddress']} ({int(node['Resources'].get('CPU', 0))} CPUs"
                    + (f", only datasets matching {restriction}" if restriction
                       and not default_pattern(restriction) else "") + ")")

        return f"The current enb/ray cluster consists of {len(nodes)} node(s): " \
               + ", ".join(describe(n) for n in nodes) \
               + f". Total: {cpu_str}, {gpu_str}."


# Single HeadNode instance that controls the ray cluster
_head_node = None


def init_ray() -> None:
    """Initialize the ray cluster if it wasn't initialized before.
    """
    # pylint: disable=global-statement
    global _head_node

    if not ray.is_initialized():
        if _head_node is not None:
            _head_node.stop()

        # Initialize cluster of workers
        logger.debug(f"Initializing ray cluster [CPUlimit={options.cpu_limit}]...")
        if not options.disable_swap:
            # From https://github.com/ray-project/ray/issues/10895
            # - allow using swap memory when needed,
            # avoiding early termination of jobs due to that.
            os.environ["RAY_DEBUG_DISABLE_MEMORY_MONITOR"] = "1"  # old ray versions
            os.environ["RAY_memory_monitor_refresh_ms"] = "0"  # current ones: no memory monitor, no preemptive kills

        with enb._console.startup.phase("Starting ray"):
            _head_node = HeadNode(ray_port=options.ray_port,
                                  ray_port_count=options.ray_port_count)
            _head_node.start()
        options.head_address = _head_node.get_node_ip()


def stop_ray() -> None:
    """Stop the ray head node, if one is defined.
    """
    if _head_node is not None:
        _head_node.stop()


def is_parallel_process() -> bool:
    """Return True if and only if the call is made from a remote ray process,
    which can be running in the head node or any of the remote nodes (if any
    is present).
    """
    return os.path.basename(sys.argv[0]) == os.path.basename(
        options.worker_script_name)


def own_node_ip() -> str:
    """The address of the node of this process: in a process of ray, the one that ray was started with there."""
    node = ray._private.worker._global_node if _ray_present else None  # pylint: disable=protected-access
    return node.node_ip_address if node is not None else enb._misc.get_node_ip()


def is_remote_node() -> bool:
    """Return True if and only if the call is performed from a remote ray
    process running on a node different from the head.
    """
    if not is_parallel_process():
        return False
    try:
        if os.environ['_head_node_ip'] == own_node_ip():
            return False
    except KeyError:
        return False
    
    return True




#: Objects put in the object store once and used by many tasks: name -> (object, reference)
_shared_puts = {}


def _put_shared(name: str, value: object):
    """Return the reference to `value` in the object store, putting it only if the same object (or, for the options,
    an equal one) was not put under that name since the last :func:`clear_shared_puts`."""
    entry = _shared_puts.get(name)
    if entry is not None and (entry[0] is value or (name == "__options__" and entry[0] == value)):
        return entry[1]
    reference = ray.put(value)
    _shared_puts[name] = (value, reference)
    return reference


def clear_shared_puts() -> None:
    """Forget the objects put once for many tasks (call it when a batch of tasks was submitted: the objects may
    change afterwards)."""
    _shared_puts.clear()


def parallel_decorator(*args, **kwargs) -> Callable[[Callable], Any]:
    """Wrapper of the @`ray.remote` decorator that automatically updates
    enb.config.options for remote processes, so that they always access the
    intended configuration.
    """
    kwargs["num_cpus"] = kwargs["num_cpus"] if "num_cpus" in kwargs else 1
    kwargs["num_gpus"] = kwargs["num_gpus"] if "num_gpus" in kwargs else 0

    def ray_remote_wrapper(f: Callable):
        enb.logger.debug(f"Wrapping {f} with ray")

        def remote_method_wrapper(_opts, *a, **k):
            """Wrapper for the decorated function f, that updates
            enb.config.options before f is called.
            """
            config.options.update(_opts, trigger_events=False)
            new_level = logger.get_level(config.options.selected_log_level,
                                         config.options.verbose)
            log.logger.selected_log_level = new_level
            builtins.print = logger.print_to_log

            return f(*a, **k)

        method_proxy = ray.remote(*args, **kwargs)(remote_method_wrapper)
        method_proxy.ray_remote = method_proxy.remote
        method_proxy_options = method_proxy.options

        class _WithOptions:
            """Calls `.ray_remote` of the function configured with the given ray options."""

            def __init__(self, **options_kwargs) -> None:
                self.ray_remote = method_proxy_options(**options_kwargs).remote


        def local_side_remote(*a, **k):
            """Wrapper for ray's `.parallel_decorator()` method invoked in
            the local side. It makes sure that `remote_side_wrapper` receives
            the options argument.
            """
            # apply ray.put to all arguments before passing them
            args = []
            args.append(_put_shared("__options__", dict(config.options.items())))
            args.extend(ray.put(argument) for argument in a)
            k = dict(k)
            # Resources that the task needs (to run only in some nodes), not an argument of the function
            resources = k.pop("_ray_resources", None)
            # The node where the task should run, if it can
            node_id = k.pop("_ray_node", None)
            # Names of the arguments that are the same object in all the calls of a batch: put in the object store once
            shared_names = k.pop("_ray_shared", ())
            kwargs = {key: _put_shared(key, value) if key in shared_names else ray.put(value)
                      for key, value in k.items()}
            with (open(os.devnull, "w") as devnull,
                  contextlib.redirect_stdout(devnull)):
                task_options = {}
                if resources:
                    task_options["resources"] = resources
                if node_id:
                    # Label selectors do not move a task away from the node that holds its arguments, affinity does
                    task_options["scheduling_strategy"] = \
                        ray.util.scheduling_strategies.NodeAffinitySchedulingStrategy(node_id, soft=True)
                if task_options:
                    return _WithOptions(**task_options).ray_remote(*args, **kwargs)
                return method_proxy.ray_remote(*args, **kwargs)

        del method_proxy.remote
        method_proxy.start = local_side_remote

        return method_proxy

    return ray_remote_wrapper


def is_ray_id(value: object) -> bool:
    """True if `value` is the id returned by ray for a task."""
    return _ray_present and isinstance(value, ray.ObjectRef)


def get(ids: Sequence, **kwargs) -> list:
    """Call ray's get method with the given arguments. A row that calls it does not hold back the other rows of its
    node meanwhile (see enb.tables._ram_gate): what it waits for may need them to end.
    """
    with enb.tables._ram_gate.waiting_for_other_rows():
        return ray.get(ids, **kwargs)


def cluster_cpu_count() -> int | None:
    """Return the total number of CPUs of the ray cluster (the head and all its nodes), or None if ray is not
    in use or not started yet."""
    if not _ray_present or not is_ray_enabled() or not ray.is_initialized():
        return None
    try:
        return int(ray.cluster_resources().get("CPU", 0)) or None
    except Exception:  # pylint: disable=broad-except
        return None


def head_node_id() -> str | None:
    """In the head, the id of its ray node (to start a row there with `_ray_node`), or None if it cannot be asked."""
    try:
        return ray.get_runtime_context().get_node_id() if _ray_present and ray.is_initialized() else None
    except Exception:  # pylint: disable=broad-except
        return None


def worker_node() -> tuple[str, str, str] | None:
    """In a process of a ray cluster, return (node id, ip, host name) of the node where it runs. Return None if ray is
    not in use in this process (e.g., a worker of the local pool) or cannot be asked."""
    if not _ray_present or not ray.is_initialized():
        return None
    try:
        return ray.get_runtime_context().get_node_id(), ray.util.get_node_ip_address(), socket.gethostname()
    except Exception:  # pylint: disable=broad-except
        return None


def cluster_node_names() -> dict[str, str]:
    """Return a dict ip -> address in the cluster CSV of the remote nodes, or an empty one if it cannot be read."""
    try:
        import enb.parallel._cluster  # pylint: disable=import-outside-toplevel,redefined-outer-name,reimported
        return {node.node_ip: node.address
                for node in enb.parallel._cluster.read_cluster_csv(options.ssh_cluster_csv_path)}
    except Exception:  # pylint: disable=broad-except
        return {}


def identify_node(node_id: str, ip: str, hostname: str) -> tuple[bool, str]:
    """In the head, return (True if it is the head, name) of the node that `worker_node` described, with the same
    name that `nodes_snapshot` gives it."""
    try:
        head = node_id == ray.get_runtime_context().get_node_id()
    except Exception:  # pylint: disable=broad-except
        head = False
    return head, hostname if head else cluster_node_names().get(ip) or hostname


def nodes_snapshot() -> list[dict[str, Any]] | None:
    """Return a list with a dict per alive node of the ray cluster, the head first (then by name): `node_id`, `ip`,
    `hostname`, `name` (the address in the cluster CSV for the remote nodes, the host name for the head), `cpus`, `running` (CPUs in use
    now, i.e. the jobs) and `head`. Return None if ray is not in use, not started yet, or cannot be asked."""
    if not _ray_present or not is_ray_enabled() or not ray.is_initialized():
        return None
    try:
        import ray._private.state as ray_state  # pylint: disable=import-outside-toplevel
        head_ip = ray.util.get_node_ip_address()
        available = ray_state.available_resources_per_node()
        names = cluster_node_names()
        snapshot = []
        for node in ray.nodes():
            if not node.get("Alive"):
                continue
            ip = node["NodeManagerAddress"]
            cpus = float(node.get("Resources", {}).get("CPU", 0))
            free = float(available.get(node["NodeID"], {}).get("CPU", 0))
            hostname = node.get("NodeManagerHostname", "") or ip
            snapshot.append(dict(node_id=node["NodeID"], ip=ip, hostname=hostname, head=ip == head_ip, cpus=int(cpus),
                                 gpus=int(float(node.get("Resources", {}).get("GPU", 0))),
                                 running=max(0, int(round(cpus - free))),
                                 name=hostname if ip == head_ip else names.get(ip) or hostname))
        snapshot.sort(key=lambda node: (not node["head"], node["name"]))
        return snapshot
    except Exception as ex:  # pylint: disable=broad-except
        enb.logger.debug(f"Cannot read the nodes of the ray cluster: {ex!r}")
        return None


def get_completed_pending_ids(ids: Sequence, timeout: float = 0) -> tuple[list, list]:
    """Return the list of completed and pending ids.
    """
    with enb.tables._ram_gate.waiting_for_other_rows() if timeout != 0 else contextlib.nullcontext():
        return ray.wait(ids, num_returns=len(ids), timeout=timeout)

def chdir_project_root() -> None:
    """When invoked, it changes the current working dir to the project's root. It will be
    the remote mount point if the node is remote, otherwise the directory containing
    the invoking script.
    """
    if is_remote_node():
        os.chdir(os.path.expanduser(remote_project_path()))
    elif not enb.is_enb_cli:
        os.chdir(options.project_root)

def fix_imports() -> None:
    """An environment variable is passed to the children processes for them
    to be able to import all modules that were imported after loading enb.
    This prevents the remote functions to fail the deserialization process
    due to missing definitions.
    """
    chdir_project_root()

    if is_remote_node():
        imported_modules = set()
        for module_name in sorted(
                ast.literal_eval(os.environ['_needed_modules'])):
            try:
                importlib.import_module(module_name)
                imported_modules.add(module_name)
            except ImportError as _ex:
                module_parts = module_name.split(".")
                for i in range(1, len(module_parts) - 1):
                    if ".".join(module_parts[:i]) in imported_modules:
                        break
                    logger.error(f"Error importing module {repr(module_name)}: {repr(_ex)}.")
