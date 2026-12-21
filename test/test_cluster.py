#!/usr/bin/env python3
"""Tests for the host-side management of multi-host ray clusters (enb/parallel/_cluster.py) and its use by `enb run`.
No ssh, sshfs or container engine is needed: the processes are replaced by a recorder.
"""
import os
import socket
import tempfile
import unittest
from unittest import mock

import enb
import enb._cli.project
import enb.parallel._cluster

CSV = """# comment
address,node_ip,engine,image,cpu_limit
head,192.0.2.1,,,
node4,192.0.2.2,,,8
other,192.0.2.3,docker,registry/x:1,
"""
#: The addresses of the computer that runs `enb run` in the tests: the row of the head of CSV
HEAD = ["192.0.2.1"]
#: Like CSV, but the head is the loopback address, which every computer has (for tests that run `enb run`)
LOOPBACK_CSV = CSV.replace("192.0.2.1", "127.0.0.1")

#: A cluster file in the former format (one row per remote node, the head not included)
FORMER_CSV = """address,node_ip,node_interface,head_ip,head_interface
node4,192.0.2.2,eno1,192.0.2.1,enp7s0
other,192.0.2.3,eth3,192.0.2.1,enp8s0
"""


def write(directory, name, text):
    path = os.path.join(directory, name)
    with open(path, "w") as output:
        output.write(text)
    return path


