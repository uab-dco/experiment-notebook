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
- it tells which firewall rules (ufw) the head and the nodes need, bound to the address of the peer.

The cluster CSV is the same file in every node of the cluster. It has one row per node, the one that runs `enb run`
(the head) included, with these columns (lines starting with ``#`` are comments):

- ``address``: what is passed to ssh (typically a ``Host`` alias of ``~/.ssh/config``). Not used for the head.
- ``node_ip``: the address of the node, the one the other nodes reach it at (e.g., that of an ip tunnel). The head is
  the row whose ``node_ip`` is an address of a network interface of the computer that runs `enb run`: if no row or
  more than one match, `enb run` stops and says so. The head advertises its ``node_ip``.
- ``cpu_limit`` (optional): the number of CPUs ray may use in the node (in the head: ``--ray_head_cpus`` has priority).
- ``datasets`` (optional): which dataset entries the node may run (see enb.parallel_ray.path_matches). It is ignored in
  the row of the head, which runs every entry (so that the file can be the same everywhere).
- ``image`` (optional): an image of the node to use instead of the project image, which then is not sent.
- ``engine`` (optional): the container engine of the node. By default, podman if the node has it and else docker.

The former format, deprecated, has one row per remote node and the columns ``address``, ``node_ip``, ``node_interface``,
``head_ip`` and ``head_interface`` (the interfaces are ignored now) and the optional ones: it is still read, with a
warning.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/19"

import concurrent.futures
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
import threading
import time

import pandas as pd
import psutil

import enb

REQUIRED_COLUMNS = ("address", "node_ip")
#: The columns of the former format with one row per remote node, which are required in it (the interfaces were too)
LEGACY_REQUIRED_COLUMNS = ("address", "node_ip", "head_ip")
OPTIONAL_COLUMNS = ("engine", "image", "cpu_limit", "datasets")
LEGACY_COLUMNS = ("head_ip", "node_interface", "head_interface")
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
#: An ssh connection that fails with this status (ssh's own error) is retried: the link may be down for a while
SSH_CONNECTION_FAILED_STATUS = 255
SSH_RETRIES = 3
SSH_RETRY_SECONDS = 20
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
#: Name of the file (in the status dir of the cluster) with the addresses of the nodes that could not start
FAILED_FILE_NAME = "failed"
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


@dataclasses.dataclass(frozen=True)
class ClusterNode:
    """A remote node of the cluster, a row of the cluster CSV."""
    address: str
    node_ip: str
    #: The address advertised by the head (the `node_ip` of the head's row)
    head_ip: str
    engine: str = DEFAULT_NODE_ENGINE
    image: str = None
    cpu_limit: int = None
    #: Regular expression (alternatives joined with `|`) searched in the path of the dataset entries (relative to the
    #: base dataset dir) that the node may run; see enb.parallel_ray.path_matches. Empty or `*`: all of them.
    datasets: str = ".*"
    #: If True, the engine is the one the node has (podman, else docker), looked for when the node is prepared
    detect_engine: bool = False

    @property
    def pattern(self):
        """The regular expression of `datasets`."""
        return enb.parallel_ray.normalized_pattern(self.datasets)


def script_option_value(script_args, names):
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


def cluster_csv_path(script_args):
    """Return the absolute path of the cluster CSV selected in the script options, or None."""
    value = script_option_value(script_args, ("--ssh_cluster_csv_path", "--ssh_csv"))
    return os.path.abspath(value) if value else None


def absolute_cluster_option(script_args):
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


def ray_ports(script_args):
    """Return (ray_port, ray_port_count) as selected in the script options, or their defaults."""
    port = script_option_value(script_args, ("--ray_port",))
    count = script_option_value(script_args, ("--ray_port_count",))
    return (int(port) if port is not None else int(enb.config.options.ray_port),
            int(count) if count is not None else int(enb.config.options.ray_port_count))


def check_ray_ports(port, count):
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
    """The content of a cluster CSV, seen from the computer that runs `enb run`: its own row (None in the former
    format, which has no row for the head) and the other nodes, with the address of the head."""
    head: ClusterNode
    nodes: list


def local_addresses():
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


_warned_legacy_format = set()


def _node_from_row(path, row, columns, head_ip):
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
    values["datasets"] = enb.parallel_ray.normalized_pattern(values.get("datasets"))
    return ClusterNode(head_ip=head_ip, **values)


def read_cluster(path, addresses=None):
    """Return the :class:`ClusterDefinition` of the cluster CSV (see the module docstring). `addresses` are the
    addresses of this computer, by default those of its network interfaces. Raise ValueError, saying what is wrong,
    if the file cannot be used: in particular, if this computer is not in the file or is in more than one row."""
    try:
        table = pd.read_csv(path, comment="#", dtype=str, keep_default_na=False, skipinitialspace=True)
    except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError) as ex:
        raise ValueError(f"Cannot read the cluster file {path}: {ex}") from ex
    table.columns = [c.strip() for c in table.columns]
    columns = list(table.columns)
    legacy = "head_ip" in columns
    required = LEGACY_REQUIRED_COLUMNS if legacy else REQUIRED_COLUMNS
    missing = [c for c in required if c not in columns]
    if missing:
        raise ValueError(f"The cluster file {path} has no column(s) {', '.join(missing)}. It needs "
                         f"{', '.join(REQUIRED_COLUMNS)} (and optionally {', '.join(OPTIONAL_COLUMNS)}).")
    if legacy:
        if path not in _warned_legacy_format:
            _warned_legacy_format.add(path)
            enb.logger.warn(
                f"The cluster file {path} uses the former format (one row per remote node, with the columns head_ip, "
                "node_interface and head_interface), which is deprecated. Use one row per node, the head included "
                f"and the same file in every node, with the columns {', '.join(REQUIRED_COLUMNS)}: the head is "
                "the row whose node_ip is an address of this computer.")
        head_ips = {row["head_ip"].strip() for _, row in table.iterrows()}
        if "" in head_ips:
            raise ValueError(f"The cluster file {path} has a row without a value for head_ip.")
        if len(head_ips) > 1:
            raise ValueError(f"The cluster file {path} has different head_ip values: the head advertises one "
                             "address, so it has to be the same in all the rows.")
        nodes = [_node_from_row(path, row, columns, head_ips.copy().pop()) for _, row in table.iterrows()]
        head = None
    else:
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
    if any(not enb.parallel_ray.default_pattern(n.pattern) for n in nodes):
        enb.parallel_ray.group_resources(len(nodes))  # raises ValueError if there are too many nodes
    return ClusterDefinition(head=head, nodes=nodes)


