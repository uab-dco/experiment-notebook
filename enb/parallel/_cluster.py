#!/usr/bin/env python3
"""Host-side management of the remote nodes of a multi-host ray cluster used by `enb run`.

`enb run` runs on the host, outside the container. When a cluster CSV is selected (``--ssh_cluster_csv_path``, or
``--ssh_csv``, given among the script options), the head of the ray cluster is the stage container itself
(started with host networking) and every remote node runs the very same container image under the container engine
of that node (podman, rootless, or docker). This module does the work of the host:

- it connects to each node with ``ssh <address>`` (and nothing else: the host name, port, user and keys are
  whatever the user's ``~/.ssh/config`` resolves for that address; the user has to make
  ``ssh <address> true`` work without any interaction),
- it sends the image (``<engine> save | ssh <address> <engine> load``) if the node does not have it already,
- it copies the code of the project with rsync into ``~/.config/enb/remote/<project path with '-' as separator>/``
  of the node, which is mounted as ``/work`` in the container of the node, just as in the head,
- the folders that the project's symbolic links point to (e.g. datasets) that do not exist in a node are mounted
  there, read only, with sshfs through ``dpipe`` (package vde2; the host starts it, so the node needs no ssh access
  to the host) and cached in the RAM of the node, and bind-mounted in the container at the same path as in the head,
- it starts ``ray start --address <head ip>:<port>`` in a container of the node once the head is up, and removes
  that container when the stage ends,
- while a stage runs, it watches the nodes and joins again those that are missing (off, rebooted, unreachable, or
  whose setup failed), see :class:`NodeLink`. It prints nothing then: the state of each node is written to a file
  that the head reads, and the progress box shows it,
- it tells which firewall rules (ufw) the head and the nodes need, bound to the address of the peer.

The cluster CSV is the same file in every node of the cluster. It has one row per node, the one that runs `enb run`
(the head) included, with these columns (lines starting with ``#`` are comments):

- ``address``: what is passed to ssh (typically a ``Host`` alias of ``~/.ssh/config``). Not used for the head.
- ``node_ip``: the address of the node, the one the other nodes reach it at (e.g., that of an ip tunnel). The head is
  the row whose ``node_ip`` is an address of a network interface of the computer that runs `enb run`: if no row or
  more than one match, `enb run` stops and says so. The head advertises its ``node_ip``.
- ``cpu_limit`` (optional): the number of CPUs ray may use in the node (in the head: ``--ray_head_cpus`` has priority).
- ``datasets`` (optional): which dataset entries the node may run (see enb.parallel._ray.path_matches). It is ignored in
  the row of the head, which runs every entry (so that the file can be the same everywhere).
- ``image`` (optional): an image of the node to use instead of the project image, which then is not sent.
- ``engine`` (optional): the container engine of the node. By default, podman if the node has it and else docker.

A file in the former format (one row per remote node, with the columns ``head_ip``, ``node_interface`` and
``head_interface``) is not read anymore: it raises a ValueError that explains the format above.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/19"

from typing import TYPE_CHECKING
import concurrent.futures
import contextlib
import dataclasses
import ipaddress
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

import pandas as pd
import psutil

import enb

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence

REQUIRED_COLUMNS = ("address", "node_ip")
OPTIONAL_COLUMNS = ("engine", "image", "cpu_limit", "datasets")
#: The columns that only the former format (one row per remote node, the head not included) had
FORMER_FORMAT_COLUMNS = ("head_ip", "node_interface", "head_interface")
DEFAULT_NODE_ENGINE = "podman"
#: Ports that are used by other services of the owner's machines; the ray ports must not include them
RESERVED_PORTS = (4664, 4665)
UFW_COMMENT = "enb-ray"
#: Maximum number of simultaneous ssh connections started by enb (sshd limits unauthenticated ones, MaxStartups)
MAX_PARALLEL_SSH = 10
#: Folder of the node (relative to the home of its user) where the code of each project is copied
REMOTE_ROOT = os.path.join(".config", "enb", "remote")
#: Folders of the project that are not copied to the nodes: they do not hold code, and the head is the only
#: process that reads or writes the persistence
RSYNC_EXCLUDES = (".git", "run", "__pycache__", "persistence", "plots", "analysis")
CONTAINER_PROJECT_DIR = "/work"
#: Options of every ssh connection: never ask anything, and give up on a node that does not answer
SSH_OPTIONS = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=15",
               "-o", "ServerAliveCountMax=3")
#: Messages of ssh that tell that the node answers but does not let in: a configuration problem, not a node that is off
SSH_REFUSED = ("Permission denied", "Host key verification failed", "REMOTE HOST IDENTIFICATION HAS CHANGED")
#: Seconds after which a command is killed: most of them, those that copy the image or the code, and those run when a
#: stage ends
COMMAND_TIMEOUT_SECONDS = 300
TRANSFER_TIMEOUT_SECONDS = 3600
TEARDOWN_TIMEOUT_SECONDS = 30
#: Status of a command killed because it did not end in time (that of the `timeout` command)
TIMEOUT_STATUS = 124
#: Seconds between two checks of a node that joined, and failed connections in a row after which it is missing
HEALTH_CHECK_SECONDS = 15
HEALTH_CHECK_MISSES = 2
#: Default of the ray_rejoin_seconds option
REJOIN_SECONDS = 60
#: Longest error message kept in the state of a node
MAX_ERROR_LENGTH = 300
HEAD_WAIT_SECONDS = 1800
NODE_START_CHECK_SECONDS = 5
#: Where the sftp server of openssh is installed (the first existing one is used)
SFTP_SERVER_CANDIDATES = ("/usr/lib/openssh/sftp-server", "/usr/lib/ssh/sftp-server",
                          "/usr/libexec/openssh/sftp-server", "/usr/libexec/sftp-server")
#: Options of sshfs for the data that the nodes read through the head: read only, and cached for a long time in
#: the RAM of the node (the data is not expected to change while a stage runs)
SSHFS_OPTIONS = ("slave,ro,kernel_cache,auto_cache,cache_timeout=86400,attr_timeout=86400,entry_timeout=86400,"
                 "negative_timeout=86400")
MOUNT_WAIT_SECONDS = 20
#: oom_score_adj of the ray containers of the nodes: the kernel kills them before the services of the node
NODE_OOM_SCORE_ADJ = 1000
#: Name of the file (in the status dir of the cluster) with the state of each node, read by the head
#: (see enb.parallel._ray.cluster_node_states)
NODES_FILE_NAME = "nodes.json"
#: Ray authenticates the nodes of a cluster with a token (RAY_AUTH_MODE=token, which newer versions of ray require by
#: default). enb makes a new random token for each `enb run`: the head reads it from a file of the status folder, which
#: is private to the user and removed when the run ends, and each node from a file that enb writes through ssh (never
#: in a command line, where other users could see it) and removes when the run ends.
RAY_TOKEN_FILE_NAME = "ray_auth_token"
RAY_TOKEN_IN_NODE_CONTAINER = "/enb_ray_auth_token"
RAY_TOKEN_NODE_DIR = os.path.join(".config", "enb", "ray_token")
#: Where the status dir of the cluster is mounted in the stage container
STATUS_DIR_IN_CONTAINER = "/enb_cluster"
#: A mount path of a node starting with this is relative to the home of the user of the node
HOME_PREFIX = "~/"
SSH_HELP = ("`ssh {address} true` must work without any interaction (enb calls ssh with BatchMode=yes, and only "
            "passes the address: the host name, port, user and keys come from your ~/.ssh/config). Make it work, "
            "e.g., by unlocking your key or ssh agent first, and run `enb run` again.")


class Raw(str):
    """A part of a remote shell command that is not quoted (the remote shell expands it)."""


class Cancelled(BaseException):
    """The stage ended: what was being done with a node is abandoned. Not an Exception, so that it is not taken for
    the failure of a step."""


class _Commands:
    """Settings of the commands of each thread. An attribute of a class, not of this module, so that it is never part of
    what is sent to the workers (see enb._console.reporting.Reporters)."""
    #: `stop_event`, which kills the running command when set, and `timeout`, the seconds of every command
    context = threading.local()


@dataclasses.dataclass(frozen=True)
class ClusterNode:
    """A remote node of the cluster, a row of the cluster CSV."""
    address: str
    node_ip: str
    #: The address advertised by the head (the `node_ip` of the head's row)
    head_ip: str
    engine: str = DEFAULT_NODE_ENGINE
    image: str | None = None
    cpu_limit: int | None = None
    #: Regular expression (alternatives joined with `|`) searched in the path of the dataset entries (relative to the
    #: base dataset dir) that the node may run; see enb.parallel._ray.path_matches. Empty or `*`: all of them.
    datasets: str = ".*"
    #: If True, the engine is the one the node has (podman, else docker), looked for when the node is prepared
    detect_engine: bool = False

    @property
    def pattern(self) -> str:
        """The regular expression of `datasets`."""
        return enb.parallel._ray.normalized_pattern(self.datasets)


def script_option_value(script_args: Iterable[str], names: Iterable[str]) -> str | None:
    """Return the value given to any of the option names (e.g. ("--ssh_cluster_csv_path", "--ssh_csv")) in the
    script options, in the forms `--name value` and `--name=value` (the last one wins), or None if not given."""
    value = None
    script_args = list(script_args)
    for index, token in enumerate(script_args):
        for name in names:
            if token == name and index + 1 < len(script_args):
                value = script_args[index + 1]
            elif token.startswith(name + "="):
                value = token.split("=", 1)[1]
    return value


def cluster_csv_path(script_args: Iterable[str]) -> str | None:
    """Return the absolute path of the cluster CSV selected in the script options, or None."""
    value = script_option_value(script_args, ("--ssh_cluster_csv_path", "--ssh_csv"))
    return os.path.abspath(value) if value else None


def absolute_cluster_option(script_args: Iterable[str]) -> list[str]:
    """Return the script options with the path of the cluster CSV made absolute (the stages run in a container
    where the working directory is the project, which is not necessarily where the path was written from)."""
    script_args = list(script_args)
    names = ("--ssh_cluster_csv_path", "--ssh_csv")
    for index, token in enumerate(script_args):
        for name in names:
            if token == name and index + 1 < len(script_args):
                script_args[index + 1] = os.path.abspath(script_args[index + 1])
            elif token.startswith(name + "="):
                script_args[index] = name + "=" + os.path.abspath(token.split("=", 1)[1])
    return script_args


def ray_ports(script_args: Iterable[str]) -> tuple[int, int]:
    """Return (ray_port, ray_port_count) as selected in the script options, or their defaults."""
    port = script_option_value(script_args, ("--ray_port",))
    count = script_option_value(script_args, ("--ray_port_count",))
    return (int(port) if port is not None else int(enb.config.options.ray_port),
            int(count) if count is not None else int(enb.config.options.ray_port_count))


def check_ray_ports(port: int, count: int) -> None:
    """Raise ValueError if the ports port..port+count-1 are not valid or include a reserved one."""
    if port < 1025 or count < 6 or port + count - 1 > 65535:
        raise ValueError(f"Invalid ray ports: {count} ports starting at {port} (at least 6 are needed, "
                         f"all of them between 1025 and 65535).")
    for reserved in RESERVED_PORTS:
        if port <= reserved <= port + count - 1:
            raise ValueError(f"The ray ports {port}-{port + count - 1} include the port {reserved}, which is "
                             f"reserved. Select other ports with --ray_port and --ray_port_count.")


@dataclasses.dataclass(frozen=True)
class ClusterDefinition:
    """The content of a cluster CSV, seen from the computer that runs `enb run`: its own row (the head) and the
    other nodes, with the address of the head."""
    head: ClusterNode
    nodes: list


def local_addresses() -> set[str]:
    """Return the set of the IP addresses (as normalized text) of the network interfaces of this computer."""
    found = set()
    for addresses in psutil.net_if_addrs().values():
        for address in addresses:
            if address.family in (socket.AF_INET, socket.AF_INET6):
                try:
                    found.add(str(ipaddress.ip_address(address.address.split("%")[0])))
                except ValueError:
                    continue
    return found


def _node_from_row(path: str, row: Mapping[str, str], columns: Iterable[str], head_ip: str | None) -> ClusterNode:
    """Return the ClusterNode of a row of the table (all its values are text)."""
    values = {c: row[c].strip() for c in columns if c in REQUIRED_COLUMNS + OPTIONAL_COLUMNS}
    empty = [c for c in ("address", "node_ip") if not values.get(c)]
    if empty:
        raise ValueError(f"The cluster file {path} has a row ({values.get('address') or 'no address'}) "
                         f"without a value for {', '.join(empty)}.")
    if values["address"].startswith("-") or any(ch.isspace() for ch in values["address"]):
        raise ValueError(f"Invalid address in the cluster file {path}: {values['address']!r}.")
    values["detect_engine"] = not values.get("engine")
    values["engine"] = values.get("engine") or DEFAULT_NODE_ENGINE
    values["image"] = values.get("image") or None
    cpu_limit = values.get("cpu_limit")
    values["cpu_limit"] = int(cpu_limit) if cpu_limit else None
    values["datasets"] = enb.parallel._ray.normalized_pattern(values.get("datasets"))
    return ClusterNode(head_ip=head_ip, **values)


def read_cluster(path: str, addresses: Collection[str] | None = None) -> ClusterDefinition:
    """Return the :class:`ClusterDefinition` of the cluster CSV (see the module docstring). `addresses` are the
    addresses of this computer, by default those of its network interfaces. Raise ValueError, saying what is wrong,
    if the file cannot be used: in particular, if this computer is not in the file or is in more than one row."""
    try:
        table = pd.read_csv(path, comment="#", dtype=str, keep_default_na=False, skipinitialspace=True)
    except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError) as ex:
        raise ValueError(f"Cannot read the cluster file {path}: {ex}") from ex
    table.columns = [c.strip() for c in table.columns]
    columns = list(table.columns)
    former = [c for c in FORMER_FORMAT_COLUMNS if c in columns]
    if former:
        raise ValueError(
            f"The cluster file {path} is in the former format (it has the column(s) {', '.join(former)}), which "
            "is not supported anymore. The file has one row per node, the head (the computer that runs `enb run`) "
            f"included, with the columns {', '.join(REQUIRED_COLUMNS)} (and optionally {', '.join(OPTIONAL_COLUMNS)}); "
            "the head is the row whose node_ip is an address of this computer, and the same file is used in every "
            "node. Remove the columns head_ip, node_interface and head_interface, and add a row for the head.")
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise ValueError(f"The cluster file {path} has no column(s) {', '.join(missing)}. It needs "
                         f"{', '.join(REQUIRED_COLUMNS)} (and optionally {', '.join(OPTIONAL_COLUMNS)}).")
    rows = []
    for _, row in table.iterrows():
        node = _node_from_row(path, row, columns, None)
        try:
            node = dataclasses.replace(node, node_ip=str(ipaddress.ip_address(node.node_ip)))
        except ValueError as ex:
            raise ValueError(f"Invalid node_ip in the cluster file {path} (row {node.address}): "
                             f"{node.node_ip!r} is not an IP address.") from ex
        rows.append(node)
    repeated = sorted({n.node_ip for n in rows if [m.node_ip for m in rows].count(n.node_ip) > 1})
    if repeated:
        raise ValueError(f"The cluster file {path} has the same node_ip in several rows: {', '.join(repeated)}.")
    mine = set(local_addresses() if addresses is None else addresses)
    mine = {str(ipaddress.ip_address(a)) for a in mine}
    matching = [n for n in rows if n.node_ip in mine]
    listing = ", ".join(f"{n.address} ({n.node_ip})" for n in rows)
    if not matching:
        raise ValueError(
            f"This computer is not in the cluster file {path}: none of its node_ip values ({listing}) is an address "
            f"of a network interface of this computer (which has {', '.join(sorted(mine)) or 'none'}). `enb run` "
            "has to be started from one of the nodes of the file.")
    if len(matching) > 1:
        raise ValueError(f"More than one row of the cluster file {path} has an address of this computer: "
                         f"{', '.join(f'{n.address} ({n.node_ip})' for n in matching)}. The head has to be one.")
    head = matching[0]
    nodes = [dataclasses.replace(n, head_ip=head.node_ip) for n in rows if n is not head]
    if not nodes:
        raise ValueError(f"The cluster file {path} defines no remote node: besides this computer, it needs at "
                         "least one more row.")
    if any(not enb.parallel._ray.default_pattern(n.pattern) for n in nodes):
        enb.parallel._ray.group_resources(len(nodes))  # raises ValueError if there are too many nodes
    return ClusterDefinition(head=head, nodes=nodes)


def read_cluster_csv(path: str, addresses: Collection[str] | None = None) -> list[ClusterNode]:
    """Return the list of the remote :class:`ClusterNode` of the cluster CSV (see `read_cluster`)."""
    return read_cluster(path, addresses).nodes


def filters_json(nodes: Iterable[ClusterNode]) -> str | None:
    """Return the JSON text for ENB_CLUSTER_FILTERS (see enb.parallel._ray) or None if no node has a filter."""
    if all(enb.parallel._ray.default_pattern(n.pattern) for n in nodes):
        return None
    return json.dumps([dict(node_ip=n.node_ip, pattern=n.pattern) for n in nodes])


def filter_summary(nodes: Iterable[ClusterNode]) -> list[str]:
    """Return the lines that tell which node runs which dataset entries (empty if all run all of them)."""
    if filters_json(nodes) is None:
        return []
    return ["enb cluster: the head runs every dataset entry"] + [
        f"enb cluster: {n.address} runs only dataset entries matching {n.pattern}"
        if not enb.parallel._ray.default_pattern(n.pattern) else f"enb cluster: {n.address} runs every dataset entry"
        for n in nodes]


def ufw_rules(nodes: Sequence[ClusterNode], ray_port: int, ray_port_count: int) -> list[tuple[str, str]]:
    """Return the list of (where, command) with the ufw rules that allow the traffic between the head and the
    nodes, bound to the address of the peer. `where` is "head" or the address of the node. The commands are to be
    run (with sudo) by the user; they are not run by enb."""
    check_ray_ports(ray_port, ray_port_count)
    ports = f"{ray_port}:{ray_port + ray_port_count - 1}"
    rules = []
    for node in nodes:
        for where, peer in (("head", node.node_ip), (node.address, node.head_ip)):
            rule = (where, f"sudo ufw allow from {peer} to any port {ports} proto tcp comment '{UFW_COMMENT}'")
            if rule not in rules:
                rules.append(rule)
    return rules


def ufw_message(nodes: Sequence[ClusterNode], ray_port: int, ray_port_count: int) -> str:
    """Return the text that tells the user which firewall rules are needed, and where to run them."""
    lines = ["enb cluster: if the nodes cannot reach the head (or the head the nodes), allow the traffic between "
             "them, once, by running these commands (enb does not run them):"]
    lines += [f"  on {'the head' if where == 'head' else where}: {command}"
              for where, command in ufw_rules(nodes, ray_port, ray_port_count)]
    return "\n".join(lines)


def remote_command(parts: Iterable[str]) -> str:
    """Return the shell command line for the remote shell: every part is quoted, except those that are `Raw`."""
    return " ".join(p if isinstance(p, Raw) else shlex.quote(str(p)) for p in parts)


def ray_environment(token_path: str) -> list[str]:
    """Return the options of `<engine> run` (a list of strings) that make ray use the token file at token_path
    (inside the container) and keep it from asking about, or sending, usage statistics."""
    return ["-e", "RAY_AUTH_MODE=token", "-e", f"RAY_AUTH_TOKEN_PATH={token_path}",
            "-e", "RAY_USAGE_STATS_ENABLED=0", "-e", "RAY_USAGE_STATS_PROMPT_ENABLED=0"]


def new_ray_token() -> str:
    """Return a new random authentication token for ray (as ray makes its own: 256 random bits in hex)."""
    return secrets.token_hex(32)


def node_token_path(project_dir: str) -> str:
    """The path, relative to the home of the user of the node, of the file with the token of the project."""
    return os.path.join(RAY_TOKEN_NODE_DIR, container_name(project_dir))


def install_node_token(node: ClusterNode, project_dir: str, token: str) -> None:
    """Write the token in the node (readable only by its user) through ssh, sending it by standard input."""
    path = shlex.quote(node_token_path(project_dir))
    command = f'umask 077 && mkdir -p "$HOME"/{shlex.quote(RAY_TOKEN_NODE_DIR)} && cat > "$HOME"/{path}'
    status, output = run(ssh_command(node, command), input_text=token)
    if status != 0:
        raise RuntimeError(f"Cannot write the ray token in {node.address} (status {status}): {output.strip()}")


def remove_node_token(node: ClusterNode, project_dir: str) -> int:
    """Remove the file with the token of the project from the node, if it is there. Return the status of ssh."""
    return run_ssh(node, f'rm -f "$HOME"/{shlex.quote(node_token_path(project_dir))}')[0]


def ssh_command(node: ClusterNode, command: str) -> list[str]:
    """Return the local command that runs `command` (a string) in the node: ssh is called with the address of the
    node alone (host, port, user and keys come from the user's ssh configuration), never asking anything."""
    return ["ssh", *SSH_OPTIONS, node.address, command]


def rsync_shell() -> str:
    """The value of the `-e` option of rsync."""
    return shlex.join(["ssh", *SSH_OPTIONS])


def _kill(process: subprocess.Popen) -> None:
    """Kill the process and all those of its group (it has a session of its own)."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    process.wait()


def run(command: Sequence[str], input_pipe_from: Sequence[str] | None = None,
        input_text: str | None = None) -> tuple[int, str]:
    """Run a local command, returning (status, output). If input_pipe_from is a command, its output is piped
    into the standard input of command; if input_text is given, it is sent to the standard input instead. A command
    that does not end in time is killed (status TIMEOUT_STATUS), and if the stage ends meanwhile, it is killed and
    Cancelled is raised. It does not read the terminal. This is the only place that runs processes."""
    stop_event = getattr(_Commands.context, "stop_event", None)
    if stop_event is not None and stop_event.is_set():
        raise Cancelled()
    transfer = input_pipe_from is not None or command[0] == "rsync"
    timeout = getattr(_Commands.context, "timeout", None) or (TRANSFER_TIMEOUT_SECONDS if transfer else COMMAND_TIMEOUT_SECONDS)
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryFile() as producer_errors:
        producer, processes, done = None, [], False
        try:
            stdin = subprocess.PIPE if input_text is not None else subprocess.DEVNULL
            # pylint: disable=consider-using-with
            if input_pipe_from is not None:
                producer = subprocess.Popen(input_pipe_from, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=producer_errors, start_new_session=True)
                processes.append(producer)
                stdin = producer.stdout
            process = subprocess.Popen(command, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, errors="replace", start_new_session=True)
            processes.append(process)
            if producer is not None:
                producer.stdout.close()
            while not done:
                try:
                    output = process.communicate(input_text, timeout=0.2)[0]
                    if producer is not None:
                        producer.wait(timeout=max(1.0, deadline - time.monotonic()))
                    done = True
                except subprocess.TimeoutExpired:
                    input_text = None  # what is left of it is kept by communicate
                    if stop_event is not None and stop_event.is_set():
                        raise Cancelled() from None
                    if time.monotonic() >= deadline:
                        return TIMEOUT_STATUS, f"no answer in {timeout:g} s"
        finally:
            if not done:
                for running in processes:
                    _kill(running)
                    for stream in (running.stdin, running.stdout):
                        with contextlib.suppress(OSError):
                            if stream is not None:
                                stream.close()
        if producer is not None and producer.returncode != 0 and process.returncode == 0:
            producer_errors.seek(0)
            return producer.returncode, producer_errors.read().decode(errors="replace")
        return process.returncode, output


def run_ssh(node: ClusterNode, command: str) -> tuple[int, str]:
    """Run `command` in the node by ssh and return (status, output). Status 255 means that ssh could not connect."""
    return run(ssh_command(node, command))


def project_key(project_dir: str) -> str:
    """The absolute path of the project with '-' as separator, as in the folder of its container definition."""
    return os.path.abspath(project_dir).replace(os.sep, "-")


def container_name(project_dir: str) -> str:
    """The name of the container of the ray node of the project, in the node."""
    return re.sub(r"[^A-Za-z0-9_.-]", "-", "enb-ray" + project_key(project_dir))


def remote_project_dir(project_dir: str) -> str:
    """The folder (relative to the home of the user) of the node where the project is copied."""
    return os.path.join(REMOTE_ROOT, project_key(project_dir))


def check_node(node: ClusterNode) -> ClusterNode:
    """Raise RuntimeError, saying what to do, if ssh cannot get in the node or its container engine is missing.
    Return the node, with the engine that it has if it was to be detected (podman, else docker)."""
    status, output = run_ssh(node, "true")
    if status != 0:
        raise RuntimeError(f"Cannot connect to the cluster node {node.address} (ssh status {status}): "
                           f"{output.strip()}\n" + SSH_HELP.format(address=node.address))
    if node.detect_engine:
        for engine in (DEFAULT_NODE_ENGINE, "docker"):
            status, output = run_ssh(node, remote_command([engine, "--version"]))
            if status == 0:
                return dataclasses.replace(node, engine=engine, detect_engine=False)
        raise RuntimeError(f"Neither podman nor docker can be run in the cluster node {node.address}: "
                           f"{output.strip()}\nInstall one there (rootless podman needs no root to run).")
    status, output = run_ssh(node, remote_command([node.engine, "--version"]))
    if status != 0:
        raise RuntimeError(f"The container engine {node.engine} cannot be run in the cluster node "
                           f"{node.address}: {output.strip()}\nInstall it there (rootless podman needs no root to run).")
    return node


def sync_project(node: ClusterNode, project_dir: str) -> str:
    """Copy the code of the project to the node with rsync, returning the folder, relative to the home of the user
    of the node. Symbolic links are copied as such (they have to work in the node, mounted at the same path)."""
    remote_dir = remote_project_dir(project_dir)
    status, output = run_ssh(node, remote_command(["mkdir", "-p", remote_dir]))
    if status != 0:
        raise RuntimeError(f"Cannot create {remote_dir} in {node.address}: {output.strip()}")
    command = ["rsync", "-a", "--delete", "-e", rsync_shell(),
               *[f"--exclude=/{name}" for name in RSYNC_EXCLUDES],
               os.path.abspath(project_dir).rstrip(os.sep) + os.sep, f"{node.address}:{remote_dir}/"]
    status, output = run(command)
    if status != 0:
        raise RuntimeError(f"Cannot copy the project to {node.address} with rsync (status {status}): "
                           f"{output.strip()}")
    return remote_dir


def node_image(node: ClusterNode, image: str) -> str:
    """The name of the image in the node: the one given for it in the cluster CSV, or the project image."""
    return node.image or image


def ensure_image(node: ClusterNode, local_engine: str, image: str) -> bool:
    """Make sure the node has the project image, sending it from the host (`<engine> save | ssh <engine> load`)
    unless the node has one with the same id. Nothing is done if the CSV selects an image for the node."""
    if node.image:
        return False
    inspect = ["image", "inspect", "--format", "{{.Id}}", image]
    status, local_id = run([local_engine, *inspect])
    if status != 0:
        raise RuntimeError(f"The image {image} does not exist locally: {local_id.strip()}")
    status, remote_id = run_ssh(node, remote_command([node.engine, *inspect]))
    if status == 0 and remote_id.strip() == local_id.strip():
        return False
    previous_id = remote_id.strip() if status == 0 else None
    enb.logger.debug(f"enb cluster: sending the image {image} to {node.address}")
    status, output = run(ssh_command(node, remote_command([node.engine, "load"])),
                         input_pipe_from=[local_engine, "save", image])
    if status != 0:
        raise RuntimeError(f"Cannot send the image to {node.address} (status {status}): {output.strip()}")
    if previous_id:
        # The image that the new one replaced is left without a name and several GB big: remove it (not if in use)
        run_ssh(node, remote_command([node.engine, "rmi", previous_id]))
    return True


def existing_remote_paths(node: ClusterNode, paths: Sequence[str]) -> list[str]:
    """Return the subset of `paths` that exist in the node."""
    if not paths:
        return []
    script = "for p in " + " ".join(shlex.quote(p) for p in paths) + '; do test -e "$p" && echo "$p"; done; true'
    status, output = run_ssh(node, script)
    if status != 0:
        raise RuntimeError(f"Cannot check the paths in {node.address}: {output.strip()}")
    found = set(output.splitlines())
    return [p for p in paths if p in found]


def data_mount_dir(project_dir: str, path: str) -> str:
    """The folder (with the prefix HOME_PREFIX: relative to the home of the user of the node) where `path` of the
    head is mounted with sshfs in the node."""
    return HOME_PREFIX + os.path.join(REMOTE_ROOT, project_key(project_dir) + "-data",
                                      os.path.abspath(path).replace(os.sep, "-"))


def _home_mountpoint(project_dir: str, path: str) -> Raw:
    """The mount point of `path` in the node, as a part of a remote command."""
    return Raw(f'"$HOME"/{shlex.quote(data_mount_dir(project_dir, path)[len(HOME_PREFIX):])}')


def sftp_server_path() -> str | None:
    """The path of the sftp server of the host, or None."""
    return next((p for p in SFTP_SERVER_CANDIDATES if os.path.exists(p)), None)


def mount_data_command(node: ClusterNode, project_dir: str, path: str) -> list[str]:
    """Return the command (a list) that the host runs to make `path` of the host appear, read only, in the node
    (see mount_data). The host's sftp server (read only) and the node's sshfs talk through ssh, which the host
    initiates (the node does not need to be able to ssh to the host)."""
    sshfs = remote_command(["sshfs", f":{os.path.abspath(path)}", _home_mountpoint(project_dir, path),
                            "-o", SSHFS_OPTIONS])
    return ["dpipe", sftp_server_path() or SFTP_SERVER_CANDIDATES[0], "-R", "=",
            *ssh_command(node, sshfs)]


def mount_data(node: ClusterNode, project_dir: str, path: str) -> subprocess.Popen:
    """Mount `path` (a folder of the host, e.g. a dataset that does not fit in the node) read only in the node, with
    sshfs through dpipe (package vde2), and return the process that serves it (it has to stay alive). The path
    to use in the node is data_mount_dir(project_dir, path)."""
    if shutil.which("dpipe") is None or sftp_server_path() is None:
        raise RuntimeError("dpipe (package vde2) and the sftp server of openssh are needed in this host to mount "
                           f"{path} in {node.address}.")
    # First: a dead mount left by a previous connection does not even let `mkdir -p` succeed
    unmount_data(node, project_dir, path)
    status, output = run_ssh(node, remote_command(["mkdir", "-p", _home_mountpoint(project_dir, path)]))
    if status != 0:
        raise RuntimeError(f"Cannot create the mount point of {path} in {node.address}: {output.strip()}")
    # A process group of its own, to stop the whole pipe; not a session of its own: dpipe aborts with
    # "cannot create pgrp" if it is a session leader
    group = dict(process_group=0) if sys.version_info >= (3, 11) else dict(preexec_fn=os.setpgrp)
    # pylint: disable=consider-using-with
    process = subprocess.Popen(mount_data_command(node, project_dir, path), stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, **group)
    deadline = time.time() + MOUNT_WAIT_SECONDS
    status = None
    try:
        while time.time() < deadline:
            status, _ = run_ssh(node, remote_command(["mountpoint", "-q", _home_mountpoint(project_dir, path)]))
            if status == 0:
                return process
            if process.poll() is not None:
                break
            time.sleep(1)
    except Cancelled:
        stop_process(process)
        raise
    stop_process(process)
    error_output = process.stderr.read().decode(errors="replace").strip()
    raise RuntimeError(f"Cannot mount {path} in {node.address} with sshfs: dpipe exit status {process.returncode}, "
                       f"`mountpoint -q` status {status} in the node. Output of dpipe/ssh: {error_output!r}")


def stop_process(process: subprocess.Popen) -> None:
    """Terminate the (session of the) process started by mount_data."""
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _kill(process)


def unmount_data(node: ClusterNode, project_dir: str, path: str) -> None:
    """Unmount the folder of `path` in the node, if it is mounted."""
    mountpoint = _home_mountpoint(project_dir, path)
    # Lazy (-z): a dead mount, or one still in use, is detached at once
    status, output = run_ssh(node, f"fusermount3 -uz {mountpoint} || fusermount -uz {mountpoint} || true")
    if status != 0:
        enb.logger.debug(f"enb cluster: cannot unmount {path} in {node.address}: {output.strip()}")


def node_start_command(node: ClusterNode, image: str, project_dir: str, head_port: int, port_count: int,
                       mounts: Iterable[tuple[str, str]] = (), resources: Mapping[str, float] | None = None,
                       object_store_gb: float | None = None) -> str:
    """Return the command line (a string) that the remote shell runs to start the ray node in a detached
    container, with host networking, the same image and /work as in the head, and the given extra mounts, a list of
    (path, container_path) that exist in the node."""
    # Rootless podman: no --userns=keep-id, so that root of the container is the user of the node, who owns the sshfs
    # mounts of the data (with keep-id, crun cannot access them: "cannot stat /proc/self/fd/N: Permission denied")
    user_args = [] if os.path.basename(node.engine) == "podman" else ["--user", Raw('"$(id -u):$(id -g)"')]
    ram = Raw("--shm-size=$(awk '/MemTotal/ {printf \"%d\", $2 * 1024 * 0.9}' /proc/meminfo)")
    work = Raw(f'"$HOME"/{shlex.quote(remote_project_dir(project_dir))}:{CONTAINER_PROJECT_DIR}')
    parts = [node.engine, "run", "-d", "--rm", "--name", container_name(project_dir), "--network=host",
             f"--oom-score-adj={NODE_OOM_SCORE_ADJ}", *user_args, ram, "-e", "PYTHONUNBUFFERED=1"]
    # The RAY_* variables of the head's environment (e.g. RAY_local_fs_capacity_threshold) also apply to the nodes; the
    # ones enb sets itself below take precedence, being later on the command line
    for name in sorted(os.environ):
        if name.startswith("RAY_") and not name.startswith(("RAY_AUTH", "RAY_ADDRESS", "RAY_USAGE")):
            parts += ["-e", f"{name}={os.environ[name]}"]
    if not enb.config.options.disable_swap:
        # No preemptive kills of rows by ray while there is swap to absorb them
        parts += ["-e", "RAY_memory_monitor_refresh_ms=0"]
    parts += ["-v", work]
    parts += ["-v", Raw(f'"$HOME"/{shlex.quote(node_token_path(project_dir))}:{RAY_TOKEN_IN_NODE_CONTAINER}:ro'),
              *ray_environment(RAY_TOKEN_IN_NODE_CONTAINER)]
    for path, container_path in mounts:
        if path.startswith(HOME_PREFIX):
            parts += ["-v", Raw(f'"$HOME"/{shlex.quote(path[len(HOME_PREFIX):])}:{shlex.quote(container_path)}')]
        else:
            parts += ["-v", f"{path}:{container_path}"]
    parts += ["-w", CONTAINER_PROJECT_DIR, node_image(node, image), "ray", "start", "--block",
              f"--address={node.head_ip}:{head_port}", f"--node-ip-address={node.node_ip}",
              f"--node-manager-port={head_port + 2}", f"--object-manager-port={head_port + 3}",
              f"--min-worker-port={head_port + 5}", f"--max-worker-port={head_port + port_count - 1}"]
    if node.cpu_limit:
        parts.append(f"--num-cpus={node.cpu_limit}")
    if resources:
        parts.append(f"--resources={json.dumps(resources)}")
    if object_store_gb:
        parts.append(f"--object-store-memory={int(object_store_gb * 2 ** 30)}")
    return remote_command(parts)


def stop_node(node: ClusterNode, project_dir: str) -> None:
    """Remove the ray container of the project in the node, if there is one."""
    status, output = run_ssh(node, remote_command([node.engine, "rm", "-f", container_name(project_dir)]))
    if status != 0:
        enb.logger.debug(f"enb cluster: cannot remove the container of {node.address}: {output.strip()}")


def query_node_container(node: ClusterNode, project_dir: str) -> tuple[int, str]:
    """Return (status, output) of the command that asks the node for the ray container of the project: with status 0,
    the output is empty if the container is not running."""
    name = container_name(project_dir)
    return run_ssh(node, remote_command([node.engine, "ps", "-q", "--filter", f"name=^{name}$"]))


def short_error(message: object, node: ClusterNode | None = None) -> str:
    """One line with the gist of an error message about a node, without what the name of the node already tells."""
    text = str(message)
    if node is not None:
        for phrase in (f" in the cluster node {node.address}", f" to the cluster node {node.address}",
                       f" of {node.address}", f" in {node.address}", f" to {node.address}"):
            text = text.replace(phrase, "")
    text = " ".join(text.split())
    return text if len(text) <= MAX_ERROR_LENGTH else text[:MAX_ERROR_LENGTH - 3] + "..."


def ssh_error(status: int, output: str) -> str:
    """The reason why ssh could not get in, from its status and output: its last line, without the addresses."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        return f"ssh failed (status {status})"
    text = re.sub(r"^ssh: (connect to host \S+ port \d+: )?", "", lines[-1])
    return short_error(re.sub(r"^\S+@\S+: ", "", text))


def start_node(node: ClusterNode, image: str, project_dir: str, head_port: int, port_count: int,
               mounts: Iterable[tuple[str, str]] = (), resources: Mapping[str, float] | None = None,
               object_store_gb: float | None = None) -> None:
    """Start the ray node of the project in the node (replacing any previous one) and check that it stays up."""
    stop_node(node, project_dir)
    command = node_start_command(node, image, project_dir, head_port, port_count, mounts, resources,
                                 object_store_gb)
    status, output = run_ssh(node, command)
    if status != 0:
        raise RuntimeError(f"Cannot start the ray node in {node.address} (status {status}): {output.strip()}")
    time.sleep(NODE_START_CHECK_SECONDS)
    name = container_name(project_dir)
    status, output = query_node_container(node, project_dir)
    if status != 0 or not output.strip():
        _, logs = run_ssh(node, remote_command([node.engine, "logs", "--tail", "20", name]))
        raise RuntimeError(f"The ray node of {node.address} stopped right after starting. Its last output:\n"
                           f"{logs.strip()}\nIf it cannot reach the head, check the firewall rules "
                           f"(see enb run --dry-run).")


def wait_for_head(head_ip: str, port: int, stop_event: threading.Event, timeout: float = HEAD_WAIT_SECONDS) -> bool:
    """Wait until the head of ray accepts connections at head_ip:port. Return False if stop_event is set (the
    stage ended) or the timeout expires."""
    deadline = time.time() + timeout
    while not stop_event.is_set() and time.time() < deadline:
        try:
            with socket.create_connection((head_ip, port), timeout=2):
                return True
        except OSError:
            stop_event.wait(1)
    return False


class Cluster:
    """The remote nodes of a project: while each stage runs, every node is joined to the head of ray (see
    :class:`NodeLink`), and they are all removed when it ends."""

    def __init__(self, nodes: Iterable[ClusterNode], local_engine: str, image: str, project_dir: str, ray_port: int,
                 ray_port_count: int, mounts: Iterable[tuple[str, str]] = (),
                 forced_mounts: Iterable[tuple[str, str]] = (), rejoin_seconds: float = REJOIN_SECONDS) -> None:
        # pylint: disable=too-many-arguments
        check_ray_ports(ray_port, ray_port_count)
        self.nodes = list(nodes)
        self.local_engine = local_engine
        self.image = image
        self.project_dir = os.path.abspath(project_dir)
        self.ray_port = ray_port
        self.ray_port_count = ray_port_count
        self.mounts = list(mounts)
        #: Like mounts, but always mounted (read only, with sshfs) in the nodes, even if the path exists there: e.g.,
        #: the persistence dir of the head, which the rows may read (earlier stages' tables) and must never write
        self.forced_mounts = list(forced_mounts)
        #: Size of the ray object store of the nodes in GB (ray's default if None)
        self.object_store_gb = None
        #: Seconds between two attempts to join a missing node; 0: only one attempt per stage
        self.rejoin_seconds = rejoin_seconds
        #: One NodeLink per node, those of the current stage (or of the last one)
        self.links = []
        self._threads = []
        self._stop_event = None
        self._states_lock = threading.Lock()
        #: Folder shared with the head (the stage container), where the state of the nodes is written
        #: (NODES_FILE_NAME)
        self.status_dir = None
        #: Authentication token of ray for this run (see RAY_TOKEN_FILE_NAME)
        self.token = new_ray_token()

    def write_head_token(self) -> None:
        """Write the token in the status folder (readable only by the user), where the stage container reads it."""
        path = os.path.join(self.status_dir, RAY_TOKEN_FILE_NAME)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as token_file:
            token_file.write(self.token)

    def head_options(self) -> list[str]:
        """The options of `<engine> run` for the stage container (the head) to authenticate with the token."""
        return ray_environment(f"{STATUS_DIR_IN_CONTAINER}/{RAY_TOKEN_FILE_NAME}")

    @property
    def head_ip(self) -> str:
        """The address advertised by the head."""
        return self.nodes[0].head_ip

    def _map(self, function: Callable[[object], object], items: Sequence) -> None:
        """Run function(item) for each item, at most MAX_PARALLEL_SSH at a time."""
        if items:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_PARALLEL_SSH, len(items))) as pool:
                list(pool.map(function, items))

    def write_states(self) -> None:
        """Write the state of every node where the head reads it, if there is a status dir."""
        if not self.status_dir:
            return
        with self._states_lock:
            path = os.path.join(self.status_dir, NODES_FILE_NAME)
            try:
                with open(path + ".tmp", "w") as states_file:
                    json.dump([link.as_dict() for link in self.links], states_file)
                os.replace(path + ".tmp", path)  # the head never reads half a file
            except OSError:
                pass  # e.g., the folder is being removed because enb run ends

    def node_resources(self, node: ClusterNode) -> dict[str, int] | None:
        """The custom ray resources of the node, which make it run only the dataset entries of its filter (None if
        no node has a filter)."""
        if filters_json(self.nodes) is None:
            return None
        return enb.parallel._ray.group_resources(len(self.nodes), self.nodes.index(node))

    def dry_run_commands(self) -> list[str]:
        """Return the list of the commands, as text, that enb run runs on the host (and in the nodes) for each node,
        for the --dry-run option."""
        lines = [f"# while a stage runs, a missing node is tried again every {self.rejoin_seconds:g} s"
                 if self.rejoin_seconds else "# each node is tried once per stage (ray_rejoin_seconds is 0)"]
        for node in self.nodes:
            lines.append(shlex.join(ssh_command(node, "true")))
            if not node.image:
                lines.append(f"{shlex.join([self.local_engine, 'save', self.image])} | "
                             + shlex.join(ssh_command(node, remote_command([node.engine, "load"]))))
            lines.append(shlex.join(["rsync", "-a", "--delete", "-e", rsync_shell(),
                                     *[f"--exclude=/{name}" for name in RSYNC_EXCLUDES],
                                     self.project_dir.rstrip(os.sep) + os.sep,
                                     f"{node.address}:{remote_project_dir(self.project_dir)}/"]))
            for path, _ in self.mounts:
                lines.append(f"# if {path} does not exist in {node.address}, it is mounted read only from here: "
                             + shlex.join(mount_data_command(node, self.project_dir, path)))
            for path, container_path in self.forced_mounts:
                lines.append(f"# {path} is always mounted read only in {node.address} (as {container_path} in its "
                             "container): " + shlex.join(mount_data_command(node, self.project_dir, path)))
            lines.append(f"# the ray authentication token of this run (new, random, not shown) is sent to {node.address} "
                         "through the standard input of: "
                         + shlex.join(ssh_command(node, f'umask 077 && mkdir -p "$HOME"/{RAY_TOKEN_NODE_DIR} && '
                                                        f'cat > "$HOME"/{node_token_path(self.project_dir)}')))
            lines.append(shlex.join(ssh_command(node, node_start_command(
                node, self.image, self.project_dir, self.ray_port, self.ray_port_count,
                resources=self.node_resources(node), object_store_gb=self.object_store_gb))))
        return lines

    def create_links(self, clock: Callable[[], float] = time.time) -> list[NodeLink]:
        """Make the NodeLink of every node for a new stage (in self.links) and write their states. A node that was
        missing at the end of the previous stage starts as such, so that the head does not wait for it."""
        previous = {link.row.node_ip: (link.state, link.since, link.error) for link in self.links
                    if link.state in (enb.parallel._ray.NODE_DOWN, enb.parallel._ray.NODE_ERROR)}
        self.links = [NodeLink(self, node, clock, previous.get(node.node_ip)) for node in self.nodes]
        self.write_states()
        return self.links

    def keep_joined(self, link: NodeLink, stop_event: threading.Event) -> None:
        """Run the steps of the link of a node until the stage ends (stop_event), or there is nothing else to do."""
        _Commands.context.stop_event = stop_event
        delay = 0.0
        try:
            while delay is not None and not stop_event.wait(delay):
                try:
                    delay = link.step()
                except Exception as ex:  # pylint: disable=broad-except
                    delay = link.fail(enb.parallel._ray.NODE_ERROR, short_error(repr(ex)))
        except Cancelled:
            pass
        finally:
            _Commands.context.stop_event = None

    def start_when_head_is_up(self) -> None:
        """Start, in one thread per node, to join the nodes to the head of ray and to keep them joined, without
        waiting for them. Nothing is printed: their state is written for the head. Call stop() when the stage ends."""
        self._stop_event = threading.Event()
        self._threads = [threading.Thread(target=self.keep_joined, args=(link, self._stop_event), daemon=True,
                                          name=f"enb-node-{link.row.address}")
                         for link in self.create_links()]
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        """Stop joining nodes, and remove the ray containers of the nodes."""
        if self._stop_event is not None:
            self._stop_event.set()
        for thread in self._threads:
            thread.join(TEARDOWN_TIMEOUT_SECONDS)
        self._threads = []
        self._map(NodeLink.remove, self.links)