class TestClusterCsv(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_read(self):
        nodes = enb.parallel._cluster.read_cluster_csv(write(self.tmp.name, "c.csv", CSV), HEAD)
        self.assertEqual(2, len(nodes))
        self.assertEqual(enb.parallel._cluster.ClusterNode("node4", "192.0.2.2", "192.0.2.1", "podman", None, 8, detect_engine=True),
                         nodes[0])
        self.assertEqual("build", nodes[0].image_source)
        self.assertEqual("docker", nodes[1].engine)
        self.assertFalse(nodes[1].detect_engine)
        self.assertEqual("registry/x:1", nodes[1].image)
        self.assertIsNone(nodes[1].cpu_limit)

    def test_missing_column(self):
        with self.assertRaisesRegex(ValueError, "node_ip"):
            enb.parallel._cluster.read_cluster_csv(write(self.tmp.name, "c.csv", "address,cpu_limit\na,3\n"), HEAD)
        with self.assertRaisesRegex(ValueError, "address"):
            enb.parallel._cluster.read_cluster_csv(write(self.tmp.name, "c.csv", "node_ip,cpu_limit\n10.0.0.1,3\n"), HEAD)

    def test_former_format_is_refused_with_the_new_format_explained(self):
        for text in (FORMER_CSV, "address,node_ip,head_ip\nnode4,192.0.2.2,192.0.2.1\n",
                     "address,node_ip,node_interface\nnode4,192.0.2.2,eno1\n"):
            path = write(self.tmp.name, "c.csv", text)
            for function in (enb.parallel._cluster.read_cluster, enb.parallel._cluster.read_cluster_csv):
                with self.assertRaises(ValueError) as context:
                    function(path, HEAD)
                message = str(context.exception)
                self.assertIn("former format", message)
                self.assertIn("one row per node", message)
                self.assertIn("head", message)
                self.assertIn("address, node_ip", message)

    def test_empty_value_and_bad_address(self):
        header = "address,node_ip\nhead,192.0.2.1\n"
        with self.assertRaisesRegex(ValueError, "node_ip"):
            enb.parallel._cluster.read_cluster_csv(write(self.tmp.name, "c.csv", header + "a,\n"), HEAD)
        with self.assertRaisesRegex(ValueError, "address"):
            enb.parallel._cluster.read_cluster_csv(write(self.tmp.name, "c.csv", header + "-oProxyCommand=x,192.0.2.2\n"), HEAD)

    def test_script_options(self):
        self.assertIsNone(enb.parallel._cluster.cluster_csv_path(["--x", "1"]))
        self.assertEqual(os.path.abspath("a.csv"), enb.parallel._cluster.cluster_csv_path(["--ssh_csv", "a.csv"]))
        self.assertEqual(os.path.abspath("b.csv"), enb.parallel._cluster.cluster_csv_path(["--ssh_cluster_csv_path=b.csv"]))
        self.assertEqual(["--ssh_csv", os.path.abspath("a.csv"), "-v"],
                         enb.parallel._cluster.absolute_cluster_option(["--ssh_csv", "a.csv", "-v"]))
        self.assertEqual((12000, 100), enb.parallel._cluster.ray_ports(["--ray_port", "12000", "--ray_port_count=100"]))


ONE_CSV = """# the same file in every node
address,node_ip,cpu_limit,datasets,image,engine
node1,10.0.0.1,4,,,
node2,10.0.0.2,3,mhdc,,
node3,10.0.0.3,,,reg/x:1,docker
"""


class TestOneFileForEveryNode(unittest.TestCase):
    """One row per node, the head included: the head is the row whose node_ip is an address of this computer."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = write(self.tmp.name, "c.csv", ONE_CSV)

    def test_the_head_is_the_row_with_a_local_address(self):
        definition = enb.parallel._cluster.read_cluster(self.path, ["127.0.0.1", "10.0.0.1", "fe80::1%eth0"])
        self.assertEqual("node1", definition.head.address)
        self.assertEqual(4, definition.head.cpu_limit)
        self.assertEqual(["node2", "node3"], [n.address for n in definition.nodes])
        self.assertEqual({"10.0.0.1"}, {n.head_ip for n in definition.nodes})
        self.assertEqual(3, definition.nodes[0].cpu_limit)
        self.assertEqual("mhdc", definition.nodes[0].pattern)
        self.assertEqual(["podman", "docker"], [n.engine for n in definition.nodes])
        self.assertEqual([True, False], [n.detect_engine for n in definition.nodes])
        self.assertEqual("reg/x:1", definition.nodes[1].image)

    def test_the_same_file_from_another_node_has_another_head(self):
        definition = enb.parallel._cluster.read_cluster(self.path, ["10.0.0.2"])
        self.assertEqual("node2", definition.head.address)
        self.assertEqual(["node1", "node3"], [n.address for n in definition.nodes])
        self.assertEqual({"10.0.0.2"}, {n.head_ip for n in definition.nodes})

    def test_no_matching_row_is_refused_with_a_message(self):
        with self.assertRaisesRegex(ValueError, r"not in the cluster file.*10\.0\.0\.1.*10\.9\.9\.9"):
            enb.parallel._cluster.read_cluster(self.path, ["10.9.9.9", "127.0.0.1"])

    def test_several_matching_rows_are_refused_with_a_message(self):
        with self.assertRaisesRegex(ValueError, r"More than one row.*node1.*node2"):
            enb.parallel._cluster.read_cluster(self.path, ["10.0.0.1", "10.0.0.2"])

    def test_repeated_node_ip_and_bad_ip_are_refused(self):
        path = write(self.tmp.name, "r.csv", "address,node_ip\na,10.0.0.1\nb,10.0.0.1\n")
        with self.assertRaisesRegex(ValueError, "same node_ip"):
            enb.parallel._cluster.read_cluster(path, ["10.0.0.1"])
        path = write(self.tmp.name, "b.csv", "address,node_ip\na,10.0.0.1\nb,not-an-ip\n")
        with self.assertRaisesRegex(ValueError, "not an IP address"):
            enb.parallel._cluster.read_cluster(path, ["10.0.0.1"])

    def test_a_file_with_only_this_computer_defines_no_remote_node(self):
        path = write(self.tmp.name, "o.csv", "address,node_ip\na,10.0.0.1\n")
        with self.assertRaisesRegex(ValueError, "no remote node"):
            enb.parallel._cluster.read_cluster(path, ["10.0.0.1"])

    def test_the_dataset_filter_of_the_head_row_is_ignored(self):
        path = write(self.tmp.name, "f.csv", "address,node_ip,datasets\na,10.0.0.1,mhdc\nb,10.0.0.2,\n")
        definition = enb.parallel._cluster.read_cluster(path, ["10.0.0.1"])
        self.assertEqual(["b"], [n.address for n in definition.nodes])
        self.assertIsNone(enb.parallel._cluster.filters_json(definition.nodes))

    def test_no_warning_is_issued(self):
        with mock.patch.object(enb.logger, "warn") as warn:
            enb.parallel._cluster.read_cluster(self.path, ["10.0.0.1"])
        warn.assert_not_called()

    def test_local_addresses_come_from_the_network_interfaces(self):
        import psutil
        fake = {"lo": [mock.Mock(family=socket.AF_INET, address="127.0.0.1")],
                "eth-b": [mock.Mock(family=socket.AF_INET, address="10.0.0.1"), mock.Mock(family=-1, address="aa:bb"),
                           mock.Mock(family=socket.AF_INET6, address="fe80::1%eth-b")]}
        with mock.patch.object(psutil, "net_if_addrs", return_value=fake):
            found = enb.parallel._cluster.local_addresses()
        self.assertEqual({"127.0.0.1", "10.0.0.1", "fe80::1"}, found)

    def test_head_cpu_limit_reaches_the_stage_container(self):
        import enb
        with mock.patch.object(enb.parallel._cluster, "local_addresses", return_value={"10.0.0.1"}):
            _, extra = enb._cli.project._create_cluster(self.path, [], "podman", self.tmp.name, [], dry_run=True)
        self.assertIn(f"{enb.parallel._ray.CLUSTER_HEAD_CPUS_VARIABLE}=4", extra)
        self.assertIn(f"{enb.parallel._ray.CLUSTER_HEAD_IP_VARIABLE}=10.0.0.1", " ".join(extra))


class TestRamFloorColumn(unittest.TestCase):
    """The optional ram_floor column: the fraction of the RAM of each machine that its rows keep free."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def read(self, text):
        return enb.parallel._cluster.read_cluster(write(self.tmp.name, "c.csv", text), ["10.0.0.1"])

    def test_the_floor_of_each_row_the_head_too(self):
        definition = self.read("address,node_ip,cpu_limit,ram_floor\na,10.0.0.1,4, 0.15 \nb,10.0.0.2,,0\n"
                               "c,10.0.0.3,,\n")
        self.assertEqual(0.15, definition.head.ram_floor)
        self.assertEqual([0.0, None], [n.ram_floor for n in definition.nodes])

    def test_the_memory_limit_column_is_the_same_floor(self):
        definition = self.read("address,node_ip,memory_limit\na,10.0.0.1,85%\nb,10.0.0.2,0.9\nc,10.0.0.3,120%\n"
                               "d,10.0.0.4,off\ne,10.0.0.5,\n")
        floors = [n.ram_floor for n in [definition.head, *definition.nodes]]
        self.assertEqual([0.15, 0.1, 0.0, 0.0, None], [None if f is None else round(f, 6) for f in floors])

    def test_the_memory_limit_column_is_checked(self):
        for text, message in (("24GB", "size is not allowed"), ("lots", "Invalid memory_limit"), ("-5%", "negative")):
            with self.subTest(text), self.assertRaisesRegex(
                    ValueError, rf"Invalid memory_limit in the cluster file .*c\.csv \(row b\).*{message}"):
                self.read(f"address,node_ip,memory_limit\na,10.0.0.1,\nb,10.0.0.2,{text}\n")
        with self.assertRaisesRegex(ValueError, r"The row a of the cluster file .*both memory_limit and ram_floor"):
            self.read("address,node_ip,memory_limit,ram_floor\na,10.0.0.1,80%,0.1\nb,10.0.0.2,,\n")

    def test_without_the_column_no_machine_has_one(self):
        definition = self.read("address,node_ip\na,10.0.0.1\nb,10.0.0.2\n")
        self.assertEqual([None, None], [n.ram_floor for n in [definition.head, *definition.nodes]])
        self.assertIsNone(enb.parallel._cluster.ram_floors_json([definition.head, *definition.nodes]))

    def test_invalid_values_are_refused_with_a_message(self):
        for value in ("-0.1", "1", "1.5", "15", "15%", "nan", "inf", "much"):
            for rows in (f"a,10.0.0.1,{value}\nb,10.0.0.2,\n", f"a,10.0.0.1,\nb,10.0.0.2,{value}\n"):
                row = "a" if rows.startswith(f"a,10.0.0.1,{value}") else "b"
                with self.subTest(value=value, row=row), self.assertRaisesRegex(
                        ValueError, rf"Invalid ram_floor in the cluster file .*c\.csv \(row {row}\).*at least 0 and less "
                                    "than 1"):
                    self.read("address,node_ip,ram_floor\n" + rows)

    def stage_options(self, text):
        path = write(self.tmp.name, "s.csv", text)
        with mock.patch.object(enb.parallel._cluster, "local_addresses", return_value={"10.0.0.1"}):
            remote_cluster, extra = enb._cli.project._create_cluster(path, [], "podman", self.tmp.name, [],
                                                                     dry_run=True)
        return remote_cluster, extra

    def test_the_floors_of_the_head_and_of_the_nodes_reach_the_stage_container(self):
        remote_cluster, extra = self.stage_options("address,node_ip,ram_floor\na,10.0.0.1,0.2\nb,10.0.0.2,0.05\n"
                                                   "c,10.0.0.3,\n")
        self.assertEqual(["b", "c"], [n.address for n in remote_cluster.nodes])  # the head is not started by ssh
        value = next(a for a in extra if a.startswith(enb.parallel._ray.CLUSTER_RAM_FLOORS_VARIABLE + "="))
        self.assertEqual("-e", extra[extra.index(value) - 1])
        with mock.patch.dict(os.environ, [value.split("=", 1)]):
            self.assertEqual({"10.0.0.1": 0.2, "10.0.0.2": 0.05}, enb.parallel._ray.cluster_ram_floors())

    def test_nothing_is_added_without_floors(self):
        _, extra = self.stage_options("address,node_ip,ram_floor\na,10.0.0.1,\nb,10.0.0.2,\n")
        self.assertNotIn(enb.parallel._ray.CLUSTER_RAM_FLOORS_VARIABLE, " ".join(extra))
        with mock.patch.dict(os.environ):
            os.environ.pop(enb.parallel._ray.CLUSTER_RAM_FLOORS_VARIABLE, None)
            self.assertEqual({}, enb.parallel._ray.cluster_ram_floors())


class TestEngineDetection(unittest.TestCase):
    def setUp(self):
        self.recorder = Recorder()
        patcher = mock.patch.object(enb.parallel._cluster, "run", self.recorder)
        patcher.start()
        self.addCleanup(patcher.stop)

    def check(self, node, failing):
        original = self.recorder.__call__

        def run(command, *args, **kwargs):
            if any(f"{engine} --version" in " ".join(command) for engine in failing):
                return 127, "not found"
            return original(command, *args, **kwargs)
        with mock.patch.object(enb.parallel._cluster, "run", run):
            return enb.parallel._cluster.check_node(node)

    def test_podman_is_the_default(self):
        node = enb.parallel._cluster.ClusterNode("node4", "10.0.0.2", "10.0.0.1", detect_engine=True, image_source="send")
        self.assertEqual("podman", self.check(node, failing=[]).engine)

    def test_docker_when_there_is_no_podman(self):
        node = enb.parallel._cluster.ClusterNode("node4", "10.0.0.2", "10.0.0.1", detect_engine=True, image_source="send")
        checked = self.check(node, failing=["podman"])
        self.assertEqual(("docker", False), (checked.engine, checked.detect_engine))

    def test_neither_is_an_error_and_a_given_engine_is_not_replaced(self):
        node = enb.parallel._cluster.ClusterNode("node4", "10.0.0.2", "10.0.0.1", detect_engine=True, image_source="send")
        with self.assertRaisesRegex(RuntimeError, "Neither podman nor docker"):
            self.check(node, failing=["podman", "docker"])
        node = enb.parallel._cluster.ClusterNode("node4", "10.0.0.2", "10.0.0.1", engine="docker", image_source="send")
        with self.assertRaisesRegex(RuntimeError, "docker cannot be run"):
            self.check(node, failing=["docker"])


class TestPortsAndFirewall(unittest.TestCase):
    NODES = [enb.parallel._cluster.ClusterNode("node4", "192.0.2.2", "192.0.2.1", image_source="send")]

    def test_reserved_ports(self):
        enb.parallel._cluster.check_ray_ports(11000, 1000)
        for port, count in ((4000, 1000), (4665, 10), (11000, 3), (70000, 10)):
            with self.assertRaises(ValueError):
                enb.parallel._cluster.check_ray_ports(port, count)

    def test_ufw_rules_name_the_peer(self):
        rules = enb.parallel._cluster.ufw_rules(self.NODES, 11000, 1000)
        self.assertEqual([
            ("head", "sudo ufw allow from 192.0.2.2 to any port 11000:11999 proto tcp comment 'enb-ray'"),
            ("node4", "sudo ufw allow from 192.0.2.1 to any port 11000:11999 proto tcp comment 'enb-ray'")], rules)
        self.assertNotIn("michelle", " ".join(c for _, c in rules).lower())


class Recorder:
    """Replacement of enb.parallel._cluster.run: records the commands and answers them."""

    def __init__(self, local_id="sha256:abc", remote_id="sha256:old"):
        self.calls = []
        self.stdin_texts = []
        self.local_id, self.remote_id = local_id, remote_id

    def __call__(self, command, input_pipe_from=None, input_text=None):
        self.calls.append((list(command), input_pipe_from))
        if input_text is not None:
            self.stdin_texts.append(input_text)
        text = " ".join(command)
        if command[0] == "ssh" and "image inspect" in text:
            return 0, self.remote_id + "\n"
        if command[:3] == ["podman", "image", "inspect"]:
            return 0, self.local_id + "\n"
        if command[0] == "ssh" and "ps -q" in text:
            return 0, "abcdef\n"
        if command[0] == "ssh" and "test -e" in text:
            return 0, "/data\n"
        return 0, ""

    def texts(self):
        return [" ".join(c) for c, _ in self.calls]


def join(remote_cluster):
    """The first step of every node of a stage (one attempt to join it), as if the head were up."""
    with mock.patch.object(enb.parallel._cluster, "wait_for_head", return_value=True), \
            mock.patch.object(enb.parallel._cluster, "mount_project"):
        links = remote_cluster.create_links()
        for link in links:
            link.step()
    return links


class TestCluster(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = os.path.join(self.tmp.name, "my proj")
        os.makedirs(self.project)
        self.node = enb.parallel._cluster.ClusterNode("node4", "192.0.2.2", "192.0.2.1", cpu_limit=4, image_source="send")
        self.recorder = Recorder()
        patcher = mock.patch.object(enb.parallel._cluster, "run", self.recorder)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(enb.parallel._cluster.time, "sleep", lambda *_: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, node=None, mounts=()):
        return enb.parallel._cluster.Cluster([node or self.node], "podman", "enb-run-p", self.project, 11000, 1000, mounts)

    def test_ssh_only_gets_the_address(self):
        command = enb.parallel._cluster.ssh_command(self.node, "true")
        self.assertEqual(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=15",
                          "-o", "ServerAliveCountMax=3", "node4", "true"], command)

    def test_joining_sends_the_image_and_mounts_the_project(self):
        join(self.make())
        texts = self.recorder.texts()
        self.assertTrue(any(t.endswith("node4 true") for t in texts))
        load = [(c, p) for c, p in self.recorder.calls if c[-1] == "podman load"]
        self.assertEqual(1, len(load))
        self.assertEqual(["podman", "save", "enb-run-p"], load[0][1])
        started = [t for t in texts if "run -d" in t][0]
        self.assertIn('-v "$HOME"/\'.config/enb/mounts/-', started)
        self.assertIn("-my proj':/work", started)
        self.assertIn("-e PYTHONDONTWRITEBYTECODE=1", started)
        self.assertFalse(any(t.startswith("rsync") for t in texts))

    def test_replaced_image_of_the_node_is_removed(self):
        join(self.make())
        removed = [t for t in self.recorder.texts() if t.endswith("podman rmi sha256:old")]
        self.assertEqual(1, len(removed))

    def test_an_image_the_node_has_is_not_sent(self):
        self.recorder.remote_id = self.recorder.local_id
        join(self.make())
        self.assertFalse(any(c[-1] == "podman load" for c, _ in self.recorder.calls))

    def test_no_image_is_sent_if_the_node_has_its_own(self):
        node = enb.parallel._cluster.ClusterNode("node4", "192.0.2.2", "192.0.2.1", image="reg/x:1")
        join(self.make(node))
        self.assertFalse(any(c[-1] == "podman load" for c, _ in self.recorder.calls))

    def test_refused_ssh_is_an_error_of_the_node_and_nothing_is_raised(self):
        def failing(command, input_pipe_from=None):
            return 255, "user@node4: Permission denied (publickey)."
        with mock.patch.object(enb.parallel._cluster, "run", failing):
            link, = join(self.make())
        self.assertEqual(("error", "Permission denied (publickey)."), (link.state, link.error))

    def test_start_command(self):
        command = enb.parallel._cluster.node_start_command(self.node, "enb-run-p", self.project, 11000, 1000,
                                             [("/data", "/data")])
        for expected in ("podman run -d --rm --name enb-ray-", "--network=host",
                         '-v "$HOME"/', ":/work", "-v /data:/data", "enb-run-p ray start --block",
                         "--address=192.0.2.1:11000", "--node-ip-address=192.0.2.2", "--num-cpus=4",
                         "--max-worker-port=11999"):
            self.assertIn(expected, command)
        self.assertNotIn("sudo", command)
        self.assertNotIn("--userns", command)
        self.assertIn("--oom-score-adj=1000", command)
        # ray does not kill rows while there is swap, unless swap is not to be used
        self.assertIn("-e RAY_memory_monitor_refresh_ms=0", command)
        with mock.patch.object(enb.parallel._cluster.enb.config, "options", mock.Mock(disable_swap=True)):
            self.assertNotIn("RAY_memory_monitor",
                             enb.parallel._cluster.node_start_command(self.node, "enb-run-p", self.project, 11000, 1000))

    def test_ray_variables_of_the_head_environment_reach_the_nodes(self):
        env = {"RAY_local_fs_capacity_threshold": "0.99", "RAY_AUTH_TOKEN": "secret", "OTHER_VAR": "1"}
        with mock.patch.dict(os.environ, env):
            command = enb.parallel._cluster.node_start_command(self.node, "enb-run-p", self.project, 11000, 1000)
        self.assertIn("-e RAY_local_fs_capacity_threshold=0.99", command)
        self.assertNotIn("secret", command)
        self.assertNotIn("OTHER_VAR", command)

    def test_ray_token_reaches_the_head_and_the_nodes_without_being_in_a_command_line(self):
        remote_cluster = self.make()
        self.assertRegex(remote_cluster.token, "^[0-9a-f]{64}$")
        self.assertNotEqual(remote_cluster.token, self.make().token)
        # The head reads it from a file of the status folder, readable by the user only
        remote_cluster.status_dir = self.tmp.name
        remote_cluster.write_head_token()
        token_file = os.path.join(self.tmp.name, enb.parallel._cluster.RAY_TOKEN_FILE_NAME)
        with open(token_file) as token_text:
            self.assertEqual(remote_cluster.token, token_text.read())
        if os.name != "nt":  # Windows has no permission bits
            self.assertEqual(0o600, os.stat(token_file).st_mode & 0o777)
        options = " ".join(remote_cluster.head_options())
        for expected in ("RAY_AUTH_MODE=token", f"RAY_AUTH_TOKEN_PATH={enb.parallel._cluster.STATUS_DIR_IN_CONTAINER}/"
                         + enb.parallel._cluster.RAY_TOKEN_FILE_NAME, "RAY_USAGE_STATS_ENABLED=0", "RAY_USAGE_STATS_PROMPT_ENABLED=0"):
            self.assertIn(expected, options)
        # The node gets it by standard input before its container starts, and the file is removed at the end
        join(remote_cluster)
        self.assertEqual([remote_cluster.token], self.recorder.stdin_texts)
        texts = self.recorder.texts()
        install = [i for i, t in enumerate(texts) if "umask 077" in t and "cat >" in t]
        started = [i for i, t in enumerate(texts) if "run -d" in t]
        self.assertEqual(1, len(install))
        self.assertLess(install[0], started[0])
        self.assertIn(f":{enb.parallel._cluster.RAY_TOKEN_IN_NODE_CONTAINER}:ro", texts[started[0]])
        self.assertIn(f"RAY_AUTH_TOKEN_PATH={enb.parallel._cluster.RAY_TOKEN_IN_NODE_CONTAINER}", texts[started[0]])
        self.assertTrue(all(remote_cluster.token not in t for t in texts))
        self.assertTrue(all(remote_cluster.token not in line for line in remote_cluster.dry_run_commands()))
        remote_cluster.stop()
        removal = [t for t in self.recorder.texts() if "rm -f" in t and enb.parallel._cluster.RAY_TOKEN_NODE_DIR in t]
        self.assertEqual(1, len(removal))

    def test_start_and_stop(self):
        remote_cluster = self.make(mounts=[("/data", "/data")])
        link, = join(remote_cluster)
        self.assertEqual(("joined", None), (link.state, link.error))
        started = [t for t in self.recorder.texts() if "run -d" in t]
        self.assertEqual(1, len(started))
        self.assertIn("-v /data:/data", started[0])
        remote_cluster.stop()
        texts = self.recorder.texts()
        self.assertTrue(any(t.endswith("rm -f " + enb.parallel._cluster.container_name(self.project))
                            for t in texts[-3:]), texts[-3:])
        self.assertTrue(any("fusermount3 -uz" in t for t in texts[-3:]), texts[-3:])
        self.assertFalse(link.dirty)


class TestClusterFromIni(unittest.TestCase):
    def test_dry_run_with_the_csv_set_in_enb_ini(self):
        import re
        import subprocess
        import sys
        enb_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory() as tmp:
            write(tmp, "s0_a.py", "")
            write(tmp, "cluster.csv", LOOPBACK_CSV)
            write(tmp, "enb.ini", "[enb.config.options]\nssh_cluster_csv_path = cluster.csv\n")
            env = dict(os.environ, XDG_CONFIG_HOME=os.path.join(tmp, "config"), XDG_CACHE_HOME=os.path.join(tmp, "cache"),
                       PYTHONPATH=enb_root + os.pathsep + os.environ.get("PYTHONPATH", ""))
            result = subprocess.run([sys.executable, "-m", "enb", "run", "--dry-run"], cwd=tmp, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
        self.assertEqual(0, result.returncode, result.stdout)
        output = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout).replace("\n", "").replace("'", "")
        for expected in ("--network=host", "ENB_CLUSTER_HEAD_IP=127.0.0.1", "node4 true", "ray start --block",
                         "port 11000:11999 proto tcp"):
            self.assertIn(re.sub(r"\s+", "", expected), re.sub(r"\s+", "", output))


class TestRealEntryPoint(unittest.TestCase):
    def test_enb_command_reads_the_ini_of_the_working_dir(self):
        """Through a script named `enb` in another folder (as the one pip installs in the bin/ of an environment),
        not only through `python -m enb`."""
        import re
        import subprocess
        import sys
        enb_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = os.path.join(tmp, "bin")
            project_dir = os.path.join(tmp, "proj")
            os.makedirs(bin_dir)
            os.makedirs(project_dir)
            script = write(bin_dir, "enb", f"#!{sys.executable}\nimport sys\nfrom enb.__main__ import main\n"
                                           "if __name__ == '__main__':\n    main()\n")
            os.chmod(script, 0o755)
            write(project_dir, "s0_a.py", "")
            write(project_dir, "cluster.csv", LOOPBACK_CSV)
            write(project_dir, "enb.ini", "[enb.config.options]\nssh_cluster_csv_path = cluster.csv\n")
            env = dict(os.environ, XDG_CONFIG_HOME=os.path.join(tmp, "config"), XDG_CACHE_HOME=os.path.join(tmp, "cache"),
                       PYTHONPATH=enb_root + os.pathsep + os.environ.get("PYTHONPATH", ""))
            result = subprocess.run([script, "run", "--dry-run"], cwd=project_dir, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
        self.assertEqual(0, result.returncode, result.stdout)
        output = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout).replace("\n", "").replace("'", "")
        self.assertIn("node4true", re.sub(r"\s+", "", output))
        self.assertIn("ENB_CLUSTER_HEAD_IP=127.0.0.1", re.sub(r"\s+", "", output))


class TestNodeFilter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def read(self, text):
        header = "address,node_ip,datasets\nhead,10.0.0.1,\n"
        return enb.parallel._cluster.read_cluster_csv(write(self.tmp.name, "c.csv", header + text), ["10.0.0.1"])

    def test_default_and_star_match_everything(self):
        import enb
        nodes = self.read("a,10.0.0.2,\nb,10.0.0.3,*\n")
        self.assertEqual([".*", ".*"], [n.pattern for n in nodes])
        self.assertIsNone(enb.parallel._cluster.filters_json(nodes))
        self.assertEqual([], enb.parallel._cluster.filter_summary(nodes))
        self.assertTrue(enb.parallel._ray.path_matches("raw/c1/x/a.raw", ".*"))
        # without the datasets column at all
        nodes = enb.parallel._cluster.read_cluster_csv(write(self.tmp.name, "d.csv", CSV), HEAD)
        self.assertEqual(".*", nodes[0].pattern)

    def test_regular_expression_with_alternatives_and_commas(self):
        import enb
        nodes = self.read('a,10.0.0.2,"mhdc|aviris_moffett|x{1,3}y"\n')
        self.assertEqual("mhdc|aviris_moffett|x{1,3}y", nodes[0].pattern)
        for path, expected in (("raw/cohort3/mhdc/s.raw", True), ("mask-fire/cohort3/mhdc/s.raw", True),
                               ("raw/cohort1/aviris_moffett/z.raw", True), ("raw/cohort2/landsat8/z.raw", False),
                               ("raw/c/xxy/z.raw", True)):
            self.assertEqual(expected, enb.parallel._ray.path_matches(path, nodes[0].pattern), path)

    def test_invalid_regular_expression_is_an_error_at_startup(self):
        with self.assertRaisesRegex(ValueError, "Invalid regular expression"):
            self.read("a,10.0.0.2,(unclosed\n")

    def test_summary_json_and_resources(self):
        import enb
        nodes = self.read("a,10.0.0.2,mhdc\nb,10.0.0.3,\n")
        self.assertEqual([dict(node_ip="10.0.0.2", pattern="mhdc"), dict(node_ip="10.0.0.3", pattern=".*")],
                         __import__("json").loads(enb.parallel._cluster.filters_json(nodes)))
        summary = " ".join(enb.parallel._cluster.filter_summary(nodes))
        self.assertIn("a runs only dataset entries matching mhdc", summary)
        self.assertIn("b runs every dataset entry", summary)
        self.assertEqual({"enb_grp_0", "enb_grp_1", "enb_grp_2", "enb_grp_3"}, set(enb.parallel._ray.group_resources(2)))
        self.assertEqual({"enb_grp_1", "enb_grp_3"}, set(enb.parallel._ray.group_resources(2, 0)))
        self.assertEqual({"enb_grp_2", "enb_grp_3"}, set(enb.parallel._ray.group_resources(2, 1)))
        with self.assertRaises(ValueError):
            enb.parallel._ray.group_resources(enb.parallel._ray.MAX_FILTERED_NODES + 1)

    def test_rows_ask_for_the_nodes_that_may_run_them(self):
        import json
        import enb
        from unittest import mock
        filters = json.dumps([dict(node_ip="10.0.0.2", pattern="mhdc"), dict(node_ip="10.0.0.3", pattern="hypso")])
        base = os.path.abspath(enb.parallel._ray.options.base_dataset_dir)
        with mock.patch.dict(os.environ, {enb.parallel._ray.CLUSTER_FILTERS_VARIABLE: filters}):
            demand = enb.parallel._ray.GROUP_RESOURCE_DEMAND
            self.assertEqual({"enb_grp_1": demand}, enb.parallel._ray.row_resources(base + "/raw/c3/mhdc/a.raw"))
            self.assertEqual({"enb_grp_2": demand}, enb.parallel._ray.row_resources((base + "/raw/c1/hypso1/a.raw", "t")))
            self.assertEqual({"enb_grp_0": demand}, enb.parallel._ray.row_resources(base + "/raw/c1/other/a.raw"))
            # both nodes may run it: no restriction
            self.assertIsNone(enb.parallel._ray.row_resources(base + "/raw/c1/mhdc_hypso/a.raw"))
            self.assertIsNone(enb.parallel._ray.row_resources(7))
        with mock.patch.dict(os.environ):
            os.environ.pop(enb.parallel._ray.CLUSTER_FILTERS_VARIABLE, None)
            self.assertIsNone(enb.parallel._ray.row_resources(base + "/raw/c3/mhdc/a.raw"))

    def test_nodes_get_their_resources_in_the_start_command(self):
        import json
        nodes = self.read("a,10.0.0.2,mhdc\nb,10.0.0.3,\n")
        remote_cluster = enb.parallel._cluster.Cluster(nodes, "podman", "img", self.tmp.name, 11000, 1000)
        resources = remote_cluster.node_resources(nodes[0])
        self.assertEqual({"enb_grp_1", "enb_grp_3"}, set(resources))
        command = enb.parallel._cluster.node_start_command(nodes[0], "img", self.tmp.name, 11000, 1000, resources=resources)
        self.assertIn("--resources=", command)
        self.assertIn("enb_grp_1", command)
        unfiltered = self.read("a,10.0.0.2,\n")
        self.assertIsNone(enb.parallel._cluster.Cluster(unfiltered, "podman", "img", self.tmp.name, 11000, 1000)
                          .node_resources(unfiltered[0]))
        head = enb.parallel._ray.head_start_command(11000, 1000, "10.0.0.1", resources=enb.parallel._ray.group_resources(2))
        self.assertIn("--resources '{", head)
        self.assertEqual({"enb_grp_0", "enb_grp_1", "enb_grp_2", "enb_grp_3"},
                         set(json.loads(head.split("--resources ")[1].strip("'"))))


class TestSpreadAndSharedPuts(unittest.TestCase):
    def test_head_spreads_tasks_over_the_nodes(self):
        import enb
        command = enb.parallel._ray.head_start_command(11000, 1000, "192.0.2.1", spread=True)
        self.assertTrue(command.startswith("RAY_scheduler_spread_threshold=0 ray start --head"), command)
        self.assertFalse(enb.parallel._ray.head_start_command(11000, 1000).startswith("RAY_"))

    def test_shared_objects_are_put_once_until_cleared(self):
        import enb
        from unittest import mock
        fake_ray = mock.Mock()
        fake_ray.put.side_effect = lambda value: ("ref", id(value))
        with mock.patch.object(enb.parallel._ray, "ray", fake_ray, create=True):
            enb.parallel._ray.clear_shared_puts()
            table, other = object(), object()
            first = enb.parallel._ray._put_shared("table", table)
            self.assertEqual(first, enb.parallel._ray._put_shared("table", table))
            self.assertEqual(1, fake_ray.put.call_count)
            self.assertNotEqual(first, enb.parallel._ray._put_shared("table", other))
            self.assertEqual(2, fake_ray.put.call_count)
            # equal options are shared, different ones are not
            enb.parallel._ray._put_shared("__options__", {"a": 1})
            enb.parallel._ray._put_shared("__options__", {"a": 1})
            self.assertEqual(3, fake_ray.put.call_count)
            enb.parallel._ray._put_shared("__options__", {"a": 2})
            self.assertEqual(4, fake_ray.put.call_count)
            enb.parallel._ray.clear_shared_puts()
            enb.parallel._ray._put_shared("table", other)
            self.assertEqual(5, fake_ray.put.call_count)
        enb.parallel._ray.clear_shared_puts()


class TestCanonicalPathOnNodes(unittest.TestCase):
    def test_same_key_on_the_head_and_on_nodes_started_by_enb_run(self):
        import enb
        import enb
        from unittest import mock
        with mock.patch.dict(os.environ, {enb.parallel._ray.CLUSTER_HEAD_IP_VARIABLE: "192.0.2.1"}), \
                mock.patch.object(enb.parallel._ray, "is_remote_node", return_value=True):
            self.assertEqual("datasets/raw/c3/mhdc/a.raw",
                             enb.tables.get_canonical_path("/work/datasets/raw/c3/mhdc/a.raw"))


class TestHeadCpus(unittest.TestCase):
    def test_head_command_accepts_zero_cpus(self):
        import enb
        self.assertIn("--num-cpus 0", enb.parallel._ray.head_start_command(11000, 1000, "192.0.2.1", 0))
        self.assertNotIn("--num-cpus", enb.parallel._ray.head_start_command(11000, 1000, "192.0.2.1", None))
        self.assertIn("--num-cpus 3", enb.parallel._ray.head_start_command(11000, 1000, "192.0.2.1", 3))

    def test_option(self):
        options = enb.config.options
        previous = options.ray_head_cpus
        self.addCleanup(setattr, options, "ray_head_cpus", previous)
        options.ray_head_cpus = 0
        self.assertEqual(0, options.ray_head_cpus)
        options.ray_head_cpus = None
        self.assertIsNone(options.ray_head_cpus)
        with self.assertRaises(ValueError):
            options.ray_head_cpus = -1

    def test_rows_no_node_can_run_are_refused_when_the_head_has_no_cpus(self):
        import json
        import enb
        from unittest import mock
        options = enb.config.options
        previous = options.ray_head_cpus
        self.addCleanup(setattr, options, "ray_head_cpus", previous)
        filters = json.dumps([dict(node_ip="10.0.0.2", pattern="mhdc")])
        base = os.path.abspath(options.base_dataset_dir)
        with mock.patch.dict(os.environ, {enb.parallel._ray.CLUSTER_FILTERS_VARIABLE: filters}):
            options.ray_head_cpus = 0
            with self.assertRaisesRegex(RuntimeError, "No node of the cluster can run"):
                enb.parallel._ray.row_resources(base + "/raw/c1/other/a.raw")
            self.assertIsNone(enb.parallel._ray.row_resources(base + "/raw/c3/mhdc/a.raw"))
            options.ray_head_cpus = None
            self.assertEqual({"enb_grp_0": enb.parallel._ray.GROUP_RESOURCE_DEMAND},
                             enb.parallel._ray.row_resources(base + "/raw/c1/other/a.raw"))


class TestDisableCluster(unittest.TestCase):
    def test_none_disables_the_cluster_silently(self):
        options = enb.config.options
        previous = options.ssh_cluster_csv_path
        self.addCleanup(setattr, options, "ssh_cluster_csv_path", previous)
        with tempfile.TemporaryDirectory() as tmp:
            path = write(tmp, "c.csv", CSV)
            options.ssh_cluster_csv_path = path
            self.assertEqual(path, options.ssh_cluster_csv_path)
            options.ssh_cluster_csv_path = None
            self.assertIsNone(options.ssh_cluster_csv_path)


class TestRunTokenOptions(unittest.TestCase):
    def test_stage_container_gets_the_token_file_and_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "cluster.csv")
            with open(csv_path, "w") as csv_file:
                csv_file.write("address,node_ip\nhead,192.0.2.1\nnode4,192.0.2.2\n")
            with mock.patch.object(enb.parallel._cluster, "local_addresses", return_value=set(HEAD)), \
                    mock.patch.object(enb, "user_config_dir", os.path.join(tmp, "config")):
                remote_cluster, extra_args = enb._cli.project._create_cluster(csv_path, [], "podman", tmp, [], dry_run=False)
                model_dir = os.path.join(enb._cli.project.project_run_dir(tmp), enb._cli.project.RAM_MODEL_DIR_NAME)
            try:
                self.assertTrue(os.path.isdir(model_dir))  # kept with the container definition, which `enb clean` removes
                self.assertIn(f"{model_dir}:{enb.tables._ram_cache.DIR_IN_CONTAINER}", " ".join(extra_args))
                self.assertIn(f"{enb.tables._ram_cache.RAM_MODEL_DIR_VARIABLE}={enb.tables._ram_cache.DIR_IN_CONTAINER}",
                              " ".join(extra_args))
                token_file = os.path.join(remote_cluster.status_dir, enb.parallel._cluster.RAY_TOKEN_FILE_NAME)
                with open(token_file) as token_text:
                    self.assertEqual(remote_cluster.token, token_text.read())
                text = " ".join(extra_args)
                self.assertIn("RAY_AUTH_MODE=token", text)
                self.assertIn(f"RAY_AUTH_TOKEN_PATH={enb.parallel._cluster.STATUS_DIR_IN_CONTAINER}/{enb.parallel._cluster.RAY_TOKEN_FILE_NAME}", text)
                self.assertIn(f"{remote_cluster.status_dir}:{enb.parallel._cluster.STATUS_DIR_IN_CONTAINER}", text)
                self.assertNotIn(remote_cluster.token, text)
            finally:
                import shutil
                shutil.rmtree(remote_cluster.status_dir, ignore_errors=True)