def read_cluster_csv(path, addresses=None):
    """Return the list of the remote :class:`ClusterNode` of the cluster CSV (see `read_cluster`)."""
    return read_cluster(path, addresses).nodes


def filters_json(nodes):
    """Return the JSON text for ENB_CLUSTER_FILTERS (see enb.parallel_ray) or None if no node has a filter."""
    if all(enb.parallel_ray.default_pattern(n.pattern) for n in nodes):
        return None
    return json.dumps([dict(node_ip=n.node_ip, pattern=n.pattern) for n in nodes])


def filter_summary(nodes):
    """Return the lines that tell which node runs which dataset entries (empty if all run all of them)."""
    if filters_json(nodes) is None:
        return []
    return ["enb cluster: the head runs every dataset entry"] + [
        f"enb cluster: {n.address} runs only dataset entries matching {n.pattern}"
        if not enb.parallel_ray.default_pattern(n.pattern) else f"enb cluster: {n.address} runs every dataset entry"
        for n in nodes]


def ufw_rules(nodes, ray_port, ray_port_count):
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


def ufw_message(nodes, ray_port, ray_port_count):
    """Return the text that tells the user which firewall rules are needed, and where to run them."""
    lines = ["enb cluster: if the nodes cannot reach the head (or the head the nodes), allow the traffic between "
             "them, once, by running these commands (enb does not run them):"]
    lines += [f"  on {'the head' if where == 'head' else where}: {command}"
              for where, command in ufw_rules(nodes, ray_port, ray_port_count)]
    return "\n".join(lines)


def remote_command(parts):
    """Return the shell command line for the remote shell: every part is quoted, except those that are `Raw`."""
    return " ".join(p if isinstance(p, Raw) else shlex.quote(str(p)) for p in parts)


