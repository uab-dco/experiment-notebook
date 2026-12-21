#!/usr/bin/env python3
"""Host-side management of the remote nodes of a multi-host ray cluster used by `enb run`.

`enb run` runs on the host, outside the container. When a cluster CSV is selected (``--ssh_cluster_csv_path``, or
``--ssh_csv``, given among the script options), the head of the ray cluster is the stage container itself
(started with host networking) and every remote node runs the very same container image under the container engine
of that node (podman, rootless, or docker). This module does the work of the host:

- it connects to each node with ``ssh <address>`` (and nothing else: the host name, port, user and keys are
  whatever the user's ``~/.ssh/config`` resolves for that address; the user has to make
  ``ssh <address> true`` work without any interaction),
- before the first stage, it checks every node (see :meth:`Cluster.check_nodes`): one that does not answer is left
  out for the moment, one that answers but is set up wrong stops the run. A node that has to build its image is
  only checked as far as that goes: the stage starts without it and it joins when the image is ready (state
  "building"),
- it sends what the image is built from, for the nodes that build it themselves (the default; see
  :mod:`enb.parallel._node_build`), or sends the image (``<engine> save | ssh <address> <engine> load``) if the node does
  not have it already, with ``image_source`` ``send``,
- it mounts the project folder of the head, read and write, with sshfs in
  ``~/.config/enb/mounts/<project path with '-' as separator>/`` of the node, which is mounted as ``/work`` in the
  container of the node, just as in the head (see :class:`ProjectMount`; the host starts it, so the node needs no ssh
  access to the host). Nothing is copied: the nodes read the live project folder,
- the targets of the symbolic links of the project that point outside it (e.g. datasets) are those of the node's
  own filesystem, bind-mounted in its container at the paths where the links point,
- it starts ``ray start --address <head ip>:<port>`` in a container of the node once the head is up, and removes
  that container when the stage ends,
- while a stage runs, it joins again the nodes that are missing (see :class:`NodeLink`). Which nodes are in the
  cluster is what ray tells the head, which writes it in a folder shared with the host: ssh is only used to bring a
  missing node back. The host prints nothing then: the state of each node is written to a file that the head reads,
  and the progress box shows it,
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
- ``memory_limit`` (optional): the memory that the rows may use in that machine (the head too), as a percentage or fraction
  of its RAM (``80%``, ``0.8``). Over 100% lets it use its swap; 0 or ``off``: no limit. One more row only starts there
  while that much stays available (see enb.tables._ram_gate), also if the ``memory_limit`` option is 0. It is the same as a
  ``ram_floor`` of 1 minus it (do not give both). Empty: what the options say.
- ``ram_floor`` (optional): the fraction of the RAM of that machine (the head too) that is kept free, at least 0 and
  less than 1: one more row only starts there while that is so (see enb.tables._ram_gate). With a value, the rows of
  the machine are held back even if `ram_fraction` is 0 (not with `ram_gate` False). Empty: what the options say.
- ``image`` (optional): an image of the node to use instead of the project image, which then is not sent.
- ``image_source`` (optional): how the node gets the project image. ``build`` (the default): the node builds it, with
  the versions of the head's (see :mod:`enb.parallel._node_build`), unless it already has the image built from the same
  inputs. ``send``: the head sends its own image, unless the node has one with the same id. With ``image``, nothing is
  built nor sent.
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
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

import pandas as pd
import psutil

from enb import _platform
import enb
import enb.parallel._node_build

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence

REQUIRED_COLUMNS = ("address", "node_ip")
OPTIONAL_COLUMNS = ("engine", "image", "image_source", "cpu_limit", "datasets", "memory_limit", "ram_floor")
#: The values of the image_source column, the default first (with an image given for the node, nothing is built or sent)
IMAGE_SOURCES = ("build", "send")
#: The columns that only the former format (one row per remote node, the head not included) had
FORMER_FORMAT_COLUMNS = ("head_ip", "node_interface", "head_interface")
DEFAULT_NODE_ENGINE = "podman"
#: Ports that are used by other services of the owner's machines; the ray ports must not include them
RESERVED_PORTS = (4664, 4665)
UFW_COMMENT = "enb-ray"
#: Maximum number of simultaneous ssh connections started by enb (sshd limits unauthenticated ones, MaxStartups)
MAX_PARALLEL_SSH = 10
#: Folder of the node (relative to the home of its user) where the project of the head is mounted. It is not the one
#: of earlier versions (.config/enb/remote), into which they copy with `rsync --delete`
MOUNT_ROOT = os.path.join(".config", "enb", "mounts")
CONTAINER_PROJECT_DIR = "/work"
#: Options of every ssh connection: never ask anything, and give up on a node that does not answer
SSH_OPTIONS = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=15",
               "-o", "ServerAliveCountMax=3")
#: Messages of ssh that tell that the node answers but does not let in: a configuration problem, not a node that is off
SSH_REFUSED = ("Permission denied", "Host key verification failed", "REMOTE HOST IDENTIFICATION HAS CHANGED",
               "Too many authentication failures")
#: Seconds after which a command is killed: most of them, those that copy the image or the code, and those run when a
#: stage ends
COMMAND_TIMEOUT_SECONDS = 300
TRANSFER_TIMEOUT_SECONDS = 3600
TEARDOWN_TIMEOUT_SECONDS = 30
#: Status of a command killed because it did not end in time (that of the `timeout` command)
TIMEOUT_STATUS = 124
#: Seconds between two looks, at what ray tells the head, of a node that joined
WATCH_SECONDS = 5
#: Seconds that a node has, once its container runs, to appear in the cluster
JOIN_GRACE_SECONDS = 90
#: What the head wrote longer ago than this (seconds) says nothing about the nodes
ALIVE_MAX_AGE_SECONDS = 30
#: Default of the ray_rejoin_seconds option (the wait before the first retry, doubled after each failure)
REJOIN_SECONDS = 60
#: Longest wait between two retries of a node
MAX_REJOIN_SECONDS = 1800
#: Longest error message kept in the state of a node
MAX_ERROR_LENGTH = 300
HEAD_WAIT_SECONDS = 1800
NODE_START_CHECK_SECONDS = 5
#: Where the sftp server of openssh is installed (the first existing one is used)
SFTP_SERVER_CANDIDATES = ("/usr/lib/openssh/sftp-server", "/usr/lib/ssh/sftp-server",
                          "/usr/libexec/openssh/sftp-server", "/usr/libexec/sftp-server")
#: Options of sshfs for the project folder: the head changes it while the nodes read it, so what is known about its
#: files is only kept for a second, and not at all by sshfs itself (with its directory cache, files that the head
#: changed were sometimes read cut at their former size). Their contents are kept while their size and modification
#: time do not change
SSHFS_OPTIONS = "slave,auto_cache,dir_cache=no,attr_timeout=1,entry_timeout=1"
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
    #: One of IMAGE_SOURCES: the node builds the image, or is sent the image of the head
    image_source: str = IMAGE_SOURCES[0]
    #: Fraction of the RAM of the machine that its rows keep free (see enb.tables._ram_gate), or None: what the options say
    ram_floor: float | None = None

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


def without_cluster_options(script_args: Iterable[str]) -> list[str]:
    """Return the script options without the selection of the cluster CSV (`--ssh_cluster_csv_path X`, `--ssh_csv X` and
    their `=` forms), for a stage that runs on this computer only."""
    names = ("--ssh_cluster_csv_path", "--ssh_csv")
    kept, skip = [], False
    for token in script_args:
        if skip:
            skip = False
        elif token in names:
            skip = True
        elif not any(token.startswith(name + "=") for name in names):
            kept.append(token)
    return kept


def stage_selects_no_cluster(ini_path: str | None) -> bool:
    """True if the `.ini` file of a stage (see `enb.config.aini.stage_ini_path`) says that it uses no cluster: its
    `ssh_cluster_csv_path` is empty, `None` or `none`. The nodes of the cluster are then not used in that stage."""
    if not ini_path:
        return False
    import configparser  # pylint: disable=import-outside-toplevel
    parser = configparser.ConfigParser()
    try:
        parser.read(ini_path, encoding="utf-8")
        value = parser.get("enb.config.options", "ssh_cluster_csv_path")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return False
    return value.strip().strip("'\"").lower() in ("", "none")


def stage_cluster_csv(ini_path: str | None, project_dir: str) -> str | None:
    """The absolute path of the cluster file that the `.ini` file of a stage (see `enb.config.aini.stage_ini_path`)
    selects with `ssh_cluster_csv_path`, relative to the project, or None if it selects none (or no cluster: see
    :func:`stage_selects_no_cluster`)."""
    if not ini_path:
        return None
    import configparser  # pylint: disable=import-outside-toplevel
    parser = configparser.ConfigParser()
    try:
        parser.read(ini_path, encoding="utf-8")
        value = parser.get("enb.config.options", "ssh_cluster_csv_path").strip().strip("'\"")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return None
    if value.lower() in ("", "none"):
        return None
    return os.path.abspath(os.path.join(project_dir, value))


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
    # With an image of its own, a node neither builds nor is sent anything
    values["image_source"] = values.get("image_source", "").lower() or ("send" if values["image"] else IMAGE_SOURCES[0])
    if values["image_source"] not in IMAGE_SOURCES:
        raise ValueError(f"Invalid image_source in the cluster file {path} (row {values['address']}): "
                         f"{values['image_source']!r}. It is {' or '.join(IMAGE_SOURCES)}, or empty.")
    if values["image_source"] == "build" and values["image"]:
        raise ValueError(f"The row {values['address']} of the cluster file {path} has both an image and "
                         "image_source=build: with an image, the node uses that one and nothing is built.")
    cpu_limit = values.get("cpu_limit")
    values["cpu_limit"] = int(cpu_limit) if cpu_limit else None
    values["datasets"] = enb.parallel._ray.normalized_pattern(values.get("datasets"))
    memory_limit = values.pop("memory_limit", None)
    values["ram_floor"] = _ram_floor(path, values["address"], values.get("ram_floor"))
    if memory_limit:
        if values["ram_floor"] is not None:
            raise ValueError(f"The row {values['address']} of the cluster file {path} has both memory_limit and "
                             "ram_floor (its former form): use only memory_limit.")
        values["ram_floor"] = _memory_limit_floor(path, values["address"], memory_limit)
    return ClusterNode(head_ip=head_ip, **values)


def _memory_limit_floor(path: str, address: str, text: str) -> float:
    """The ram_floor that the value of the memory_limit column of a row gives (a percentage or fraction of the RAM of
    that machine, over 100% to let it use its swap, 0 or off for no limit). Raise ValueError if it is not valid."""
    try:
        limit = enb._misc.parse_memory_limit(text, allow_sizes=False, name="memory_limit")
    except ValueError as ex:
        raise ValueError(f"Invalid memory_limit in the cluster file {path} (row {address}): {ex}") from None
    return max(0.0, 1.0 - limit) if limit else 0.0


def _ram_floor(path: str, address: str, text: str | None) -> float | None:
    """The value of the ram_floor column of a row (None if empty). Raise ValueError if it is not valid."""
    if not text:
        return None
    try:
        floor = float(text)
    except ValueError:
        floor = None
    if floor is None or not 0 <= floor < 1:  # nan is refused too
        raise ValueError(f"Invalid ram_floor in the cluster file {path} (row {address}): {text!r}. It is the fraction "
                         "of the RAM of that machine that is kept free, at least 0 and less than 1 (e.g., 0.15 for "
                         "15%), or empty.")
    return floor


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


def ram_floors_json(nodes: Iterable[ClusterNode]) -> str | None:
    """Return the JSON text for ENB_CLUSTER_RAM_FLOORS (see enb.parallel._ray), a dict node_ip -> ram_floor of the
    machines that have one (give the head's row too), or None if none has."""
    floors = {n.node_ip: n.ram_floor for n in nodes if n.ram_floor is not None}
    return json.dumps(floors) if floors else None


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


def _kill(process: subprocess.Popen) -> None:
    """Kill the process and all those of its group (it has a session of its own)."""
    _platform.kill_group(process.pid)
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
    transfer = input_pipe_from is not None
    timeout = getattr(_Commands.context, "timeout", None) \
        or (TRANSFER_TIMEOUT_SECONDS if transfer else COMMAND_TIMEOUT_SECONDS)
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


def node_mount_dir(project_dir: str) -> str:
    """The folder (relative to the home of the user of the node) where the project of the head is mounted."""
    return os.path.join(MOUNT_ROOT, project_key(project_dir))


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


def node_image(node: ClusterNode, image: str) -> str:
    """The name of the image in the node: the one given for it in the cluster CSV, or the project image."""
    return node.image or image


def ensure_image(node: ClusterNode, local_engine: str, image: str,
                 node_build: enb.parallel._node_build.NodeBuild | None = None,
                 log: Callable[[str], None] | None = None) -> bool:
    """Make sure the node has the project image, sending it from the host (`<engine> save | ssh <engine> load`)
    unless the node has one with the same id; a node with image_source=build (the default) builds it instead, from what
    node_build gives. Nothing is done if the CSV selects an image for the node. Return True if the image of the node changed.
    `log` tells what is being done (by default, only at the debug level: nothing is printed while a stage runs)."""
    if node.image:
        return False
    log = log or enb.logger.debug
    if node.image_source == "build":
        if node_build is None:
            raise RuntimeError(f"{node.address} builds the image, but there are no build inputs for it.")
        return enb.parallel._node_build.build_in_node(node, node_build, image, log)
    inspect = ["image", "inspect", "--format", "{{.Id}}", image]
    status, local_id = run([local_engine, *inspect])
    if status != 0:
        raise RuntimeError(f"The image {image} does not exist locally: {local_id.strip()}")
    status, remote_id = run_ssh(node, remote_command([node.engine, *inspect]))
    if status == 0 and remote_id.strip() == local_id.strip():
        return False
    previous_id = remote_id.strip() if status == 0 else None
    log(f"enb cluster: sending the image {image} to {node.address}")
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


def _is_inside(path: str, directory: str) -> bool:
    return path == directory or path.startswith(directory.rstrip(os.sep) + os.sep)


def _mountpoint(project_dir: str) -> Raw:
    """The mount point of the project in the node, as a part of a remote command."""
    return Raw(f'"$HOME"/{shlex.quote(node_mount_dir(project_dir))}')


def sftp_server_path() -> str | None:
    """The path of the sftp server of the host, or None."""
    return next((p for p in SFTP_SERVER_CANDIDATES if os.path.exists(p)), None)


def node_sshfs_options(node: ClusterNode) -> str:
    """The options of sshfs for the node. Raise RuntimeError if it has no sshfs."""
    status, output = run_ssh(node, "command -v sshfs >/dev/null || echo ENB_NO_SSHFS; sshfs -h 2>&1; true")
    if status != 0 or "ENB_NO_SSHFS" in output:
        raise RuntimeError(f"sshfs cannot be run in {node.address}: install it there (package sshfs). {output.strip()}")
    options = SSHFS_OPTIONS
    if "-o cache=BOOL" in output:  # sshfs 2 calls it that
        options = options.replace("dir_cache=no", "cache=no")
    if "contain_symlinks" in output:
        # Newer sshfs refuse to read the links that are absolute or contain "..": the project has them (e.g., to
        # datasets), and they are resolved in the filesystem of the node
        options += ",no_contain_symlinks"
    if os.path.basename(node.engine) == "docker":
        options += ",allow_root"  # the docker daemon runs as root (needs user_allow_other in /etc/fuse.conf)
    return options


def mount_commands(node: ClusterNode, project_dir: str, options: str = SSHFS_OPTIONS) -> tuple[list[str], list[str]]:
    """Return the two commands that, connected to each other, make the project folder of the host appear in the node:
    the sftp server of the host, and the sshfs of the node, run through ssh (which the host initiates: the node does
    not need to be able to ssh to the host)."""
    sshfs = remote_command(["sshfs", "-f", f":{os.path.abspath(project_dir)}", _mountpoint(project_dir),
                            "-o", options])
    return [sftp_server_path() or SFTP_SERVER_CANDIDATES[0]], ssh_command(node, sshfs)


class ProjectMount:
    """The project folder of the head mounted with sshfs in a node: the two processes of the host that serve it, with
    the output of each one connected to the input of the other. The mount lasts as long as they do."""

    def __init__(self, server_command: Sequence[str], client_command: Sequence[str]) -> None:
        self.errors = tempfile.TemporaryFile()
        self.processes = []
        to_client = os.pipe()
        to_server = os.pipe()
        try:
            for command, stdin, stdout in ((server_command, to_server[0], to_client[1]),
                                           (client_command, to_client[0], to_server[1])):
                # They ignore Ctrl-C, which must not stop them before the containers that read them, but they are in
                # the terminal's process group: closing it ends them, so that nothing is left serving the project
                # pylint: disable=consider-using-with
                self.processes.append(subprocess.Popen(["sh", "-c", 'trap "" INT; exec "$@"', "sh", *command],
                                                       stdin=stdin, stdout=stdout, stderr=self.errors))
        except OSError:
            self.stop()
            raise
        finally:
            for descriptor in (*to_client, *to_server):
                os.close(descriptor)

    def alive(self) -> bool:
        """True while both processes run."""
        return len(self.processes) == 2 and all(process.poll() is None for process in self.processes)

    def error_output(self) -> str:
        """What the two processes wrote in their error output (nothing after stop)."""
        if self.errors.closed:
            return ""
        self.errors.seek(0)
        return self.errors.read().decode(errors="replace").strip()

    def stop(self) -> None:
        """End the two processes."""
        for process in self.processes:
            if process.poll() is None:
                process.terminate()
        for process in self.processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self.errors.close()


def mount_project(node: ClusterNode, project_dir: str) -> ProjectMount:
    """Mount the project folder of the host, read and write, in node_mount_dir(project_dir) of the node, replacing
    what a previous run or a lost connection may have left there. Raise RuntimeError if it cannot."""
    if sftp_server_path() is None:
        raise RuntimeError(f"The sftp server of openssh is needed in this computer to mount the project in "
                           f"{node.address} (package openssh-sftp-server).")
    options = node_sshfs_options(node)
    mountpoint = _mountpoint(project_dir)
    unmount_project(node, project_dir)  # first: a dead mount does not even let `mkdir -p` succeed
    status, output = run_ssh(node, remote_command(["mkdir", "-p", mountpoint]))
    if status != 0:
        raise RuntimeError(f"Cannot create the mount point of the project in {node.address}: {output.strip()}")
    if run_ssh(node, remote_command(["mountpoint", "-q", mountpoint]))[0] == 0:
        raise RuntimeError(f"Something is still mounted in ~/{node_mount_dir(project_dir)} of {node.address} and "
                           "cannot be unmounted: unmount it there (fusermount3 -u).")
    mount = ProjectMount(*mount_commands(node, project_dir, options))
    mounted = False
    try:
        deadline = time.monotonic() + MOUNT_WAIT_SECONDS
        while time.monotonic() < deadline and mount.alive():
            if run_ssh(node, remote_command(["mountpoint", "-q", mountpoint]))[0] == 0:
                mounted = True
                return mount
            time.sleep(0.5)
        time.sleep(0.5)  # let a failing command finish telling why
        raise RuntimeError(f"Cannot mount the project in {node.address} with sshfs: {mount.error_output()!r}")
    finally:
        if not mounted:
            mount.stop()


def unmount_project(node: ClusterNode, project_dir: str) -> None:
    """Unmount the project in the node, if it is mounted. Nothing is ever removed there: what is below the mount point
    is the project of the head."""
    mountpoint = _mountpoint(project_dir)
    # Lazy (-z): a dead mount, or one still in use, is detached at once
    status, output = run_ssh(node, f"fusermount3 -uz {mountpoint} 2>/dev/null || "
                                   f"fusermount -uz {mountpoint} 2>/dev/null || true")
    if status != 0:
        enb.logger.debug(f"enb cluster: cannot unmount the project in {node.address}: {output.strip()}")


def user_args(node: ClusterNode) -> list[str]:
    """The options of `<engine> run` of a node that select the user of the container: with rootless podman, no
    --userns=keep-id, so that root of the container is the user of the node, who owns the sshfs mount of the project
    (with keep-id, crun cannot access it: "cannot stat /proc/self/fd/N: Permission denied")."""
    return [] if os.path.basename(node.engine) == "podman" else ["--user", Raw('"$(id -u):$(id -g)"')]


def volume_args(mounts: Iterable[tuple[str, str]]) -> list[str]:
    """The -v options of `<engine> run` of a node for a list of (path, container_path), the path possibly relative to
    the home of the user of the node (HOME_PREFIX)."""
    parts = []
    for path, container_path in mounts:
        if path.startswith(HOME_PREFIX):
            parts += ["-v", Raw(f'"$HOME"/{shlex.quote(path[len(HOME_PREFIX):])}:{shlex.quote(container_path)}')]
        else:
            parts += ["-v", f"{path}:{container_path}"]
    return parts


def check_command(node: ClusterNode, image: str, project_dir: str, mounts: Iterable[tuple[str, str]] = (),
                  head: tuple[str, int] | None = None) -> str:
    """Return the command line (a string) that the remote shell runs to check that a container of the node can run the
    image with its mounts, has ray, reads the project and, with `head` (address, port), reaches the head."""
    code = "import os, socket, ray\n" \
           f"assert os.listdir({CONTAINER_PROJECT_DIR!r}), 'the project folder is empty in the container'"
    if head:
        code += f"\nsocket.create_connection(({head[0]!r}, {head[1]}), 15).close()"
    # Not in the project folder (-w): a module of the project must not shadow one of python's
    parts = [node.engine, "run", "--rm", "--network=host",
             *user_args(node), *volume_args([(HOME_PREFIX + node_mount_dir(project_dir), CONTAINER_PROJECT_DIR)]),
             *volume_args(mounts), node_image(node, image), "python", "-c", code]
    return remote_command(parts)


@contextlib.contextmanager
def listening(address: str, port: int) -> Iterator[bool]:
    """Listen for connections at address:port, so that the nodes can check that they reach the head before it runs.
    Yield False (and do not listen) if it cannot be done, e.g., because the port is in use."""
    try:
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        listener = socket.socket(family, socket.SOCK_STREAM)
    except OSError:
        yield False
        return
    try:
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((address, port))
            listener.listen(64)
        except OSError:
            yield False
            return
        yield True
    finally:
        listener.close()


def node_start_command(node: ClusterNode, image: str, project_dir: str, head_port: int, port_count: int,
                       mounts: Iterable[tuple[str, str]] = (), resources: Mapping[str, float] | None = None,
                       object_store_gb: float | None = None) -> str:
    """Return the command line (a string) that the remote shell runs to start the ray node in a detached
    container, with host networking, the same image as the head, the mounted project as /work, and the given extra
    mounts, a list of (path, container_path) that exist in the node."""
    ram = Raw("--shm-size=$(awk '/MemTotal/ {printf \"%d\", $2 * 1024 * 0.9}' /proc/meminfo)")
    # No bytecode files: the project folder is that of the head
    parts = [node.engine, "run", "-d", "--rm", "--name", container_name(project_dir), "--network=host",
             f"--oom-score-adj={NODE_OOM_SCORE_ADJ}", *user_args(node), ram, "-e", "PYTHONUNBUFFERED=1",
             "-e", "PYTHONDONTWRITEBYTECODE=1"]
    # The RAY_* variables of the head's environment (e.g. RAY_local_fs_capacity_threshold) also apply to the nodes; the
    # ones enb sets itself below take precedence, being later on the command line
    for name in sorted(os.environ):
        if name.startswith("RAY_") and not name.startswith(("RAY_AUTH", "RAY_ADDRESS", "RAY_USAGE")):
            parts += ["-e", f"{name}={os.environ[name]}"]
    if not enb.config.options.disable_swap:
        # No preemptive kills of rows by ray while there is swap to absorb them
        parts += ["-e", "RAY_memory_monitor_refresh_ms=0"]
    parts += volume_args([(HOME_PREFIX + node_mount_dir(project_dir), CONTAINER_PROJECT_DIR)])
    parts += ["-v", Raw(f'"$HOME"/{shlex.quote(node_token_path(project_dir))}:{RAY_TOKEN_IN_NODE_CONTAINER}:ro'),
              *ray_environment(RAY_TOKEN_IN_NODE_CONTAINER)]
    parts += volume_args(mounts)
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


def stop_node(node: ClusterNode, project_dir: str) -> bool:
    """Remove the ray container of the project in the node, if there is one. Return False if the node does not
    answer."""
    status, output = run_ssh(node, remote_command([node.engine, "rm", "-f", container_name(project_dir)]))
    if status != 0:
        enb.logger.debug(f"enb cluster: cannot remove the container of {node.address}: {output.strip()}")
    return status not in (255, TIMEOUT_STATUS)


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
    """The remote nodes of a project: they are checked before the first stage (:meth:`check_nodes`), while each stage
    runs every node is joined to the head of ray (see :class:`NodeLink`), and they are all removed when it ends."""

    def __init__(self, nodes: Iterable[ClusterNode], local_engine: str, image: str, project_dir: str, ray_port: int,
                 ray_port_count: int, mounts: Iterable[tuple[str, str]] = (),
                 rejoin_seconds: float = REJOIN_SECONDS, dataset_dir: str | None = None,
                 node_build: enb.parallel._node_build.NodeBuild | None = None) -> None:
        # pylint: disable=too-many-arguments
        check_ray_ports(ray_port, ray_port_count)
        self.nodes = list(nodes)
        self.local_engine = local_engine
        self.image = image
        self.project_dir = os.path.abspath(project_dir)
        self.ray_port = ray_port
        self.ray_port_count = ray_port_count
        #: (host_path, container_path) of the targets of the links of the project that point outside it
        self.mounts = list(mounts)
        #: The base dataset dir of the stages, to tell which data the filter of a node needs
        self.dataset_dir = os.path.abspath(dataset_dir or os.path.join(self.project_dir, "datasets"))
        #: What the nodes with image_source=build need to build the image
        self.node_build = node_build
        #: Size of the ray object store of the nodes in GB (ray's default if None)
        self.object_store_gb = None
        #: Seconds before the first new attempt to join a missing node; 0: only one attempt per stage
        self.rejoin_seconds = rejoin_seconds
        #: node_ip -> (state, message) of the nodes that did not answer when they were checked
        self.absent = {}
        #: The ClusterNode of the head (the row of the cluster CSV that is this machine), if known: for the report
        self.head_node = None
        #: One NodeLink per node, those of the current stage (or of the last one)
        self.links = []
        self._threads = []
        self._stop_event = None
        self._states_lock = threading.Lock()
        #: Folder shared with the head (the stage container), where the state of the nodes is written
        #: (NODES_FILE_NAME) and the head writes the nodes that ray has
        self.status_dir = None
        #: Authentication token of ray for this run (see RAY_TOKEN_FILE_NAME)
        self.token = new_ray_token()

    def write_head_token(self) -> None:
        """Write the token in the status folder (readable only by the user), where the stage container reads it."""
        path = os.path.join(self.status_dir, RAY_TOKEN_FILE_NAME)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as token_file:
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
                with open(path + ".tmp", "w", encoding="utf-8") as states_file:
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

    def node_volumes(self, node: ClusterNode) -> list[tuple[str, str]]:
        """Return the (path in the node, container_path) of the targets of the links of the project that point outside
        it, resolved in the filesystem of the node: the same path as in the head, or that of the link. Raise
        RuntimeError if the node does not have one that it needs."""
        project = os.path.realpath(self.project_dir)
        volumes, candidates = [], []
        for host_path, container_path in self.mounts:
            if _is_inside(host_path, project):  # e.g., an absolute link to a folder of the project: the mounted one
                relative = os.path.relpath(host_path, project)
                source = os.path.normpath(os.path.join(node_mount_dir(self.project_dir), relative))
                volumes.append((HOME_PREFIX + source, container_path))
                continue
            paths = [host_path]
            if container_path != host_path and os.path.realpath(container_path) == host_path:
                paths.insert(0, container_path)  # an absolute link: the node resolves it by itself
            candidates.append((host_path, container_path, paths))
        present = set(existing_remote_paths(node, [p for _, _, paths in candidates for p in paths]))
        missing = []
        for host_path, container_path, paths in candidates:
            source = next((p for p in paths if p in present), None)
            if source is not None:
                volumes.append((source, container_path))
            elif self.node_needs(node, host_path):
                missing.append(paths[0])
        if missing:
            raise RuntimeError(f"{', '.join(missing)} is not in {node.address}: the project links to it and the node "
                               "needs it (put it there, or restrict the node with the datasets column of the "
                               "cluster file).")
        return volumes

    def node_needs(self, node: ClusterNode, path: str) -> bool:
        """True unless `path` (the target of a link of the project) only holds dataset entries that the filter of the
        node does not let it run."""
        pattern = node.pattern
        if enb.parallel._ray.default_pattern(pattern) or enb.parallel._ray.filter_cohorts(pattern) is not None:
            return True  # which files are in a cohort is only known by the scripts
        found, seen = False, set()
        for folder, folders, files in os.walk(self.dataset_dir, followlinks=True):
            real_folder = os.path.realpath(folder)
            if real_folder in seen:
                folders.clear()
                continue
            seen.add(real_folder)
            for name in files:
                entry = os.path.join(folder, name)
                if _is_inside(os.path.realpath(entry), path):
                    found = True
                    relative = os.path.relpath(entry, self.dataset_dir).replace(os.sep, "/")
                    if enb.parallel._ray.path_matches(relative, pattern):
                        return True
        return not found  # not a part of the dataset: needed

    def check_nodes(self) -> list[tuple[ClusterNode, str]]:
        """Before the first stage, set every node up as far as possible without the head: image, project mount, the
        data it needs and a container. Return (node, what is wrong) of those that answer but are set up wrong: the
        run must not start. Those that do not answer are noted in `absent` (and returned by nobody): they are tried
        again while the stages run."""
        results = {}
        stop_event = threading.Event()
        head = (self.head_ip, self.ray_port)

        with listening(*head) as is_listening:
            def check(node: ClusterNode) -> None:
                _Commands.context.stop_event = stop_event
                try:
                    results[node.node_ip] = self.check_one_node(node, head if is_listening else None)
                except Cancelled:
                    pass
                except Exception as ex:  # pylint: disable=broad-except
                    results[node.node_ip] = (enb.parallel._ray.NODE_ERROR, repr(ex))
                finally:
                    _Commands.context.stop_event = None

            threads = [threading.Thread(target=check, args=(node,), daemon=True) for node in self.nodes]
            try:
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join()
            except BaseException:  # e.g., Ctrl-C: the commands that run are killed
                stop_event.set()
                for thread in threads:
                    thread.join(TEARDOWN_TIMEOUT_SECONDS)
                raise

        self.absent = {ip: result for ip, result in results.items()
                       if result is not None and result[0] == enb.parallel._ray.NODE_DOWN}
        return [(node, results[node.node_ip][1]) for node in self.nodes
                if results.get(node.node_ip) is not None
                and results[node.node_ip][0] == enb.parallel._ray.NODE_ERROR]

    def check_one_node(self, node: ClusterNode, head: tuple[str, int] | None = None) -> tuple[str, str] | None:
        """Check one node (see check_nodes). Return None if it is fine, else (state, message), the state being "down"
        if it does not answer and "error" if it is set up wrong."""
        status, output = run_ssh(node, "true")
        if status != 0:
            if any(text in output for text in SSH_REFUSED):
                return (enb.parallel._ray.NODE_ERROR,
                        f"ssh refuses the connection: {ssh_error(status, output)}\n"
                        + SSH_HELP.format(address=node.address))
            return enb.parallel._ray.NODE_DOWN, ssh_error(status, output)
        mount, found = None, node
        try:
            found = check_node(node)
            if self.needs_build(found):
                # It can take long: the stage starts without this node, whose link builds the image and joins it
                return None
            # A node that is sent the image is told of it only at the debug level
            ensure_image(found, self.local_engine, self.image, self.node_build)
            stop_node(found, self.project_dir)  # one left by a killed run would still be using the mount
            mount = mount_project(found, self.project_dir)
            volumes = self.node_volumes(found)
            status, output = run_ssh(found, check_command(found, self.image, self.project_dir, volumes, head))
            if status != 0:
                raise RuntimeError(
                    f"A container of {node.address} cannot run the image with the project mounted"
                    + (f" and reach the head at {head[0]}:{head[1]} (check the firewall, see enb run --dry-run)"
                       if head else "") + f". Status {status}, output:\n{output.strip()}")
        except RuntimeError as ex:
            status, output = run_ssh(node, "true")
            if status != 0:
                return enb.parallel._ray.NODE_DOWN, ssh_error(status, output)
            return enb.parallel._ray.NODE_ERROR, str(ex)
        finally:
            if mount is not None:
                # Also when the check is interrupted (stop_event set): the node must not stay mounted
                stop_event, _Commands.context.stop_event = getattr(_Commands.context, "stop_event", None), None
                try:
                    unmount_project(found, self.project_dir)
                finally:
                    _Commands.context.stop_event = stop_event
                    mount.stop()
        return None

    def needs_build(self, node: ClusterNode) -> bool:
        """True if the node builds its image and does not have it built from the current inputs yet."""
        return (node.image_source == "build" and not node.image and self.node_build is not None
                and not enb.parallel._node_build.has_current_image(node, self.node_build, self.image))

    def alive_nodes(self, now: float) -> set[str] | None:
        """The addresses of the nodes that ray has, as the head last wrote them, or None if it did not lately."""
        if not self.status_dir:
            return None
        try:
            with open(os.path.join(self.status_dir, enb.parallel._ray.ALIVE_FILE_NAME), encoding="utf-8") as alive_file:
                written = json.load(alive_file)
            if now - written["time"] > ALIVE_MAX_AGE_SECONDS:
                return None
            return set(written["alive"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def retry_delay(self, failures: int) -> float | None:
        """Seconds until the next attempt to join a node that failed `failures` times in a row, or None."""
        if not self.rejoin_seconds:
            return None
        return min(self.rejoin_seconds * 2 ** min(failures - 1, 30), max(MAX_REJOIN_SECONDS, self.rejoin_seconds))

    def dry_run_commands(self) -> list[str]:
        """Return the list of the commands, as text, that enb run runs on the host (and in the nodes) for each node,
        for the --dry-run option."""
        lines = ["# before the first stage each node is set up and checked: a node that does not answer is left out "
                 "for the moment, one that is set up wrong stops the run",
                 f"# while a stage runs, a missing node is tried again after {self.rejoin_seconds:g} s, a wait that "
                 f"doubles with each failure up to {MAX_REJOIN_SECONDS / 60:g} minutes"
                 if self.rejoin_seconds else "# each node is tried once per stage (ray_rejoin_seconds is 0)"]
        for node in self.nodes:
            lines.append(shlex.join(ssh_command(node, "true")))
            if not node.image and node.image_source == "build":
                lines += enb.parallel._node_build.dry_run_lines(node, self.image, ssh_command)
            elif not node.image:
                lines.append(f"{shlex.join([self.local_engine, 'save', self.image])} | "
                             + shlex.join(ssh_command(node, remote_command([node.engine, "load"]))))
            lines.append(shlex.join(ssh_command(
                node, f'mkdir -p "$HOME"/{shlex.quote(node_mount_dir(self.project_dir))}')))
            server, client = mount_commands(node, self.project_dir)
            lines.append(f"# the project is mounted in {node.address} by connecting to each other: "
                         f"{shlex.join(server)} <-> {shlex.join(client)}")
            volumes = []
            for path, container_path in self.mounts:
                lines.append(f"# {path} has to be in {node.address} (it is used from there, as {container_path} in "
                             "its container)")
                volumes.append((path, container_path))
            lines.append(shlex.join(ssh_command(node, check_command(
                node, self.image, self.project_dir, volumes, (self.head_ip, self.ray_port)))))
            lines.append(f"# the ray authentication token of this run (new, random, not shown) is sent to {node.address} "
                         "through the standard input of: "
                         + shlex.join(ssh_command(node, f'umask 077 && mkdir -p "$HOME"/{RAY_TOKEN_NODE_DIR} && '
                                                        f'cat > "$HOME"/{node_token_path(self.project_dir)}')))
            lines.append(shlex.join(ssh_command(node, node_start_command(
                node, self.image, self.project_dir, self.ray_port, self.ray_port_count, volumes,
                resources=self.node_resources(node), object_store_gb=self.object_store_gb))))
        return lines

    def create_links(self, clock: Callable[[], float] = time.time) -> list[NodeLink]:
        """Make the NodeLink of every node for a new stage (in self.links) and write their states. A node that was
        missing at the end of the previous stage (or when the nodes were checked) starts as such, so that the head
        does not wait for it, and is tried again when it was due."""
        previous = {link.row.node_ip: (link.state, link.since, link.error, link.failures, link.next_retry)
                    for link in self.links
                    if link.state in (enb.parallel._ray.NODE_DOWN, enb.parallel._ray.NODE_ERROR)}
        if not self.links:
            now = clock()
            delay = self.retry_delay(1)
            previous = {ip: (state, now, short_error(message), 1, None if delay is None else now + delay)
                        for ip, (state, message) in self.absent.items()}
        if self.status_dir:
            with contextlib.suppress(OSError):  # what the head of the previous stage wrote says nothing now
                os.remove(os.path.join(self.status_dir, enb.parallel._ray.ALIVE_FILE_NAME))
        self.links = [NodeLink(self, node, clock, previous.get(node.node_ip)) for node in self.nodes]
        self.write_states()
        return self.links

    def keep_joined(self, link: NodeLink, stop_event: threading.Event) -> None:
        """Run the steps of the link of a node until the stage ends (stop_event), or there is nothing else to do."""
        _Commands.context.stop_event = stop_event
        delay = max(0.0, link.next_retry - link.clock()) if link.next_retry else 0.0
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
    """What the host does with one node of the cluster while a stage runs: join it to the head of ray, and join it
    again when it is missing. `step` does what is due and tells how long to wait for the next call. The state (see
    `as_dict`) is one of enb.parallel._ray.NODE_STATES:

    - "connecting": not reached yet in this run.
    - "building": it answers and is building its project image (`image_source` build); the head does not wait for it.
    - "joining": it answers and is being set up (image, project mount, ray container).
    - "joined": its ray container runs.
    - "down": it cannot be reached, or it left the ray cluster.
    - "error": it answers, or refuses the connection, but cannot be set up: something to fix.

    Whether a node that joined is still there is what ray tells the head (:meth:`Cluster.alive_nodes`), and whether
    its project mount is still served: nothing is asked to the node.
    """

    def __init__(self, remote_cluster: Cluster, node: ClusterNode, clock: Callable[[], float] = time.time,
                 previous: tuple[str, float, str | None, int, float | None] | None = None) -> None:
        """`previous` is (state, since, error, failures, next_retry) of a node that was missing."""
        self.cluster = remote_cluster
        #: The row of the cluster CSV, and the same with the engine that the node has, once it is known
        self.row = self.node = node
        self.clock = clock
        #: The state, when it was entered, the last error, failed attempts in a row, and when the next one is due
        #: (seconds since the epoch), or None
        self.state, self.since, self.error, self.failures, self.next_retry = \
            previous or (enb.parallel._ray.NODE_CONNECTING, clock(), None, 0, None)
        #: True once something may be left in the node (ray container, token, mount)
        self.dirty = False
        #: The mount of the project in the node, or None
        self.mount = None
        #: When the container was started, and whether ray had the node afterwards
        self.started = 0.0
        self.seen = False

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
        self.failures += 1
        delay = self.cluster.retry_delay(self.failures)
        self._set(state, error, None if delay is None else self.clock() + delay)
        return delay

    def step(self) -> float | None:
        """Look at the node if it joined, else try to join it. Return the seconds to wait before the next call, or
        None if there is nothing else to do with this node in this stage."""
        return self._watch() if self.state == enb.parallel._ray.NODE_JOINED else self._join()

    def _mount_lost(self) -> bool:
        return self.mount is not None and not self.mount.alive()

    def _in_ray(self) -> bool | None:
        """True or False if the head tells that ray has the node or not, None if it does not tell."""
        alive = self.cluster.alive_nodes(self.clock())
        return None if alive is None else self.row.node_ip in alive

    def _watch(self) -> float | None:
        if self._mount_lost():
            # Its rows cannot read the project anymore: remove the container, so that they run elsewhere
            try:  # how the two programs that serve it ended: only for the debug log, never a reason to fail
                statuses = [process.poll() for process in self.mount.processes]
                output = self.mount.error_output()
            except Exception:  # pylint: disable=broad-except
                statuses, output = [], ""
            reachable = stop_node(self.node, self.cluster.project_dir)
            self._stop_mount(reachable)
            enb.logger.debug(f"The mount of the project in {self.node.address} ended (exit status of the sftp server and of "
                             f"the sshfs client: {statuses})" + (f": {output[-500:]}" if output else ""))
            return self.fail(enb.parallel._ray.NODE_DOWN,
                             "lost the mount of the project folder" if reachable else "lost the connection with it")
        in_ray = self._in_ray()
        if in_ray:
            self.seen, self.failures = True, 0
        elif in_ray is not None:
            if self.seen:  # ray does not take it back: it has to be started again
                return self.fail(enb.parallel._ray.NODE_DOWN, "it left the ray cluster")
            if self.clock() - self.started >= JOIN_GRACE_SECONDS:
                stop_node(self.node, self.cluster.project_dir)  # it must not join when nobody looks
                return self.fail(enb.parallel._ray.NODE_ERROR,
                                 "its ray container did not join the cluster (see the firewall rules of "
                                 "enb run --dry-run)")
        return WATCH_SECONDS

    def _join(self) -> float | None:
        status, output = run_ssh(self.node, "true")
        if status != 0:
            refused = any(text in output for text in SSH_REFUSED)
            return self.fail(enb.parallel._ray.NODE_ERROR if refused else enb.parallel._ray.NODE_DOWN,
                             ssh_error(status, output))
        if self.state != enb.parallel._ray.NODE_ERROR:  # an error stays shown until the node joins
            self._set(enb.parallel._ray.NODE_JOINING, None)
        try:
            self._set_up()
        except RuntimeError as ex:
            status, output = run_ssh(self.node, "true")
            self._stop_mount(reachable=status == 0)  # nothing is left mounted while it waits
            if status != 0:
                return self.fail(enb.parallel._ray.NODE_DOWN, ssh_error(status, output))
            return self.fail(enb.parallel._ray.NODE_ERROR, short_error(ex, self.row))
        self.started, self.seen = self.clock(), False
        self._set(enb.parallel._ray.NODE_JOINED, None)
        return WATCH_SECONDS

    def _set_up(self) -> None:
        """Do all that is needed to have the ray container of the node running, raising RuntimeError if it cannot."""
        remote_cluster = self.cluster
        project_dir = remote_cluster.project_dir
        self.node = node = check_node(self.row)
        building = remote_cluster.needs_build(node)
        if building:
            self._set(enb.parallel._ray.NODE_BUILDING, None)
        ensure_image(node, remote_cluster.local_engine, remote_cluster.image, remote_cluster.node_build)
        if building:
            self._set(enb.parallel._ray.NODE_JOINING, None)
        self.dirty = True
        stop_node(node, project_dir)  # one left by a killed run, or by the connection that was lost
        self._stop_mount()
        self.mount = mount_project(node, project_dir)
        volumes = remote_cluster.node_volumes(node)
        stop_event = getattr(_Commands.context, "stop_event", None) or threading.Event()
        # A stage may use ray late (e.g., after a long step on the head alone): wait as long as it runs
        while not wait_for_head(remote_cluster.head_ip, remote_cluster.ray_port, stop_event):
            if stop_event.is_set():
                raise Cancelled()
        install_node_token(node, project_dir, remote_cluster.token)
        start_node(node, remote_cluster.image, project_dir, remote_cluster.ray_port, remote_cluster.ray_port_count,
                   volumes, remote_cluster.node_resources(self.row), remote_cluster.object_store_gb)

    def _stop_mount(self, reachable: bool = True) -> None:
        """Unmount the project in the node (if it answers) and stop serving it."""
        if self.mount is None:
            return
        if reachable:
            unmount_project(self.node, self.cluster.project_dir)
        self.mount.stop()
        self.mount = None

    def remove(self) -> None:
        """When the stage ends: remove from the node what was put there for it (best effort, if it answers)."""
        if not self.dirty:
            return
        previous_timeout = getattr(_Commands.context, "timeout", None)
        _Commands.context.timeout = TEARDOWN_TIMEOUT_SECONDS
        try:
            reachable = remove_node_token(self.node, self.cluster.project_dir) not in (255, TIMEOUT_STATUS)
            if reachable:
                stop_node(self.node, self.cluster.project_dir)
            self._stop_mount(reachable)
            self.dirty = False
        finally:
            _Commands.context.timeout = previous_timeout