class TestRayDisk(unittest.TestCase):
    def test_commands_have_the_temp_dir_and_the_object_store_size(self):
        import enb
        command = enb.parallel._ray.head_start_command(11000, 1000, "192.0.2.1", temp_dir="/big disk/ray", object_store_gb=2)
        self.assertIn("--temp-dir '/big disk/ray'", command)
        self.assertIn(f"--object-store-memory {2 * 2 ** 30}", command)
        for absent in ("--temp-dir", "--object-store-memory"):
            self.assertNotIn(absent, enb.parallel._ray.head_start_command(11000, 1000))
        node = enb.parallel._cluster.ClusterNode("node4", "192.0.2.2", "192.0.2.1", image_source="send")
        self.assertIn(f"--object-store-memory={4 * 2 ** 30}",
                      enb.parallel._cluster.node_start_command(node, "img", "/p", 11000, 1000, object_store_gb=4))
        self.assertNotIn("--object-store-memory", enb.parallel._cluster.node_start_command(node, "img", "/p", 11000, 1000))

    def test_only_dead_old_sessions_are_removed(self):
        import time
        import enb
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            old = time.time() - 2 * enb.parallel._ray.STALE_SESSION_SECONDS
            names = ["session_dead_old", "session_alive_old", "session_latest_target", "session_dead_young"]
            for name in names:
                os.makedirs(os.path.join(tmp, name, "ray_spilled_objects"))
                write(os.path.join(tmp, name), "x", "x")
            for name in names[:3]:
                os.utime(os.path.join(tmp, name), (old, old))
            os.symlink(os.path.join(tmp, "session_latest_target"), os.path.join(tmp, "session_latest"))
            os.makedirs(os.path.join(tmp, "other_folder"))
            alive = mock.Mock()
            alive.info = {"cmdline": ["raylet", "--session_dir=" + os.path.join(tmp, "session_alive_old")]}
            with mock.patch.object(enb.parallel._ray.psutil, "process_iter", return_value=[alive]):
                self.assertEqual(1, enb.parallel._ray.clean_stale_sessions(tmp))
            self.assertEqual({"session_alive_old", "session_latest_target", "session_dead_young", "session_latest",
                              "other_folder"}, set(os.listdir(tmp)))
            self.assertEqual(0, enb.parallel._ray.clean_stale_sessions(os.path.join(tmp, "missing")))

    def test_one_warning_only_when_space_is_low(self):
        import collections
        import enb
        from unittest import mock
        usage = collections.namedtuple("usage", "total used free")
        gb = 2 ** 30
        with mock.patch.object(enb.parallel._ray.logger, "warn") as warn:
            with mock.patch.object(enb.parallel._ray.shutil, "disk_usage", return_value=usage(1000 * gb, 500 * gb, 500 * gb)):
                self.assertFalse(enb.parallel._ray.warn_if_low_space("/tmp"))
            self.assertEqual(0, warn.call_count)
            with mock.patch.object(enb.parallel._ray.shutil, "disk_usage", return_value=usage(3665 * gb, 3664 * gb, 0.87 * gb)):
                self.assertTrue(enb.parallel._ray.warn_if_low_space("/tmp"))
            self.assertEqual(1, warn.call_count)
            self.assertIn("0.9 GB free", warn.call_args[0][0])