def ray_environment(token_path):
    """Return the options of `<engine> run` (a list of strings) that make ray use the token file at token_path
    (inside the container) and keep it from asking about, or sending, usage statistics."""
    return ["-e", "RAY_AUTH_MODE=token", "-e", f"RAY_AUTH_TOKEN_PATH={token_path}",
            "-e", "RAY_USAGE_STATS_ENABLED=0", "-e", "RAY_USAGE_STATS_PROMPT_ENABLED=0"]


def new_ray_token():
    """Return a new random authentication token for ray (as ray makes its own: 256 random bits in hex)."""
    return secrets.token_hex(32)


def node_token_path(project_dir):
    """The path, relative to the home of the user of the node, of the file with the token of the project."""
    return os.path.join(RAY_TOKEN_NODE_DIR, container_name(project_dir))


def install_node_token(node, project_dir, token):
    """Write the token in the node (readable only by its user) through ssh, sending it by standard input."""
    path = shlex.quote(node_token_path(project_dir))
    command = f'umask 077 && mkdir -p "$HOME"/{shlex.quote(RAY_TOKEN_NODE_DIR)} && cat > "$HOME"/{path}'
    status, output = run(ssh_command(node, command), input_text=token)
    if status != 0:
        raise RuntimeError(f"Cannot write the ray token in {node.address} (status {status}): {output.strip()}")


def remove_node_token(node, project_dir):
    """Remove the file with the token of the project from the node, if it is there."""
    run_ssh(node, f'rm -f "$HOME"/{shlex.quote(node_token_path(project_dir))}', retries=0)


def ssh_command(node, command):
    """Return the local command that runs `command` (a string) in the node: ssh is called with the address of the
    node alone (host, port, user and keys come from the user's ssh configuration), never asking anything."""
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", node.address, command]