class NodeLink:
    """What the host does with one node of the cluster while a stage runs: join it to the head of ray, watch it, and
    join it again when it is missing. `step` does what is due and tells how long to wait for the next call. The state
    (see `as_dict`) is one of enb.parallel._ray.NODE_STATES:

    - "connecting": not reached yet in this run.
    - "joining": it answers and is being set up (image, code, data mounts, ray container).
    - "joined": its ray container runs.
    - "down": it cannot be reached, or it stopped being part of the cluster.
    - "error": it answers, or refuses the connection, but cannot be set up: something to fix.
    """

    def __init__(self, remote_cluster: Cluster, node: ClusterNode, clock: Callable[[], float] = time.time,
                 previous: tuple[str, float, str | None] | None = None) -> None:
        """`previous` is (state, since, error) of the node at the end of the previous stage, if it was missing."""
        self.cluster = remote_cluster
        #: The row of the cluster CSV, and the same with the engine that the node has, once it is known
        self.row = self.node = node
        self.clock = clock
        self.state, self.since, self.error = previous or (enb.parallel._ray.NODE_CONNECTING, clock(), None)
        #: When the next attempt to join is due (seconds since the epoch), or None
        self.next_retry = None
        #: True once something may be left in the node (ray container, token, mounts)
        self.dirty = False
        #: True while the ray container is believed to run in the node
        self.running = False
        #: What does not work in a node that joined (e.g., data that could not be mounted)
        self.problem = None
        #: (path, process that serves it) of the data mounted with sshfs
        self.mounts = []
        self._misses = 0

    def as_dict(self) -> dict[str, object]:
        """The state of the node, as read by the head."""
        return dict(name=self.row.address, ip=self.row.node_ip, state=self.state, since=self.since,
                    error=self.error, next_retry=self.next_retry)

    def _set(self, state: str, error: str | None, next_retry: float | None = None) -> None:
        if state != self.state:
            self.since = self.clock()
        self.state, self.error, self.next_retry = state, error, next_retry
        self.cluster.write_states()

    def fail(self, state: str, error: str) -> float | None:
        """Note that the node is missing (state "down" or "error"). Return the seconds until the next attempt, or
        None if there is none."""
        delay = self.cluster.rejoin_seconds or None
        self._set(state, error, None if delay is None else self.clock() + delay)
        return delay

    def step(self) -> float | None:
        """Check the node if it joined, else try to join it. Return the seconds to wait before the next call, or
        None if there is nothing else to do with this node in this stage."""
        return self._watch() if self.state == enb.parallel._ray.NODE_JOINED else self._join()

    def _lost_mounts(self) -> list[str]:
        """The paths whose data mount stopped being served."""
        return [path for path, process in self.mounts if process.poll() is not None]

    def _still_running(self) -> bool:
        """True if the node needs no set up: its container was running and still is, with its data mounts."""
        if not self.running or self._lost_mounts():
            return False
        status, output = query_node_container(self.node, self.cluster.project_dir)
        return status == 0 and bool(output.strip())

    def _join(self) -> float | None:
        status, output = run_ssh(self.node, "true")
        if status != 0:
            refused = any(text in output for text in SSH_REFUSED)
            return self.fail(enb.parallel._ray.NODE_ERROR if refused else enb.parallel._ray.NODE_DOWN,
                             ssh_error(status, output))
        if self.state != enb.parallel._ray.NODE_ERROR:  # an error stays shown until the node joins
            self._set(enb.parallel._ray.NODE_JOINING, None)
        try:
            # If only the connection had been lost, the container may still be there, computing rows
            if not self._still_running():
                self._set_up()
        except RuntimeError as ex:
            status, output = run_ssh(self.node, "true")
            if status != 0:
                return self.fail(enb.parallel._ray.NODE_DOWN, ssh_error(status, output))
            return self.fail(enb.parallel._ray.NODE_ERROR, short_error(ex, self.row))
        self._misses = 0
        self._set(enb.parallel._ray.NODE_JOINED, self.problem)
        return HEALTH_CHECK_SECONDS

    def _set_up(self) -> None:
        """Do all that is needed to have the ray container of the node running, raising RuntimeError if it cannot."""
        remote_cluster = self.cluster
        project_dir = remote_cluster.project_dir
        self.node = node = check_node(self.row)
        ensure_image(node, remote_cluster.local_engine, remote_cluster.image)
        sync_project(node, project_dir)
        stop_event = getattr(_Commands.context, "stop_event", None) or threading.Event()
        # A stage may use ray late (e.g., after a long step on the head alone): wait as long as it runs
        while not wait_for_head(remote_cluster.head_ip, remote_cluster.ray_port, stop_event):
            if stop_event.is_set():
                raise Cancelled()
        self.dirty = True
        stop_node(node, project_dir)  # one left by a killed run, or by the connection that was lost
        self.running = False
        self._stop_mounts()
        present = existing_remote_paths(node, [p for p, _ in remote_cluster.mounts])
        volumes = [(p, c) for p, c in remote_cluster.mounts if p in present]
        problems = []
        for path, container_path in ([(p, c) for p, c in remote_cluster.mounts if p not in present]
                                     + remote_cluster.forced_mounts):
            try:
                process = mount_data(node, project_dir, path)
            except RuntimeError as ex:
                problems.append(f"rows that read {path} will fail: {short_error(ex, self.row)}")
                continue
            self.mounts.append((path, process))
            volumes.append((data_mount_dir(project_dir, path), container_path))
        if problems and run_ssh(node, "true")[0] != 0:
            raise RuntimeError(problems[0])  # the connection dropped meanwhile: it is not the data
        install_node_token(node, project_dir, remote_cluster.token)
        start_node(node, remote_cluster.image, project_dir, remote_cluster.ray_port, remote_cluster.ray_port_count,
                   volumes, remote_cluster.node_resources(self.row), remote_cluster.object_store_gb)
        self.running = True
        self.problem = "; ".join(problems) or None

    def _watch(self) -> float | None:
        """Check that the node that joined still has its ray container and its data mounts."""
        status, output = query_node_container(self.node, self.cluster.project_dir)
        lost = self._lost_mounts()
        if status == 0 and output.strip() and not lost:
            self._misses = 0
            return HEALTH_CHECK_SECONDS
        if status != 0:
            self._misses += 1
            if self._misses < HEALTH_CHECK_MISSES:
                return HEALTH_CHECK_SECONDS
            return self.fail(enb.parallel._ray.NODE_DOWN, ssh_error(status, output))
        self.running = False  # it has to be set up again
        return self.fail(enb.parallel._ray.NODE_DOWN,
                         f"lost the data mount of {lost[0]}" if lost else "the ray container stopped")

    def _stop_mounts(self) -> list[str]:
        """Stop serving the data mounts, returning their paths."""
        paths = []
        for path, process in self.mounts:
            stop_process(process)
            paths.append(path)
        self.mounts = []
        return paths

    def remove(self) -> None:
        """When the stage ends: remove from the node what was put there for it (best effort, if it answers)."""
        if not self.dirty:
            self._stop_mounts()
            return
        previous_timeout = getattr(_Commands.context, "timeout", None)
        _Commands.context.timeout = TEARDOWN_TIMEOUT_SECONDS
        try:
            reachable = remove_node_token(self.node, self.cluster.project_dir) not in (255, TIMEOUT_STATUS)
            if reachable:
                stop_node(self.node, self.cluster.project_dir)
            for path in self._stop_mounts():
                if reachable:
                    unmount_data(self.node, self.cluster.project_dir, path)
            self.dirty = self.running = False
        finally:
            _Commands.context.timeout = previous_timeout
