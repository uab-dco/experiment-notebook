#!/usr/bin/env python3
"""Tools to execute functions in remote using the ray library
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2019/11/21"

import os
import sys
import json
import re
import glob
import logging
import math
import threading
import time
import builtins
import ast
import shlex
import shutil
import string
import subprocess
import random
import signal
import platform
import importlib
import psutil
import pandas as pd
import textwrap
import itertools
import contextlib

import enb
from . import config
from .config import options
from . import log
from .log import logger

# Ray is only expected to be available on linux nodes when clustering is desired.
# pylint: disable=invalid-name
try:
    import ray

    _ray_present = True
except ImportError as ex:
    _ray_present = False

# Flags indicating whether external tools are present
_ssh_present = shutil.which("ssh") is not None
_sshfs_present = shutil.which("sshfs") is not None
_dpipe_present = shutil.which("dpipe") is not None
_ray_cli_present = shutil.which("ray") is not None
_ray_disabled_warning_issued = False


#: Environment variable that `enb run` sets in the stage container when the remote nodes of the cluster are managed
#: by the host (see enb.cluster): its value is the address that the head advertises.
CLUSTER_HEAD_IP_VARIABLE = "ENB_CLUSTER_HEAD_IP"
#: Number of remote nodes that `enb run` starts, and the file where it writes the addresses of those that could not
CLUSTER_NODES_VARIABLE = "ENB_CLUSTER_NODES"
CLUSTER_FAILED_FILE_VARIABLE = "ENB_CLUSTER_FAILED_FILE"
#: CPUs of the head, from the cpu_limit of its row in the cluster CSV (the option ray_head_cpus has priority)
CLUSTER_HEAD_CPUS_VARIABLE = "ENB_CLUSTER_HEAD_CPUS"
#: JSON list, one item per remote node in the order of the cluster CSV, with the "node_ip" of the node and the
#: "pattern" (a regular expression, see :func:`path_matches`) of the dataset entries that the node may run; set by
#: `enb run`
CLUSTER_FILTERS_VARIABLE = "ENB_CLUSTER_FILTERS"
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


def managed_head_ip():
    """Return the address the head advertises if the remote nodes are started by `enb run` on the host, else None."""
    return os.environ.get(CLUSTER_HEAD_IP_VARIABLE) or None


def remote_project_path():
    """Return the path of the project in the remote nodes."""
    return MANAGED_PROJECT_DIR if managed_head_ip() else RemoteNode.remote_project_mount_path


def wait_until_nodes_joined(count_joined, count_failed, expected, timeout_seconds=NODE_WAIT_SECONDS,
                            poll_seconds=2, sleep=time.sleep, now=time.time):
    """Wait until `expected` nodes joined or failed to start (count_joined() + count_failed() >= expected), or the
    timeout expires. Return (joined, failed) at that moment."""
    deadline = now() + timeout_seconds
    while True:
        joined, failed = count_joined(), count_failed()
        if joined + failed >= expected or now() >= deadline:
            return joined, failed
        sleep(poll_seconds)


def is_ray_enabled():
    """Return True if and only if ray is available and the current platform
    is one of the supported for ray clustering (currently only linux).
    """
    # pylint: disable=global-statement
    global _ray_disabled_warning_issued

    # ray is only enabled if an ssh cluster configuration file is provided
    if not options.ssh_cluster_csv_path:
        return False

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

    # The ssh, sshfs and dpipe tools are used by the host, not here, when `enb run` manages the nodes
    if managed_head_ip():
        return True

    # ray is disabled in any of the needed tools are missing
    failing_tool = None
    needed_package = None
    if not _ssh_present:
        failing_tool = "ssh"
    elif not _sshfs_present:
        failing_tool = "sshfs" if not options.no_remote_mount_needed else None
    elif not _dpipe_present:
        failing_tool = "dpipe" if not options.no_remote_mount_needed else None
        needed_package = "vde2"
    if failing_tool:
        if not _ray_disabled_warning_issued:
            enb.logger.warn(
                f"An enb cluster configuration was selected "
                f"({repr(options.ssh_cluster_csv_path)}) "
                f"but {failing_tool} was not found in the path. "
                f"No remote nodes will be used in this session.\n"
                f"Please install "
                f"{needed_package if needed_package is not None else failing_tool} "
                f"in your system and/or fix the path it and retry.")
            _ray_disabled_warning_issued = True
        return False

    return True


def normalized_pattern(pattern):
    """Return the regular expression of a node filter: empty or a lone `*` mean every dataset entry (`.*`).
    Raise ValueError if it is not a valid regular expression."""
    pattern = (pattern or "").strip()
    if pattern in ("", "*"):
        return ".*"
    try:
        re.compile(pattern)
    except re.error as ex:
        raise ValueError(f"Invalid regular expression {pattern!r} in the datasets filter of a cluster node: "
                         f"{ex}") from ex
    return pattern


def default_pattern(pattern):
    """True if the filter allows every dataset entry."""
    return normalized_pattern(pattern) == ".*"


def cluster_filters():
    """Return the list of dicts (node_ip, pattern) of the remote nodes of the cluster, or [] if no node has a filter
    (or the cluster is not managed by `enb run`)."""
    try:
        return json.loads(os.environ[CLUSTER_FILTERS_VARIABLE])
    except (KeyError, ValueError):
        return []


def group_resources(node_count, bit=None):
    """Return the dict of custom ray resources of a node (bit is its position in the cluster CSV) or, if bit is
    None, of the head: one per subset of the remote nodes (the subsets that contain the node)."""
    if node_count > MAX_FILTERED_NODES:
        raise ValueError(f"At most {MAX_FILTERED_NODES} remote nodes are supported when some node has a "
                         f"dataset filter (found {node_count}).")
    return {f"{GROUP_RESOURCE_PREFIX}{mask}": GROUP_RESOURCE_AMOUNT for mask in range(2 ** node_count)
            if bit is None or (mask >> bit) & 1}


def dataset_relative_path(path):
    """Return `path` (a dataset entry) relative to the base dataset dir, with '/' as separator, trying also the real
    paths (the dataset dir is usually a symbolic link); `path` itself if it is not inside it."""
    base = options.base_dataset_dir
    for candidate, reference in ((os.path.abspath(path), os.path.abspath(base)),
                                 (os.path.realpath(path), os.path.realpath(base))):
        relative = os.path.relpath(candidate, reference)
        if relative != os.pardir and not relative.startswith(os.pardir + os.sep):
            return relative.replace(os.sep, "/")
    return path.replace(os.sep, "/")


def path_matches(relative_path, pattern):
    """True if the regular expression (searched, not anchored) matches the path of the dataset entry relative to the
    base dataset dir, with '/' as separator, e.g. `raw/cohort2/landsat8_biome/scene.raw`. Alternatives can be joined with
    `|`, e.g. `mhdc|aviris_moffett`."""
    return re.search(normalized_pattern(pattern), relative_path) is not None


def row_resources(index):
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
    mask = sum(1 << i for i, f in enumerate(filters) if path_matches(relative, f.get("pattern")))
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


def clean_stale_sessions(temp_dir=None):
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


def warn_if_low_space(temp_dir=None):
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


def head_start_command(ray_port, ray_port_count, node_ip=None, cpu_limit=None, resources=None, spread=False,
                       temp_dir=None, object_store_gb=None):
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

    def __init__(self, ray_port, ray_port_count):
        if not is_ray_enabled():
            raise RuntimeError(
                "The ray module is not present or is not available. "
                "Please see "
                "https://miguelinux314.github.io/experiment-notebook/cluster_setup.html "
                "for information about how to configure it.")

        assert ray_port == int(ray_port), ray_port
        assert ray_port_count == int(ray_port_count), ray_port_count
        assert 1025 <= ray_port, ray_port
        assert ray_port_count >= 1
        assert ray_port + ray_port_count - 1 <= 65535, (
            ray_port, ray_port_count, ray_port + ray_port_count - 1)
        self.ray_port = int(ray_port)
        self.ray_port_count = int(ray_port_count)
        self.session_password = ''.join(
            random.choices(string.ascii_letters, k=128))
        # List of RemoteNode instances started by this head node
        self.remote_nodes = []
        self.address = managed_head_ip() or self.get_node_ip()

    def start(self):
        """Start or restart a ray head node.
        """
        with logger.info_context("Stoping any previous instance of ray..."):
            invocation = "ray stop --force"
            status, output = subprocess.getstatusoutput(invocation)
            if status != 0:
                raise Exception(f"Status = {status} != 0.\n"
                                f"Input={repr(invocation)}].\n"
                                f"Output={repr(output)}")

        clean_stale_sessions(options.ray_temp_dir)
        warn_if_low_space(options.ray_temp_dir)
        managed = managed_head_ip()
        with logger.info_context(f"Starting ray on port {self.ray_port}"):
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

        with logger.info_context(f"Initializing ray client on local port {self.ray_port}"):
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
            ray.init(address=f"{managed or 'localhost'}:{self.ray_port}",
                     runtime_env=dict(
                         env_vars=dict(
                             **({CLUSTER_HEAD_IP_VARIABLE: managed} if managed else {}),
                             # List of modules to import when enb is imported remotely
                             _needed_modules=str(modules_needed_remotely),
                             # Easy way to determine whether a worker is on a remote node or not
                             _head_node_ip=enb.misc.get_node_ip(),
                             # Add the remotely mounted project to sys.path so that ray
                             # can perform adequate deserialization
                             PYTHONPATH=str(project_path
                                            if options.ssh_cluster_csv_path else options.project_root),
                         ),
                         # Workers need to chdir to the remotely mounted dir so that
                         # all imports work as expected
                         worker_process_setup_hook=lambda: os.chdir(project_path),
                     ),
                     logging_level=logging.CRITICAL)

        expected = int(os.environ.get(CLUSTER_NODES_VARIABLE, 0)) if managed else 0
        if expected:
            self.wait_for_managed_nodes(expected)

        if options.ssh_cluster_csv_path and not managed:
            failing_tool = None
            needed_package = None
            if not _ssh_present:
                failing_tool = "ssh"
            elif not _sshfs_present:
                failing_tool = "sshfs" if not options.no_remote_mount_needed else None
            elif not _dpipe_present:
                failing_tool = "dpipe" if not options.no_remote_mount_needed else None
                needed_package = "vde2"
            if failing_tool:
                requirements = needed_package if needed_package is not None \
                    else failing_tool
                enb.logger.warn(
                    f"An enb cluster configuration was selected "
                    f"({repr(options.ssh_cluster_csv_path)}) "
                    f"but {failing_tool} was not found in the path. "
                    f"No remote nodes will be used in this session.\n"
                    f"Please install {requirements} "
                    f"in your system and/or fix the path it and retry.")
            else:
                if not os.path.exists(options.ssh_cluster_csv_path):
                    raise ValueError(
                        "The cluster configuration file was set to "
                        f"{repr(options.ssh_cluster_csv_path)} "
                        "but it does not exist. "
                        "Either set enb.config.options.ssh_cluster_csv_path to None "
                        "or to an existing file. See "
                        "https://miguelinux314.github.io/experiment-notebook/installation.html"
                        " for more details.")

                self.remote_nodes = self.parse_cluster_config_csv(options.ssh_cluster_csv_path)
                logger.info(f"Connecting {len(self.remote_nodes)} remote nodes.")
                connected_nodes = []
                for rn in self.remote_nodes:
                    logger.info(f"Connecting to {rn}")
                    try:
                        rn.connect()
                        connected_nodes.append(rn)
                    except RuntimeError as connection_ex:
                        reason_str = textwrap.indent("\n".join(
                            itertools.chain(
                                *(textwrap.wrap(line, shutil.get_terminal_size()[0] - 6)
                                  for line in
                                  repr(connection_ex).replace(r"\n", "\n").splitlines()))),
                            " " * 4)

                        logger.warn(
                            f"Cannot connect to {rn.address}:{rn.ssh_port}. Reason:\n" +
                            reason_str +
                            f".\nExecution will continue without node {rn.address}:{rn.ssh_port}.")
                self.remote_nodes = connected_nodes
                logger.info(f"Done connecting {len(self.remote_nodes)} remote nodes.")

    @staticmethod
    def _joined_nodes():
        """Number of nodes, besides the head, that are alive in the cluster."""
        return max(0, len([n for n in ray.nodes() if n.get("Alive")]) - 1)

    @staticmethod
    def _failed_nodes():
        """Number of nodes that `enb run` could not start (it writes one address per line in a file)."""
        try:
            with open(os.environ[CLUSTER_FAILED_FILE_VARIABLE]) as failed_file:
                return len([line for line in failed_file.read().splitlines() if line.strip()])
        except (KeyError, OSError):
            return 0

    def wait_for_managed_nodes(self, expected):
        """Wait (up to NODE_WAIT_SECONDS) until the `expected` nodes that `enb run` starts joined the cluster, or
        were reported as failed, so that no chunk is dispatched before them. Warn about the nodes that are not
        there, and report the cluster."""
        with logger.info_context(f"Waiting for the {expected} remote node(s) of the cluster to join"):
            joined, failed = wait_until_nodes_joined(self._joined_nodes, self._failed_nodes, expected)
        if joined < expected:
            logger.warn(f"enb cluster: {joined} of {expected} remote node(s) joined "
                        f"({failed} failed to start, {expected - joined - failed} did not join in "
                        f"{NODE_WAIT_SECONDS} s). Going on without the rest.")
        logger.verbose(self.status_str)

    def stop(self):
        """Stop the ray head node after disconnecting from all remote nodes.
        """
        with logger.info_context("Disconnecting from ray"):
            ray.shutdown()

        if self.remote_nodes:
            with logger.info_context("Stopping remote nodes...\n",
                                     msg_after="disconnected all remote nodes."):
                for rn in self.remote_nodes:
                    rn.disconnect()
            self.remote_nodes = []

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

    def parse_cluster_config_csv(self, csv_path):
        """Read a CSV defining remote nodes and return a list with as many
        RemoteNode as data rows in the CSV.
        """

        def clean_value(s, default_value=None):
            return s if (isinstance(s, str) and s) or not math.isnan(s) else default_value

        return [RemoteNode(
            address=clean_value(row["address"], None),
            ssh_user=clean_value(row["ssh_user"], os.getlogin()),
            ssh_port=clean_value(row["ssh_port"], 22),
            local_ssh_file=clean_value(row["local_ssh_file"], None),
            cpu_limit=clean_value(row["cpu_limit"], None),
            head_node=self)
            for _, row in pd.read_csv(csv_path, comment="#").iterrows()]

    def get_node_ip(self):
        """Adapted from https://stackoverflow.com/a/166589/992926.
        """
        assert not is_parallel_process()

        try:
            return self._head_node_address
        except AttributeError:
            self._head_node_address = enb.misc.get_node_ip()
            return self._head_node_address

    @property
    def status_str(self):
        """Return a string reporting the status of the cluster"""
        cpu_str = f"{int(ray.cluster_resources()['CPU'])} virtual CPU cores"
        gpu_str = str(int(ray.cluster_resources()['GPU'])
                      if 'GPU' in ray.cluster_resources() else 0) + \
                  " GPU devices"
        if managed_head_ip():
            nodes = [n for n in ray.nodes() if n.get("Alive")]
            patterns = {f["node_ip"]: f["pattern"] for f in cluster_filters()}

            def describe(node):
                restriction = patterns.get(node["NodeManagerAddress"])
                return (f"{node['NodeManagerAddress']} ({int(node['Resources'].get('CPU', 0))} CPUs"
                        + (f", only datasets matching {restriction}" if restriction
                           and not default_pattern(restriction) else "") + ")")

            return f"The current enb/ray cluster consists of {len(nodes)} node(s): " \
                   + ", ".join(describe(n) for n in nodes) \
                   + f". Total: {cpu_str}, {gpu_str}."
        remote_node_str = "\n\t\t * ".join(str(rn) for rn in self.remote_nodes)

        return f"The current enb/ray cluster consists of:\n" \
               f"\t- {len(self.remote_nodes) + 1} total nodes.\n" + \
            ((f"\t- {len(self.remote_nodes)} remote nodes:"
              f"\n\t\t * {remote_node_str}\n") if self.remote_nodes else "") + \
            f"\t- {cpu_str}.\n" \
            f"\t- {gpu_str}."


# Single HeadNode instance that controls the ray cluster
_head_node = None


class RemoteNode:
    """Represent a remote node of the cluster, with tools to connect via ssh.
    """
    # pylint: disable=too-many-instance-attributes
    remote_project_mount_path = os.path.join(enb.user_config_dir, "remote_mount")

    def __init__(self, address, ssh_port, head_node, ssh_user=None,
                 local_ssh_file=None, cpu_limit=None,
                 remote_mount_needed=None):
        # pylint: disable=too-many-arguments
        assert is_ray_enabled()

        self.address = address
        self.ssh_user = ssh_user
        self.ssh_port = ssh_port
        self.local_ssh_file = local_ssh_file
        self.head_node = head_node
        self.mount_popen = None
        self.cpu_limit = cpu_limit
        if self.cpu_limit is not None and self.cpu_limit <= 0:
            self.cpu_limit = None
        self.remote_mount_needed = not options.no_remote_mount_needed \
            if remote_mount_needed is None else remote_mount_needed

    def connect(self):
        """Connect to a remote ray head node.
        """
        assert not is_parallel_process()

        ssh_address = \
            f"{self.ssh_user + '@' if self.ssh_user else ''}{self.address}"

        # Create remote_node_folder_path on the remote host if not existing
        with logger.info_context(f"Stopping ray on {self.address}"):
            invocation = \
                f"ssh -p {self.ssh_port if self.ssh_port else 22} " \
                f"-i {self.local_ssh_file if self.local_ssh_file else ''} " \
                f"{ssh_address} " \
                f"ray stop --force"
            status, output = subprocess.getstatusoutput(invocation)
            if status != 0:
                raise RuntimeError(
                    f"Error stopping remote ray process on {self}.\n"
                    f"Command: {repr(invocation)}.\nOutput: {repr(output)}")

        if self.remote_mount_needed:
            # Create remote_node_folder_path on the remote host if not existing
            with logger.info_context(
                    f"Creating remote mount point on {self.address}"):
                invocation = f"ssh -p {self.ssh_port if self.ssh_port else 22} " \
                             f"{'-i ' + self.local_ssh_file if self.local_ssh_file else ''} " \
                             f"{self.ssh_user + '@' if self.ssh_user else ''}{self.address} " \
                             f"mkdir -p {self.remote_project_mount_path}"
                status, output = subprocess.getstatusoutput(invocation)
                if status != 0:
                    raise RuntimeError(
                        f"Error creating remote mount point on {self}.\n"
                        f"Command: {repr(invocation)}.\nOutput: {repr(output)}")

            # Umount remote_node_folder_path on the remote host if previously mounted
            with logger.info_context(
                    f"Unmounting remote mount point on {self.address} (if it was mounted)"):
                invocation = f"ssh -p {self.ssh_port if self.ssh_port else 22} " \
                             f"{'-i ' + self.local_ssh_file if self.local_ssh_file else ''} " \
                             f"{self.ssh_user + '@' if self.ssh_user else ''}{self.address} " \
                             f"umount {self.remote_project_mount_path}"
                subprocess.getstatusoutput(invocation)

            # Mount the project root on remote_node_folder_path - use a separate process
            self.mount_project_remotely()
        else:
            enb.logger.debug(f"{self}: Not mounting via sshfs because "
                             f"self.mount_remotely={self.remote_mount_needed}")

        with logger.info_context(f"Starting ray process on {self.address}"):
            invocation = \
                f"ssh -p {self.ssh_port if self.ssh_port else 22} " \
                f"{'-i ' + self.local_ssh_file if self.local_ssh_file else ''} " \
                f"{self.ssh_user + '@' if self.ssh_user else ''}{self.address} " \
                f"ray start --address " \
                f"{self.head_node.address}:{self.head_node.ray_port} " \
                f"--node-manager-port {self.head_node.ray_port + 2} " \
                f"--object-manager-port {self.head_node.ray_port + 3} " \
                f"--min-worker-port {self.head_node.ray_port + 5} " \
                f"--max-worker-port " \
                f"{self.head_node.ray_port + self.head_node.ray_port_count - 1}" \
                + (f" --num-cpus {self.cpu_limit}" if self.cpu_limit else "")
            status, output = subprocess.getstatusoutput(invocation)
            if status != 0:
                raise RuntimeError(f"Error starting remote ray on {self}.\n"
                                   f"Command: {repr(invocation)}.\nOutput: {repr(output)}")

    def mount_project_remotely(self):
        """Use sshfs to mount the remote project folder into the remote node.
        """
        # Mount the project root on remote_node_folder_path
        invocation = f"dpipe /usr/lib/openssh/sftp-server = " \
                     f"ssh -p {self.ssh_port if self.ssh_port else 22} " \
                     f"{'-i ' + self.local_ssh_file if self.local_ssh_file else ''} " \
                     f"{self.ssh_user + '@' if self.ssh_user else ''}{self.address} " \
                     f"sshfs :{options.project_root} {self.remote_project_mount_path} " \
                     "-C -o sshfs_sync -o slave"

        # pylint: disable=consider-using-with,subprocess-popen-preexec-fn
        self.mount_popen = subprocess.Popen(
            invocation, stdout=subprocess.PIPE,
            preexec_fn=os.setsid, shell=True)
        # pylint: enable=consider-using-with,subprocess-popen-preexec-fn

        remote_mount_thread = threading.Thread(
            target=self.mount_popen.communicate, daemon=True)
        remote_mount_thread.start()

        remote_mount_thread.join(timeout=1)
        if not remote_mount_thread.is_alive():
            raise RuntimeError(
                "Error mounting project folder remotely "
                "(is sshfs installed in the remote node?)")

    def disconnect(self):
        """Disconnect from a remote node.
        """
        assert not is_parallel_process()

        # Create remote_node_folder_path on the remote host if not existing
        with logger.info_context(f"Disconnecting {self.address} (stopping ray)"):
            invocation = f"ssh -p {self.ssh_port if self.ssh_port else 22} " \
                         f"{'-i ' + self.local_ssh_file if self.local_ssh_file else ''} " \
                         f"{self.ssh_user + '@' if self.ssh_user else ''}{self.address} " \
                         f"ray stop --force"
            status, output = subprocess.getstatusoutput(invocation)
            if status != 0:
                logger.debug(f"Error disconnecting {self}. "
                             f"Command: {repr(invocation)}.\nOutput: {repr(output)}")

        if self.remote_mount_needed:
            target_str = f"{self.ssh_user + '@' if self.ssh_user else ''}{self.address} " \
                         f"sshfs :{options.project_root}"
            for proc in psutil.process_iter():
                cmd_str = " ".join(proc.cmdline())
                if target_str in cmd_str:
                    try:
                        os.kill(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        logger.info(
                            f"Cannot kill previously found process {proc.pid}")

    def __repr__(self):
        return f"{self.__class__.__name__}(address={self.address}, " \
               f"ssh_port={self.ssh_port}, ssh_user={self.ssh_user}, " \
               f"local_ssh_file={self.local_ssh_file}, " \
               f"cpu_limit={self.cpu_limit})"


def init_ray():
    """Initialize the ray cluster if it wasn't initialized before.
    """
    # pylint: disable=global-statement
    global _head_node

    if not ray.is_initialized():
        if _head_node is not None:
            _head_node.stop()

        # Initialize cluster of workers
        logger.info(f"Initializing ray cluster [CPUlimit={options.cpu_limit}]...")
        if not options.disable_swap:
            # From https://github.com/ray-project/ray/issues/10895
            # - allow using swap memory when needed,
            # avoiding early termination of jobs due to that.
            os.environ["RAY_DEBUG_DISABLE_MEMORY_MONITOR"] = "1"  # old ray versions
            os.environ["RAY_memory_monitor_refresh_ms"] = "0"  # current ones: no memory monitor, no preemptive kills

        _head_node = HeadNode(ray_port=options.ray_port,
                              ray_port_count=options.ray_port_count)
        _head_node.start()
        options.head_address = _head_node.get_node_ip()
        if not managed_head_ip():
            logger.verbose(_head_node.status_str + "\n")


def stop_ray():
    """Stop the ray head node, if one is defined.
    """
    if _head_node is not None:
        _head_node.stop()


def is_parallel_process():
    """Return True if and only if the call is made from a remote ray process,
    which can be running in the head node or any of the remote nodes (if any
    is present).
    """
    return os.path.basename(sys.argv[0]) == os.path.basename(
        options.worker_script_name)


def is_remote_node():
    """Return True if and only if the call is performed from a remote ray
    process running on a node different from the head.
    """
    if not is_parallel_process():
        return False
    try:
        if os.environ['_head_node_ip'] == enb.misc.get_node_ip():
            return False
    except KeyError:
        return False
    
    return True




#: Objects put in the object store once and used by many tasks: name -> (object, reference)
_shared_puts = {}


def _put_shared(name, value):
    """Return the reference to `value` in the object store, putting it only if the same object (or, for the options,
    an equal one) was not put under that name since the last :func:`clear_shared_puts`."""
    entry = _shared_puts.get(name)
    if entry is not None and (entry[0] is value or (name == "__options__" and entry[0] == value)):
        return entry[1]
    reference = ray.put(value)
    _shared_puts[name] = (value, reference)
    return reference


def clear_shared_puts():
    """Forget the objects put once for many tasks (call it when a batch of tasks was submitted: the objects may
    change afterwards)."""
    _shared_puts.clear()


def parallel_decorator(*args, **kwargs):
    """Wrapper of the @`ray.remote` decorator that automatically updates
    enb.config.options for remote processes, so that they always access the
    intended configuration.
    """
    kwargs["num_cpus"] = kwargs["num_cpus"] if "num_cpus" in kwargs else 1
    kwargs["num_gpus"] = kwargs["num_gpus"] if "num_gpus" in kwargs else 0

    def ray_remote_wrapper(f):
        enb.logger.debug(f"Wrapping {f} with ray")

        def remote_method_wrapper(_opts, *a, **k):
            """Wrapper for the decorated function f, that updates
            enb.config.options before f is called.
            """
            config.options.update(_opts, trigger_events=False)
            new_level = logger.get_level(logger.level_message.name,
                                         config.options.verbose)
            log.logger.selected_log_level = new_level
            builtins.print = logger.print_to_log

            return f(*a, **k)

        method_proxy = ray.remote(*args, **kwargs)(remote_method_wrapper)
        method_proxy.ray_remote = method_proxy.remote
        method_proxy_options = method_proxy.options

        class _WithOptions:
            """Calls `.ray_remote` of the function configured with the given ray options."""

            def __init__(self, **options_kwargs):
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
            # Names of the arguments that are the same object in all the calls of a batch: put in the object store once
            shared_names = k.pop("_ray_shared", ())
            kwargs = {key: _put_shared(key, value) if key in shared_names else ray.put(value)
                      for key, value in k.items()}
            with (open(os.devnull, "w") as devnull,
                  contextlib.redirect_stdout(devnull)):
                if resources:
                    return _WithOptions(resources=resources).ray_remote(*args, **kwargs)
                return method_proxy.ray_remote(*args, **kwargs)

        del method_proxy.remote
        method_proxy.start = local_side_remote

        return method_proxy

    return ray_remote_wrapper


def get(ids, **kwargs):
    """Call ray's get method with the given arguments.
    """
    return ray.get(ids, **kwargs)


def cluster_cpu_count():
    """Return the total number of CPUs of the ray cluster (the head and all its nodes), or None if ray is not
    in use or not started yet."""
    if not _ray_present or not is_ray_enabled() or not ray.is_initialized():
        return None
    try:
        return int(ray.cluster_resources().get("CPU", 0)) or None
    except Exception:  # pylint: disable=broad-except
        return None


def nodes_snapshot():
    """Return a list with a dict per alive node of the ray cluster, the head first (then by name): `ip`, `hostname`,
    `name` (the address in the cluster CSV for the remote nodes, the host name for the head), `cpus`, `running` (CPUs in use
    now, i.e. the jobs) and `head`. Return None if ray is not in use, not started yet, or cannot be asked."""
    if not _ray_present or not is_ray_enabled() or not ray.is_initialized():
        return None
    try:
        import ray._private.state as ray_state  # pylint: disable=import-outside-toplevel
        head_ip = ray.util.get_node_ip_address()
        available = ray_state.available_resources_per_node()
        names = {}
        try:
            import enb.cluster  # pylint: disable=import-outside-toplevel
            names = {node.node_ip: node.address for node in enb.cluster.read_cluster_csv(options.ssh_cluster_csv_path)}
        except Exception:  # pylint: disable=broad-except
            pass
        snapshot = []
        for node in ray.nodes():
            if not node.get("Alive"):
                continue
            ip = node["NodeManagerAddress"]
            cpus = float(node.get("Resources", {}).get("CPU", 0))
            free = float(available.get(node["NodeID"], {}).get("CPU", 0))
            hostname = node.get("NodeManagerHostname", "") or ip
            snapshot.append(dict(ip=ip, hostname=hostname, head=ip == head_ip, cpus=int(cpus),
                                 running=max(0, int(round(cpus - free))),
                                 name=hostname if ip == head_ip else names.get(ip) or hostname))
        snapshot.sort(key=lambda node: (not node["head"], node["name"]))
        return snapshot
    except Exception as ex:  # pylint: disable=broad-except
        enb.logger.debug(f"Cannot read the nodes of the ray cluster: {ex!r}")
        return None


def get_completed_pending_ids(ids, timeout=0):
    """Return the list of completed and pending ids.
    """
    return ray.wait(ids, num_returns=len(ids), timeout=timeout)

def chdir_project_root():
    """When invoked, it changes the current working dir to the project's root. It will be
    the remote mount point if the node is remote, otherwise the directory containing
    the invoking script.
    """
    if is_remote_node():
        os.chdir(os.path.expanduser(remote_project_path()))
    elif not enb.is_enb_cli:
        os.chdir(options.project_root)

def fix_imports():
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