class TestHeadCommand(unittest.TestCase):
    def test_options_of_the_current_ray_command_line(self):
        import enb
        command = enb.parallel._ray.head_start_command(11000, 1000, "192.0.2.1", 8)
        self.assertEqual("ray start --head --include-dashboard false --node-ip-address 192.0.2.1 --port 11000 "
                         "--node-manager-port 11002 --object-manager-port 11003 --min-worker-port 11005 "
                         "--max-worker-port 11999 --num-cpus 8", command)
        for removed in ("gcs-server-port", "redis-password", "ray-client-server-port"):
            self.assertNotIn(removed, command)
        self.assertNotIn("--node-ip-address", enb.parallel._ray.head_start_command(11000, 1000))
        self.assertNotIn("--num-cpus", enb.parallel._ray.head_start_command(11000, 1000))


class TestWaitForNodes(unittest.TestCase):
    def test_wait_until_joined_or_failed_or_timeout(self):
        import enb
        clock = [0]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds

        joined_counts = iter([0, 0, 1, 2])
        self.assertEqual((2, 0), enb.parallel._ray.wait_until_nodes_joined(
            lambda: next(joined_counts), lambda: 0, 2, 100, 2, sleep, lambda: clock[0]))
        self.assertEqual(3, len(sleeps))
        clock[0] = 0
        self.assertEqual((1, 1), enb.parallel._ray.wait_until_nodes_joined(
            lambda: 1, lambda: 1, 2, 100, 2, sleep, lambda: clock[0]))
        clock[0] = 0
        self.assertEqual((0, 0), enb.parallel._ray.wait_until_nodes_joined(
            lambda: 0, lambda: 0, 1, 10, 2, sleep, lambda: clock[0]))
        self.assertGreaterEqual(clock[0], 10)