def run(command, input_pipe_from=None, input_text=None):
    """Run a local command, returning (status, output). If input_pipe_from is a command, its output is piped
    into the standard input of command; if input_text is given, it is sent to the standard input instead.
    This is the only place that runs processes."""
    if input_pipe_from is None:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False,
                                input=input_text)
        return result.returncode, result.stdout
    producer = subprocess.Popen(input_pipe_from, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    result = subprocess.run(command, stdin=producer.stdout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, check=False)
    producer.stdout.close()
    producer_status = producer.wait()
    if producer_status != 0 and result.returncode == 0:
        return producer_status, producer.stderr.read().decode(errors="replace")
    return result.returncode, result.stdout


def run_ssh(node, command, retries=SSH_RETRIES, retry_seconds=SSH_RETRY_SECONDS):
    """Run `command` in the node by ssh and return (status, output). If ssh itself cannot connect (status 255),
    it is retried a few times, since the link to a node may be down for a while."""
    status, output = run(ssh_command(node, command))
    for _ in range(retries):
        if status != SSH_CONNECTION_FAILED_STATUS:
            break
        enb.logger.verbose(f"enb cluster: cannot connect to {node.address}, trying again in {retry_seconds} s")
        time.sleep(retry_seconds)
        status, output = run(ssh_command(node, command))
    return status, output


def project_key(project_dir):
    """The absolute path of the project with '-' as separator, as in the folder of its container definition."""
    return os.path.abspath(project_dir).replace(os.sep, "-")


def container_name(project_dir):
    """The name of the container of the ray node of the project, in the node."""
    return re.sub(r"[^A-Za-z0-9_.-]", "-", "enb-ray" + project_key(project_dir))


def remote_project_dir(project_dir):
    """The folder (relative to the home of the user) of the node where the project is copied."""
    return os.path.join(REMOTE_ROOT, project_key(project_dir))


def check_node(node):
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


def sync_project(node, project_dir):
    """Copy the code of the project to the node with rsync, returning the folder, relative to the home of the user
    of the node. Symbolic links are copied as such (they have to work in the node, mounted at the same path)."""
    remote_dir = remote_project_dir(project_dir)
    status, output = run_ssh(node, remote_command(["mkdir", "-p", remote_dir]))
    if status != 0:
        raise RuntimeError(f"Cannot create {remote_dir} in {node.address}: {output.strip()}")
    command = ["rsync", "-a", "--delete", "-e", "ssh -o BatchMode=yes -o ConnectTimeout=15",
               *[f"--exclude=/{name}" for name in RSYNC_EXCLUDES],
               os.path.abspath(project_dir).rstrip(os.sep) + os.sep, f"{node.address}:{remote_dir}/"]
    status, output = run(command)
    if status != 0:
        raise RuntimeError(f"Cannot copy the project to {node.address} with rsync (status {status}): "
                           f"{output.strip()}")
    return remote_dir


def node_image(node, image):
    """The name of the image in the node: the one given for it in the cluster CSV, or the project image."""
    return node.image or image


def ensure_image(node, local_engine, image):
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
    enb.logger.info(f"enb cluster: sending the image {image} to {node.address}")
    status, output = run(ssh_command(node, remote_command([node.engine, "load"])),
                         input_pipe_from=[local_engine, "save", image])
    if status != 0:
        raise RuntimeError(f"Cannot send the image to {node.address} (status {status}): {output.strip()}")
    if previous_id:
        # The image that the new one replaced is left without a name and several GB big: remove it (not if in use)
        run_ssh(node, remote_command([node.engine, "rmi", previous_id]), retries=0)
    return True


def existing_remote_paths(node, paths):
    """Return the subset of `paths` that exist in the node."""
    if not paths:
        return []
    script = "for p in " + " ".join(shlex.quote(p) for p in paths) + '; do test -e "$p" && echo "$p"; done; true'
    status, output = run_ssh(node, script)
    if status != 0:
        raise RuntimeError(f"Cannot check the paths in {node.address}: {output.strip()}")
    found = set(output.splitlines())
    return [p for p in paths if p in found]


def data_mount_dir(project_dir, path):
    """The folder (with the prefix HOME_PREFIX: relative to the home of the user of the node) where `path` of the
    head is mounted with sshfs in the node."""
    return HOME_PREFIX + os.path.join(REMOTE_ROOT, project_key(project_dir) + "-data",
                                      os.path.abspath(path).replace(os.sep, "-"))


def _home_mountpoint(project_dir, path):
    """The mount point of `path` in the node, as a part of a remote command."""
    return Raw(f'"$HOME"/{shlex.quote(data_mount_dir(project_dir, path)[len(HOME_PREFIX):])}')


def sftp_server_path():
    """The path of the sftp server of the host, or None."""
    return next((p for p in SFTP_SERVER_CANDIDATES if os.path.exists(p)), None)


def mount_data_command(node, project_dir, path):
    """Return the command (a list) that the host runs to make `path` of the host appear, read only, in the node
    (see mount_data). The host's sftp server (read only) and the node's sshfs talk through ssh, which the host
    initiates (the node does not need to be able to ssh to the host)."""
    sshfs = remote_command(["sshfs", f":{os.path.abspath(path)}", _home_mountpoint(project_dir, path),
                            "-o", SSHFS_OPTIONS])
    return ["dpipe", sftp_server_path() or SFTP_SERVER_CANDIDATES[0], "-R", "=",
            *ssh_command(node, sshfs)]


def mount_data(node, project_dir, path):
    """Mount `path` (a folder of the host, e.g. a dataset that does not fit in the node) read only in the node, with
    sshfs through dpipe (package vde2), and return the process that serves it (it has to stay alive). The path
    to use in the node is data_mount_dir(project_dir, path)."""
    if shutil.which("dpipe") is None or sftp_server_path() is None:
        raise RuntimeError("dpipe (package vde2) and the sftp server of openssh are needed in this host to mount "
                           f"{path} in {node.address}.")
    status, output = run_ssh(node, remote_command(["mkdir", "-p", _home_mountpoint(project_dir, path)]))
    if status != 0:
        raise RuntimeError(f"Cannot create the mount point of {path} in {node.address}: {output.strip()}")
    unmount_data(node, project_dir, path)
    # A process group of its own, to stop the whole pipe; not a session of its own: dpipe aborts with
    # "cannot create pgrp" if it is a session leader
    group = dict(process_group=0) if sys.version_info >= (3, 11) else dict(preexec_fn=os.setpgrp)
    # pylint: disable=consider-using-with
    process = subprocess.Popen(mount_data_command(node, project_dir, path), stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, **group)
    deadline = time.time() + MOUNT_WAIT_SECONDS
    status = None
    while time.time() < deadline:
        status, _ = run_ssh(node, remote_command(["mountpoint", "-q", _home_mountpoint(project_dir, path)]),
                            retries=0)
        if status == 0:
            return process
        if process.poll() is not None:
            break
        time.sleep(1)
    stop_process(process)
    error_output = process.stderr.read().decode(errors="replace").strip()
    raise RuntimeError(f"Cannot mount {path} in {node.address} with sshfs: dpipe exit status {process.returncode}, "
                       f"`mountpoint -q` status {status} in the node. Output of dpipe/ssh: {error_output!r}")


def stop_process(process):
    """Terminate the (session of the) process started by mount_data."""
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        process.wait()


def unmount_data(node, project_dir, path):
    """Unmount the folder of `path` in the node, if it is mounted."""
    mountpoint = _home_mountpoint(project_dir, path)
    status, output = run_ssh(node, f"fusermount3 -u {mountpoint} || fusermount -u {mountpoint} || true", retries=0)
    if status != 0:
        enb.logger.debug(f"enb cluster: cannot unmount {path} in {node.address}: {output.strip()}")


def node_start_command(node, image, project_dir, head_port, port_count, mounts=(), resources=None,
                       object_store_gb=None):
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


def stop_node(node, project_dir):
    """Remove the ray container of the project in the node, if there is one."""
    status, output = run_ssh(node, remote_command([node.engine, "rm", "-f", container_name(project_dir)]))
    if status != 0:
        enb.logger.debug(f"enb cluster: cannot remove the container of {node.address}: {output.strip()}")


def start_node(node, image, project_dir, head_port, port_count, mounts=(), resources=None, object_store_gb=None):
    """Start the ray node of the project in the node (replacing any previous one) and check that it stays up."""
    stop_node(node, project_dir)
    command = node_start_command(node, image, project_dir, head_port, port_count, mounts, resources,
                                 object_store_gb)
    status, output = run_ssh(node, command)
    if status != 0:
        raise RuntimeError(f"Cannot start the ray node in {node.address} (status {status}): {output.strip()}")
    time.sleep(NODE_START_CHECK_SECONDS)
    name = container_name(project_dir)
    status, output = run_ssh(node, remote_command([node.engine, "ps", "-q", "--filter", f"name=^{name}$"]))
    if status != 0 or not output.strip():
        _, logs = run_ssh(node, remote_command([node.engine, "logs", "--tail", "20", name]))
        raise RuntimeError(f"The ray node of {node.address} stopped right after starting. Its last output:\n"
                           f"{logs.strip()}\nIf it cannot reach the head, check the firewall rules "
                           f"(see enb run --dry-run).")


def wait_for_head(head_ip, port, stop_event, timeout=HEAD_WAIT_SECONDS):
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
    """The remote nodes of a project: prepared once (ssh check, image, code), and started and stopped around
    each stage."""

    def __init__(self, nodes, local_engine, image, project_dir, ray_port, ray_port_count, mounts=(),
                 forced_mounts=()):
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
        self._thread = None
        self._stop_event = None
        self.started = []
        self._data_mounts = []
        #: Folder shared with the head (the stage container), where the nodes that cannot start are written, one
        #: address per line, in FAILED_FILE_NAME, so that the head does not wait for them
        self.status_dir = None
        #: Authentication token of ray for this run (see RAY_TOKEN_FILE_NAME)
        self.token = new_ray_token()

    def write_head_token(self):
        """Write the token in the status folder (readable only by the user), where the stage container reads it."""
        path = os.path.join(self.status_dir, RAY_TOKEN_FILE_NAME)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as token_file:
            token_file.write(self.token)

    def head_options(self):
        """The options of `<engine> run` for the stage container (the head) to authenticate with the token."""
        return ray_environment(f"{STATUS_DIR_IN_CONTAINER}/{RAY_TOKEN_FILE_NAME}")

    @property
    def head_ip(self):
        """The address advertised by the head."""
        return self.nodes[0].head_ip

    def _map(self, function):
        """Run function(node) for each node, at most MAX_PARALLEL_SSH at a time, returning the list of
        (node, exception or None) in the order of the nodes."""
        def call(node):
            try:
                function(node)
                return node, None
            except RuntimeError as ex:
                return node, ex

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_PARALLEL_SSH, len(self.nodes))) as pool:
            return list(pool.map(call, self.nodes))

    def prepare(self):
        """Check the nodes, send the image and copy the code. Raise RuntimeError if any node fails."""
        checked = {}

        def prepare_node(node):
            node = checked[node.node_ip] = check_node(node)
            ensure_image(node, self.local_engine, self.image)
            sync_project(node, self.project_dir)

        failures = [(n, ex) for n, ex in self._map(prepare_node) if ex is not None]
        # The nodes whose engine was to be detected now have it
        self.nodes = [checked.get(node.node_ip, node) for node in self.nodes]
        if failures:
            raise RuntimeError("\n".join(f"{node.address}: {ex}" for node, ex in failures))

    def node_resources(self, node):
        """The custom ray resources of the node, which make it run only the dataset entries of its filter (None if
        no node has a filter)."""
        if filters_json(self.nodes) is None:
            return None
        return enb.parallel_ray.group_resources(len(self.nodes), self.nodes.index(node))

    def _write_failed_file(self, text, append=False):
        """Write (or append) text to the file of the nodes that failed to start, if there is a status dir."""
        if self.status_dir:
            with open(os.path.join(self.status_dir, FAILED_FILE_NAME), "a" if append else "w") as failed_file:
                failed_file.write(text)

    def dry_run_commands(self):
        """Return the list of the commands, as text, that enb run runs on the host (and in the nodes) for each node,
        for the --dry-run option."""
        lines = []
        for node in self.nodes:
            lines.append(shlex.join(ssh_command(node, "true")))
            if not node.image:
                lines.append(f"{shlex.join([self.local_engine, 'save', self.image])} | "
                             + shlex.join(ssh_command(node, remote_command([node.engine, "load"]))))
            lines.append(shlex.join(["rsync", "-a", "--delete", "-e", "ssh -o BatchMode=yes -o ConnectTimeout=15",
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

    def start_when_head_is_up(self):
        """In a thread, wait for the head to accept connections and then start the ray node of every cluster node.
        Nodes that cannot start are reported and skipped. Call stop() when the stage ends."""
        self._stop_event = threading.Event()
        self._write_failed_file("")

        def work():
            if not wait_for_head(self.head_ip, self.ray_port, self._stop_event):
                return

            def start(node):
                present = existing_remote_paths(node, [p for p, _ in self.mounts])
                mounts = [(p, c) for p, c in self.mounts if p in present]
                for path, container_path in self.mounts:
                    if path in present:
                        continue
                    try:
                        process = mount_data(node, self.project_dir, path)
                    except RuntimeError as ex:
                        enb.logger.warn(f"enb cluster: {path} is not available in {node.address} ({ex}), so the "
                                        f"rows that read it will fail on that node.")
                        continue
                    self._data_mounts.append((node, path, process))
                    mounts.append((data_mount_dir(self.project_dir, path), container_path))
                for path, container_path in self.forced_mounts:
                    try:
                        process = mount_data(node, self.project_dir, path)
                    except RuntimeError as ex:
                        enb.logger.warn(f"enb cluster: {path} is not available in {node.address} ({ex}), so the "
                                        f"rows that read it will fail on that node.")
                        continue
                    self._data_mounts.append((node, path, process))
                    mounts.append((data_mount_dir(self.project_dir, path), container_path))
                install_node_token(node, self.project_dir, self.token)
                start_node(node, self.image, self.project_dir, self.ray_port, self.ray_port_count, mounts,
                           self.node_resources(node), self.object_store_gb)
                enb.logger.verbose(f"enb cluster: node {node.address} joined the head {self.head_ip}")

            for node, ex in self._map(start):
                if ex is None:
                    self.started.append(node)
                else:
                    enb.logger.warn(f"enb cluster: continuing without {node.address}: {ex}")
                    self._write_failed_file(node.address + "\n", append=True)

        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()

    def stop(self):
        """Stop waiting for the head, and remove the ray containers of the nodes."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        def stop_and_forget_token(node):
            remove_node_token(node, self.project_dir)
            stop_node(node, self.project_dir)

        self._map(stop_and_forget_token)
        for node, path, process in self._data_mounts:
            stop_process(process)
            unmount_data(node, self.project_dir, path)
        self._data_mounts = []
        self.started = []