class TestManagedHead(unittest.TestCase):
    def test_project_path_in_the_nodes(self):
        import enb
        with mock.patch.dict(os.environ, {enb.parallel._ray.CLUSTER_HEAD_IP_VARIABLE: "192.0.2.1"}):
            self.assertEqual("192.0.2.1", enb.parallel._ray.managed_head_ip())
            self.assertEqual("/work", enb.parallel.remote_project_path())
        with mock.patch.dict(os.environ):
            os.environ.pop(enb.parallel._ray.CLUSTER_HEAD_IP_VARIABLE, None)
            self.assertIsNone(enb.parallel._ray.managed_head_ip())


class TestNotStartedByEnbRun(unittest.TestCase):
    """A script that selects a cluster CSV but was not started by `enb run` fails with instructions."""

    def run_script(self, args, ini=None, managed=False):
        import subprocess
        import sys
        enb_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory() as tmp:
            write(tmp, "cluster.csv", LOOPBACK_CSV)
            script = write(tmp, "script.py", "import enb\nprint('SCRIPT-RAN')\n")
            if ini:
                write(tmp, "enb.ini", ini)
            env = dict(os.environ, XDG_CONFIG_HOME=os.path.join(tmp, "config"),
                       XDG_CACHE_HOME=os.path.join(tmp, "cache"),
                       PYTHONPATH=enb_root + os.pathsep + os.environ.get("PYTHONPATH", ""))
            env.pop("ENB_CLUSTER_HEAD_IP", None)
            result = subprocess.run([sys.executable, script, *args], cwd=tmp, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, check=False)
        return result

    def test_option_in_the_command_line_fails_at_startup(self):
        result = self.run_script(["--ssh_csv", "cluster.csv"])
        self.assertNotEqual(0, result.returncode)
        self.assertNotIn("SCRIPT-RAN", result.stdout)
        self.assertIn("enb run", " ".join(result.stdout.split()))
        self.assertIn("--ssh_csv", result.stdout)

    def test_option_in_an_ini_file_fails_at_startup(self):
        result = self.run_script([], ini="[enb.config.options]\nssh_cluster_csv_path = cluster.csv\n")
        self.assertNotEqual(0, result.returncode)
        self.assertNotIn("SCRIPT-RAN", result.stdout)
        self.assertIn("enb run", " ".join(result.stdout.split()))

    def test_no_cluster_selected_runs_normally(self):
        result = self.run_script([])
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertIn("SCRIPT-RAN", result.stdout)

    def test_ray_is_enabled_only_in_a_script_started_by_enb_run(self):
        import enb
        options = enb.config.options
        previous = options.ssh_cluster_csv_path
        self.addCleanup(setattr, options, "ssh_cluster_csv_path", previous)
        with tempfile.TemporaryDirectory() as tmp:
            options.ssh_cluster_csv_path = write(tmp, "c.csv", CSV)
            with mock.patch.dict(os.environ):
                os.environ.pop(enb.parallel._ray.CLUSTER_HEAD_IP_VARIABLE, None)
                with mock.patch.object(enb, "is_enb_cli", False):
                    with self.assertRaisesRegex(RuntimeError, "enb run"):
                        enb.parallel.is_ray_enabled()
                # the enb command itself (`enb run` on the host) never runs ray
                with mock.patch.object(enb, "is_enb_cli", True):
                    self.assertFalse(enb.parallel.is_ray_enabled())
                options.ssh_cluster_csv_path = None
                self.assertFalse(enb.parallel.is_ray_enabled())


class TestRunWithCluster(unittest.TestCase):
    def test_dry_run_shows_every_step(self):
        import re
        import subprocess
        import sys
        enb_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory() as tmp:
            project_dir = os.path.join(tmp, "proj")
            os.makedirs(project_dir)
            write(project_dir, "s0_a.py", "")
            csv_path = write(tmp, "c.csv", LOOPBACK_CSV)
            env = dict(os.environ, XDG_CONFIG_HOME=os.path.join(tmp, "config"), XDG_CACHE_HOME=os.path.join(tmp, "cache"),
                       PYTHONPATH=enb_root + os.pathsep + os.environ.get("PYTHONPATH", ""))
            result = subprocess.run([sys.executable, "-m", "enb", "run", "--dry-run", "0", "--ssh_csv", csv_path],
                                    cwd=project_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, check=False)
        self.assertEqual(0, result.returncode, result.stdout)
        output = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout).replace("\n", "").replace("'", "")
        for expected in ("--network=host", "ENB_CLUSTER_HEAD_IP=127.0.0.1", csv_path + ":ro", "node4 true",
                         "sshfs -f", "ray start --block", "sudo ufw allow from 127.0.0.1",
                         "sudo ufw allow from 192.0.2.2"):
            self.assertIn(re.sub(r"\s+", "", expected), re.sub(r"\s+", "", output))


if __name__ == "__main__":
    unittest.main()
