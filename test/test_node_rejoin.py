#!/usr/bin/env python3
"""Tests for what `enb run` does with the nodes of a cluster: checking them before the first stage, mounting the
project, joining them and joining them again when they are missing (enb.parallel._cluster), what the head tells and
makes of it, and what the progress box shows. No ssh, sshfs, container engine or ray is used: fakes replace the
processes, the mounts and the clock.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import rich.console
import rich.text

import enb
from enb import _platform
import enb._cli.project
import enb.parallel
import enb.parallel._cluster as cluster_module
import enb.parallel._ray as ray_module


# The head of a cluster (sshfs, sh, links under ~/.config/enb) runs on Linux, and on macOS: not on Windows
posix_head = unittest.skipIf(os.name == "nt", "the head of a cluster is not supported on Windows")


class World:
    """A fake of the node and its container engine: replaces enb.parallel._cluster.run."""

    def __init__(self):
        self.reachable = True
        self.refused = False
        self.container = False
        self.engine = True
        self.check_fails = False
        #: Paths that exist in the node
        self.paths = []
        self.commands = []

    def __call__(self, command, input_pipe_from=None, input_text=None):
        text = " ".join(command)
        self.commands.append(text)
        if command[:3] == ["podman", "image", "inspect"]:
            return 0, "sha256:abc\n"
        if command[0] != "ssh":
            return 0, ""
        if self.refused:
            return 255, "user@node4: Permission denied (publickey)."
        if not self.reachable:
            return 255, "ssh: connect to host 192.0.2.2 port 22: No route to host\n"
        if "--version" in text:
            return (0, "podman 5") if self.engine else (127, "not found")
        if "image inspect" in text:
            return 0, "sha256:abc\n"
        if " python -c " in text:
            return (1, "PermissionError: /work") if self.check_fails else (0, "")
        if "test -e" in text:
            return 0, "\n".join(p for p in self.paths if p in text)
        if " run -d " in text:
            self.container = True
        elif " rm -f enb-ray" in text:
            self.container = False
        elif "ps -q" in text:
            return 0, "abc\n" if self.container else ""
        return 0, ""

    def count(self, what):
        return sum(1 for command in self.commands if what in command)


class Mounts:
    """A fake of enb.parallel._cluster.mount_project."""

    def __init__(self, world):
        self.world = world
        self.fail = None
        self.made = []

    def __call__(self, node, project_dir):
        self.world.commands.append(f"mount {node.address} {project_dir}")
        if self.fail:
            raise RuntimeError(self.fail)
        mount = mock.Mock()
        mount.alive.return_value = True
        self.made.append(mount)
        return mount


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = os.path.join(self.tmp.name, "project")
        os.makedirs(self.project)
        self.world, self.clock = World(), Clock()
        self.mounts = Mounts(self.world)
        for target, value in (("run", self.world), ("wait_for_head", mock.Mock(return_value=True)),
                              ("mount_project", self.mounts), ("NODE_START_CHECK_SECONDS", 0)):
            patcher = mock.patch.object(cluster_module, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Nothing is printed while a stage runs
        self.printed = []
        for name in ("error", "warn", "message", "verbose", "info"):
            patcher = mock.patch.object(enb.logger, name, side_effect=lambda *a, **k: self.printed.append(a))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.node = cluster_module.ClusterNode("node4", "192.0.2.2", "192.0.2.1", image_source="send")

    def make(self, rejoin_seconds=60, node=None, **kwargs):
        remote_cluster = cluster_module.Cluster([node or self.node], "podman", "img", self.project, 11000, 1000,
                                                rejoin_seconds=rejoin_seconds, **kwargs)
        remote_cluster.status_dir = self.tmp.name
        return remote_cluster

    def link(self, **kwargs):
        self.cluster = self.make(**kwargs)
        link, = self.cluster.create_links(self.clock)
        return link

    def alive(self, *ips, age=0):
        """What the head tells: the nodes that ray has."""
        with open(os.path.join(self.tmp.name, ray_module.ALIVE_FILE_NAME), "w") as alive_file:
            json.dump(dict(time=self.clock.now - age, alive=["192.0.2.1", *ips]), alive_file)

    def written(self):
        with open(os.path.join(self.tmp.name, cluster_module.NODES_FILE_NAME)) as states_file:
            return json.load(states_file)

    def assertState(self, link, state, error=None):
        self.assertEqual(state, link.state, link.error)
        if error is not None:
            self.assertIn(error, link.error or "")


class TestStateMachine(LinkTest):
    def test_a_node_off_at_the_start_joins_when_it_is_back(self):
        self.world.reachable = False
        link = self.link()
        self.assertState(link, "connecting")
        self.assertEqual(60, link.step())
        self.assertState(link, "down")
        self.assertEqual("No route to host", link.error)
        self.assertEqual(1060, link.next_retry)
        self.assertEqual([dict(name="node4", ip="192.0.2.2", state="down", since=1000.0, error="No route to host",
                               next_retry=1060.0)], self.written())
        self.assertEqual(1, len(self.world.commands))  # an off node costs one connection attempt
        self.clock.now = 1060
        link.step()
        self.assertEqual(1000, link.since)  # still down since the start
        self.world.reachable = True
        self.clock.now = 1180
        self.assertEqual(cluster_module.WATCH_SECONDS, link.step())
        self.assertState(link, "joined")
        self.assertEqual((1180, None, None), (link.since, link.error, link.next_retry))
        self.assertTrue(self.world.container)
        self.assertEqual(1, self.world.count("mount node4"))
        self.assertEqual(1, self.world.count("umask 077"))
        self.assertEqual([], self.printed)

    def test_the_wait_doubles_up_to_half_an_hour_and_starts_over_after_a_join(self):
        self.world.reachable = False
        link = self.link()
        self.assertEqual([60, 120, 240, 480, 960, 1800, 1800], [link.step() for _ in range(7)])
        self.world.reachable = True
        link.step()
        self.alive("192.0.2.2")
        link.step()
        self.alive()
        self.assertEqual(60, link.step())
        self.assertState(link, "down", "left the ray cluster")

    def test_a_joined_node_is_watched_without_asking_it_anything(self):
        link = self.link()
        link.step()
        commands = len(self.world.commands)
        self.assertEqual(cluster_module.WATCH_SECONDS, link.step())  # the head tells nothing yet
        self.alive("192.0.2.2")
        for _ in range(100):
            self.clock.now += 5
            self.alive("192.0.2.2")
            link.step()
        self.assertState(link, "joined")
        self.assertEqual(commands, len(self.world.commands))

    def test_a_node_that_leaves_the_ray_cluster_is_set_up_again(self):
        link = self.link()
        link.step()
        self.alive("192.0.2.2")
        link.step()
        self.clock.now = 1200
        self.alive()
        self.assertEqual(60, link.step())
        self.assertState(link, "down", "left the ray cluster")
        self.assertEqual(1200, link.since)
        link.step()
        self.assertState(link, "joined")
        self.assertEqual(2, self.world.count(" run -d "))
        self.assertEqual(2, self.world.count("mount node4"))
        self.mounts.made[0].stop.assert_called_once_with()
        self.assertEqual([], self.printed)

    def test_what_the_head_told_long_ago_says_nothing(self):
        link = self.link()
        link.step()
        self.alive("192.0.2.2")
        link.step()
        self.clock.now += 100
        self.alive(age=cluster_module.ALIVE_MAX_AGE_SECONDS + 1)
        link.step()
        self.assertState(link, "joined")

    def test_a_container_that_never_appears_in_ray_is_an_error(self):
        link = self.link()
        link.step()
        self.clock.now += cluster_module.JOIN_GRACE_SECONDS - 1
        self.alive()
        link.step()
        self.assertState(link, "joined")
        self.clock.now += 1
        self.alive()
        self.assertEqual(60, link.step())
        self.assertState(link, "error", "did not join")
        self.assertFalse(self.world.container)

    def test_a_lost_mount_removes_the_container_and_sets_the_node_up_again(self):
        link = self.link()
        link.step()
        self.mounts.made[0].alive.return_value = False
        self.assertEqual(60, link.step())
        self.assertState(link, "down", "lost the mount")
        self.assertFalse(self.world.container)  # its rows run elsewhere
        self.assertIsNone(link.mount)
        link.step()
        self.assertState(link, "joined")

    def test_a_lost_connection_is_told_as_such(self):
        link = self.link()
        link.step()
        self.world.reachable = False
        self.mounts.made[0].alive.return_value = False
        link.step()
        self.assertState(link, "down", "lost the connection")
        self.assertEqual(0, self.world.count("fusermount"))  # not asked of a node that does not answer
        self.mounts.made[0].stop.assert_called_once_with()

    def test_a_setup_problem_is_an_error_that_stays_shown_while_it_is_retried(self):
        self.mounts.fail = "Cannot mount the project in node4: No space left on device"
        link = self.link()
        self.assertEqual(60, link.step())
        self.assertState(link, "error", "No space left on device")
        self.assertNotIn("node4", link.error)  # the name is already there
        since = link.since
        states = []
        original = self.cluster.write_states
        self.cluster.write_states = lambda: (states.append(link.state), original())
        self.clock.now = 1060
        link.step()
        self.assertNotIn("joining", states)
        self.assertEqual(since, link.since)
        self.mounts.fail = None
        link.step()
        self.assertState(link, "joined")
        self.assertIsNone(link.error)

    def test_refused_connections_and_missing_engines_are_errors(self):
        self.world.refused = True
        link = self.link()
        link.step()
        self.assertState(link, "error", "Permission denied")
        self.world.refused, self.world.engine = False, False
        link.step()
        self.assertState(link, "error", "container engine podman cannot be run")

    def test_a_connection_lost_during_the_setup_is_down_not_error(self):
        link = self.link()

        def dropping(node, project_dir):
            self.world.reachable = False
            raise RuntimeError("connection closed")

        with mock.patch.object(cluster_module, "mount_project", dropping):
            link.step()
        self.assertState(link, "down")

    def test_no_retries_if_the_period_is_0(self):
        self.world.reachable = False
        link = self.link(rejoin_seconds=0)
        self.assertIsNone(link.step())
        self.assertIsNone(link.next_retry)
        self.world.reachable = True
        link = self.link(rejoin_seconds=0)
        self.assertEqual(cluster_module.WATCH_SECONDS, link.step())  # drops are still detected
        self.alive("192.0.2.2")
        link.step()
        self.alive()
        self.assertIsNone(link.step())
        self.assertState(link, "down")

    def test_the_end_of_a_stage_removes_what_was_put_in_the_nodes(self):
        self.world.reachable = False
        link = self.link()
        link.step()
        commands = len(self.world.commands)
        link.remove()
        self.assertEqual(commands, len(self.world.commands))  # never reached: nothing to remove
        self.world.reachable = True
        link.step()
        link.remove()
        self.assertFalse(self.world.container)
        self.assertEqual(1, self.world.count("fusermount3 -uz"))
        self.mounts.made[0].stop.assert_called_once_with()
        link = self.link()
        link.step()
        self.world.reachable = False
        commands = len(self.world.commands)
        link.remove()
        self.assertEqual(commands + 1, len(self.world.commands))  # no answer: nothing else is tried
        self.mounts.made[1].stop.assert_called_once_with()

    def test_a_node_missing_at_the_end_of_a_stage_starts_the_next_one_as_missing(self):
        self.world.reachable = False
        link = self.link()
        link.step()
        self.alive("192.0.2.2")
        link, = self.cluster.create_links(self.clock)
        self.assertEqual(("down", 1000.0, "No route to host", 1, 1060.0),
                         (link.state, link.since, link.error, link.failures, link.next_retry))
        self.assertIsNone(self.cluster.alive_nodes(self.clock()))  # what the previous head told is removed
        self.world.reachable = True
        link.step()
        self.alive("192.0.2.2")
        link.step()
        link, = self.cluster.create_links(self.clock)
        self.assertState(link, "connecting")

    def test_unexpected_exceptions_do_not_end_the_loop(self):
        link = self.link()
        calls = []

        def step():
            calls.append(None)
            if len(calls) == 1:
                raise OSError("no such file: ssh")
            return None

        link.step = step
        link.cluster.rejoin_seconds = 0.01
        self.cluster.keep_joined(link, threading.Event())
        self.assertEqual(2, len(calls))
        self.assertState(link, "error", "no such file")

    def test_threads_of_a_stage_start_and_stop(self):
        remote_cluster = self.make()
        remote_cluster.start_when_head_is_up()
        deadline = time.time() + 10
        while remote_cluster.links[0].state != "joined" and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual("joined", remote_cluster.links[0].state)
        started = time.time()
        remote_cluster.stop()
        self.assertLess(time.time() - started, 5)
        self.assertFalse(self.world.container)
        self.assertEqual([], self.printed)


class TestNodesChecked(LinkTest):
    """Before the first stage (Cluster.check_nodes)."""

    def check(self, **kwargs):
        self.cluster = self.make(**kwargs)
        return [(node.address, message) for node, message in self.cluster.check_nodes()]

    def test_a_node_that_is_fine_is_left_as_it_was(self):
        self.assertEqual([], self.check())
        self.assertEqual({}, self.cluster.absent)
        self.assertEqual(1, self.world.count(" python -c "))
        self.assertEqual(1, self.world.count("fusermount3 -uz"))
        self.assertFalse(self.world.container)
        self.mounts.made[0].stop.assert_called_once_with()

    def test_a_node_that_does_not_answer_is_left_out_for_the_moment(self):
        self.world.reachable = False
        self.assertEqual([], self.check())
        self.assertEqual({"192.0.2.2": ("down", "No route to host")}, self.cluster.absent)
        link, = self.cluster.create_links(self.clock)
        self.assertEqual(("down", "No route to host", 1060), (link.state, link.error, link.next_retry))

    def test_nodes_that_answer_but_are_set_up_wrong(self):
        for attribute, value, message in (("refused", True, "Permission denied"), ("engine", False, "podman"),
                                          ("check_fails", True, "cannot run the image")):
            with self.subTest(attribute):
                previous = getattr(self.world, attribute)
                setattr(self.world, attribute, value)
                wrong = self.check()
                setattr(self.world, attribute, previous)
                self.assertEqual(["node4"], [address for address, _ in wrong])
                self.assertIn(message, wrong[0][1])
                self.assertEqual({}, self.cluster.absent)
        self.mounts.fail = "Cannot mount the project in node4 with sshfs: no fuse"
        self.assertIn("no fuse", self.check()[0][1])

    def test_an_interrupted_check_unmounts_the_project(self):
        stop_event = threading.Event()
        cluster_module._Commands.context.stop_event = stop_event
        self.addCleanup(setattr, cluster_module._Commands.context, "stop_event", None)
        with mock.patch.object(cluster_module, "check_command", side_effect=cluster_module.Cancelled), \
                mock.patch.object(cluster_module, "unmount_project") as unmount:
            stop_event_seen = []
            unmount.side_effect = lambda *a: stop_event_seen.append(cluster_module._Commands.context.stop_event)
            with self.assertRaises(cluster_module.Cancelled):
                self.make().check_one_node(self.node)
        self.assertEqual([None], stop_event_seen)
        self.mounts.made[0].stop.assert_called_once_with()

    def test_missing_data_of_a_link_is_a_wrong_set_up(self):
        wrong = self.check(mounts=[("/big/data", "/big/data")])
        self.assertIn("/big/data is not in node4", wrong[0][1])
        self.world.paths = ["/big/data"]
        self.assertEqual([], self.check(mounts=[("/big/data", "/big/data")]))
        self.assertIn("-v /big/data:/big/data", [c for c in self.world.commands if " python -c " in c][-1])

    def test_enb_run_stops_before_the_first_stage(self):
        self.world.engine = False
        self.assertFalse(enb._cli.project._check_cluster(self.make(), self.box()))
        self.assertIn("nothing was run", str(self.printed))
        self.world.engine, self.world.reachable = True, False
        del self.printed[:]
        box = self.box()
        self.assertTrue(enb._cli.project._check_cluster(self.make(), box))
        # without the box shown, the node that does not answer is a warning; with it, a note in the box
        self.assertIn("does not answer", str(self.printed))
        shown = self.box(shown=True)
        del self.printed[:]
        self.assertTrue(enb._cli.project._check_cluster(self.make(), shown))
        self.assertEqual([], [p for p in self.printed if "does not answer" in str(p)])
        self.assertTrue(any("does not answer" in (node["note"] or "") for node in shown.data["nodes"]))

    def box(self, shown=False):
        cluster = self.make()
        box = enb._cli._runbox.RunBox("stage", enb._cli._runbox.node_data(cluster))
        box.shown = shown
        box.finish = lambda: None  # nothing is drawn in the tests
        return box

    def test_the_head_is_listened_on_for_the_check(self):
        with cluster_module.listening("127.0.0.1", 0) as is_listening:
            self.assertTrue(is_listening)
        with cluster_module.listening("203.0.113.1", 11000) as is_listening:  # not an address of this computer
            self.assertFalse(is_listening)


class TestLinkedPaths(LinkTest):
    """The targets of the links of the project (Cluster.node_volumes)."""

    @posix_head
    def test_a_target_inside_the_project_is_the_mounted_one(self):
        target = os.path.join(os.path.realpath(self.project), "data", "real")
        volumes = self.make(mounts=[(target, "/abs/link")]).node_volumes(self.node)
        source, container_path = volumes[0]
        self.assertTrue(source.startswith("~/.config/enb/mounts/"))
        self.assertTrue(source.endswith("-project/data/real"), source)
        self.assertEqual("/abs/link", container_path)

    @posix_head
    def test_missing_data_that_the_filter_of_the_node_excludes_is_not_needed(self):
        with tempfile.TemporaryDirectory() as outside:
            outside = os.path.realpath(outside)
            for name in ("big/a.raw", "other/b.raw"):
                os.makedirs(os.path.join(outside, os.path.dirname(name)))
                open(os.path.join(outside, name), "w").close()
            os.makedirs(os.path.join(self.project, "datasets"))
            os.symlink(os.path.join(outside, "big"), os.path.join(self.project, "datasets", "big"))
            mounts = [(os.path.join(outside, "big"), "/x/big")]
            node = cluster_module.ClusterNode("node4", "192.0.2.2", "192.0.2.1", datasets="other", image_source="send")
            self.assertEqual([], self.make(node=node, mounts=mounts).node_volumes(node))
            node = cluster_module.ClusterNode("node4", "192.0.2.2", "192.0.2.1", datasets="big", image_source="send")
            with self.assertRaisesRegex(RuntimeError, "is not in node4"):
                self.make(node=node, mounts=mounts).node_volumes(node)
            # not a part of the dataset (e.g., a folder of binaries): always needed
            node = cluster_module.ClusterNode("node4", "192.0.2.2", "192.0.2.1", datasets="other", image_source="send")
            with self.assertRaisesRegex(RuntimeError, "is not in node4"):
                self.make(node=node, mounts=[(os.path.join(outside, "other"), "/x/bin")]).node_volumes(node)


@posix_head
class TestProjectMount(unittest.TestCase):
    NODE = cluster_module.ClusterNode("node4", "192.0.2.2", "192.0.2.1", image_source="send")

    def test_the_two_processes_are_connected_to_each_other(self):
        mount = cluster_module.ProjectMount(["sh", "-c", "echo to-client; read x; echo got $x >&2; sleep 30"],
                                            ["sh", "-c", "read x; echo back-$x; sleep 30"])
        self.addCleanup(mount.stop)
        deadline = time.time() + 10
        while "got back-to-client" not in mount.error_output() and time.time() < deadline:
            time.sleep(0.02)
        self.assertIn("got back-to-client", mount.error_output())
        self.assertTrue(mount.alive())
        for process in mount.processes:  # Ctrl-C does not end them
            process.send_signal(signal.SIGINT)
        time.sleep(0.2)
        self.assertTrue(mount.alive())
        mount.stop()
        self.assertFalse(mount.alive())

    def test_the_project_is_mounted_read_and_write_where_older_enb_does_not_copy(self):
        server, client = cluster_module.mount_commands(self.NODE, "/home/u/proj")
        self.assertTrue(server[0].endswith("sftp-server"))
        self.assertEqual(1, len(server))  # no -R: read and write
        self.assertEqual(cluster_module.ssh_command(self.NODE, "x")[:-1], client[:-1])
        self.assertIn('sshfs -f :/home/u/proj "$HOME"/.config/enb/mounts/-home-u-proj -o slave,', client[-1])
        self.assertNotIn(",ro,", client[-1])

    def test_options_of_the_sshfs_of_the_node(self):
        with mock.patch.object(cluster_module, "run", return_value=(0, "  -o opt")):
            self.assertEqual(cluster_module.SSHFS_OPTIONS, cluster_module.node_sshfs_options(self.NODE))
        with mock.patch.object(cluster_module, "run", return_value=(0, " -o no_contain_symlinks")):
            self.assertTrue(cluster_module.node_sshfs_options(self.NODE).endswith(",no_contain_symlinks"))
        with mock.patch.object(cluster_module, "run", return_value=(0, " -o cache=BOOL")):
            self.assertIn(",cache=no,", cluster_module.node_sshfs_options(self.NODE))
        with mock.patch.object(cluster_module, "run", return_value=(0, "ENB_NO_SSHFS")):
            with self.assertRaisesRegex(RuntimeError, "sshfs cannot be run"):
                cluster_module.node_sshfs_options(self.NODE)

    def test_a_stale_mount_is_unmounted_first_and_nothing_is_removed(self):
        commands = []

        def run(command, input_pipe_from=None, input_text=None):
            commands.append(command[-1])
            mounted = any("sshfs -f" in c for c in commands)
            if command[-1].startswith("mountpoint"):
                return (0, "") if mounted else (32, "")
            return 0, ""

        process = mock.Mock()
        process.poll.return_value = None

        def popen(command, **kwargs):
            commands.append(" ".join(command))
            return process

        with mock.patch.object(cluster_module, "run", run), \
                mock.patch.object(cluster_module, "sftp_server_path", return_value="/sftp-server"), \
                mock.patch.object(cluster_module.subprocess, "Popen", popen):
            cluster_module.mount_project(self.NODE, "/home/u/proj").stop()
        unmount = next(i for i, c in enumerate(commands) if "fusermount3 -uz" in c)
        mkdir = next(i for i, c in enumerate(commands) if c.startswith("mkdir -p"))
        self.assertLess(unmount, mkdir)
        self.assertFalse([c for c in commands if "rm " in c or "--delete" in c])

    def test_something_that_stays_mounted_is_an_error(self):
        with mock.patch.object(cluster_module, "run", return_value=(0, "")), \
                mock.patch.object(cluster_module, "sftp_server_path", return_value="/sftp-server"):
            with self.assertRaisesRegex(RuntimeError, "still mounted"):
                cluster_module.mount_project(self.NODE, "/home/u/proj")

    def test_the_error_of_a_failing_sshfs_is_told(self):
        with mock.patch.object(cluster_module, "run", lambda c, **k: (32 if "mountpoint" in c[-1] else 0, "")), \
                mock.patch.object(cluster_module, "mount_commands",
                                  return_value=(["cat"], ["sh", "-c", "echo fuse: no permission >&2; exit 1"])):
            with self.assertRaisesRegex(RuntimeError, "fuse: no permission"):
                cluster_module.mount_project(self.NODE, "/home/u/proj")


@posix_head
class TestHeadTells(unittest.TestCase):
    def test_the_nodes_of_ray_are_written_for_enb_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, ray_module.ALIVE_FILE_NAME)
            ray_module.write_alive_nodes(path, [dict(NodeManagerAddress="10.0.0.1", Alive=True),
                                                dict(NodeManagerAddress="10.0.0.2", Alive=False)], 12.0)
            with open(path) as alive_file:
                self.assertEqual(dict(time=12.0, alive=["10.0.0.1"]), json.load(alive_file))

    def test_a_dead_project_mount_is_noticed(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(ray_module.project_mount_broken(tmp))  # empty: not the project
            open(os.path.join(tmp, "s0_a.py"), "w").close()
            self.assertFalse(ray_module.project_mount_broken(tmp))
            self.assertTrue(ray_module.project_mount_broken(os.path.join(tmp, "gone")))
        self.assertFalse(ray_module.project_mount_broken())  # not in a node of a cluster


@posix_head
class TestCommandsEnd(unittest.TestCase):
    """The function that runs the processes cannot hang a retry loop or the end of a stage."""

    def context(self, **values):
        for name, value in values.items():
            setattr(cluster_module._Commands.context, name, value)
            self.addCleanup(setattr, cluster_module._Commands.context, name, None)

    def test_output_input_and_pipes(self):
        run = cluster_module.run
        self.assertEqual((0, "a\n"), run(["echo", "a"]))
        self.assertEqual((0, "hello"), run(["cat"], input_text="hello"))
        self.assertEqual((0, "x\n"), run(["cat"], input_pipe_from=["echo", "x"]))
        self.assertEqual((0, ""), run(["cat"]))  # it does not read the terminal
        status, output = run(["cat"], input_pipe_from=["sh", "-c", "echo broken >&2; exit 3"])
        self.assertEqual((3, "broken\n"), (status, output))

    def test_a_command_that_does_not_end_is_killed_with_its_children(self):
        self.context(timeout=0.5)
        started = time.time()
        status, _ = cluster_module.run(["sh", "-c", "sleep 30 & sleep 30"])
        self.assertEqual(cluster_module.TIMEOUT_STATUS, status)
        self.assertLess(time.time() - started, 5)

    def test_the_end_of_the_stage_kills_the_running_command(self):
        stop_event = threading.Event()
        self.context(stop_event=stop_event)
        threading.Timer(0.3, stop_event.set).start()
        started = time.time()
        with self.assertRaises(cluster_module.Cancelled):
            cluster_module.run(["sleep", "30"])
        self.assertLess(time.time() - started, 5)
        with self.assertRaises(cluster_module.Cancelled):
            cluster_module.run(["true"])


class TestOption(unittest.TestCase):
    def test_the_period_of_the_command_line_reaches_the_cluster(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.csv")
            with open(path, "w") as csv_file:
                csv_file.write("address,node_ip\nhead,10.0.0.1\nnode4,10.0.0.2\n")
            with mock.patch.object(cluster_module, "local_addresses", return_value={"10.0.0.1"}):
                for args, expected in (([], 60), (["--ray_rejoin_seconds", "5"], 5), (["--ray_rejoin_seconds=0"], 0)):
                    remote_cluster, extra = enb._cli.project._create_cluster(path, args, "podman", tmp, [], True)
                    self.assertEqual(expected, remote_cluster.rejoin_seconds)
        self.assertIn(f"{ray_module.CLUSTER_NODES_FILE_VARIABLE}=/enb_cluster/nodes.json", extra)

    def test_the_option_is_accepted_by_the_scripts(self):
        options = enb.config.options
        previous = options.ray_rejoin_seconds
        self.addCleanup(setattr, options, "ray_rejoin_seconds", previous)
        self.assertEqual(60, previous)
        with self.assertRaises(ValueError):
            options.ray_rejoin_seconds = -1


class TestRayMessages(unittest.TestCase):
    def test_only_the_minor_messages_of_ray_are_not_printed(self):
        worker = types.ModuleType("ray._private.worker")
        printed = []
        worker.print_to_stdstream = lambda data, ignore_prefix: printed.extend(data["lines"])
        private = types.ModuleType("ray._private")
        private.worker = worker
        ray = types.ModuleType("ray")
        ray._private = private
        with mock.patch.dict(sys.modules, {"ray": ray, "ray._private": private, "ray._private.worker": worker}), \
                mock.patch.object(ray_module.logger, "debug") as debug, \
                mock.patch.object(ray_module.logger, "message", lambda line: printed.append(line)), \
                mock.patch.object(ray_module.logger, "warn", lambda line: printed.append(line)):
            ray_module.quiet_node_loss_messages()
            ray_module.quiet_node_loss_messages()
            for line in ("Task row failed. ... the node it was running on is dead or unavailable.",
                         "The node with node id: x has been marked dead", "Raylet is terminated.",
                         "Task row failed: the worker died. There are 3 retries remaining",  # tried again
                         "[2026-12-18 10:00:00,1] WARNING worker_pool.cc:100: slow start of workers",
                         "INFO: spilled 2 objects",
                         "Task row failed: the worker died. There are 0 retries remaining",  # severe
                         "ERROR: worker killed by the memory monitor",
                         "WARNING: Fatal error in the object store"):
                worker.print_to_stdstream(dict(pid="raylet", lines=[line]), ignore_prefix=False)
            worker.print_to_stdstream(dict(pid=12, lines=["a row says: Raylet is terminated"]), ignore_prefix=False)
            worker.print_to_stdstream(dict(pid=13, lines=["WARNING: printed by the code of a row"]), ignore_prefix=False)
        self.assertEqual(["Task row failed: the worker died. There are 0 retries remaining",
                          "ERROR: worker killed by the memory monitor", "WARNING: Fatal error in the object store",
                          "a row says: Raylet is terminated", "WARNING: printed by the code of a row"], printed)
        self.assertEqual(6, debug.call_count)


class TestRayMessageLines(unittest.TestCase):
    def test_messages_have_no_ray_prefix_or_colors_and_remote_ones_tell_the_node(self):
        self.assertEqual(["\x1b[36mhello", "x"][1:] + ["hello"],
                         ray_module.ray_message_lines(dict(lines=["x", "\x1b[36mhello\x1b[0m", " "], ip="1.1.1.1",
                                                           localhost="1.1.1.1")))
        self.assertEqual(["[10.0.0.2] a", "[10.0.0.2] b"],
                         ray_module.ray_message_lines(dict(lines=["a", "b  "], ip="10.0.0.2", localhost="10.0.0.1")))
        self.assertEqual([], ray_module.ray_message_lines(dict(lines=None)))


class TestHeadWait(unittest.TestCase):
    def test_missing_nodes_are_not_waited_for(self):
        states = [dict(state=state) for state in ("down", "error", "connecting", "building", "joining", "joined")]
        # a node that builds its image joins when it is ready: the head does not wait for it
        self.assertEqual(3, ray_module.count_absent_nodes(states, 0))
        self.assertEqual(4, ray_module.count_absent_nodes(states, ray_module.CONTACT_WAIT_SECONDS))

    def test_states_file(self):
        with mock.patch.dict(os.environ):
            os.environ.pop(ray_module.CLUSTER_NODES_FILE_VARIABLE, None)
            self.assertEqual([], ray_module.cluster_node_states())
            with _platform.temporary_file(suffix=".json") as states_file:
                with open(states_file.name, "w") as written_file:
                    json.dump([dict(name="a")], written_file)
                os.environ[ray_module.CLUSTER_NODES_FILE_VARIABLE] = states_file.name
                self.assertEqual([dict(name="a")], ray_module.cluster_node_states())


USAGE = dict(ram_total=100, ram_used=48, swap_total=100, swap_used=3, disk_total=100, disk_used=41)


def ray_node(name, ip, head=False, node_id=None, cpus=8, running=5):
    return dict(node_id=node_id or f"id-{name}", ip=ip, hostname=name, name=name, head=head, cpus=cpus,
                running=running)


def state(name, ip, value, since=1000.0, error=None, next_retry=None):
    return dict(name=name, ip=ip, state=value, since=since, error=error, next_retry=next_retry)


class BoxTest(unittest.TestCase):
    NAMES = {"10.0.0.2": "node-b", "10.0.0.3": "node-c"}

    def setUp(self):
        patches = [
            mock.patch.object(enb.parallel._ray, "is_ray_enabled", return_value=False),
            mock.patch.object(enb._console.reporting, "cpu_usage", return_value=0.5),
            mock.patch.object(enb._console.reporting, "system_usage", return_value=USAGE),
            mock.patch.object(enb._console.reporting.socket, "gethostname", return_value="host-a")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def box(self, info=True, rows=400):
        model = enb._console.reporting.TableProgress(enb.tables.Table(index="i"), row_count=rows, chunk_size=None)
        with mock.patch.object(enb.logger, "level_active", return_value=info):
            tracker = enb._console.progress.ConsoleReporter(model)
        model.reporters = []
        return tracker

    def poll(self, tracker, snapshot, states):
        thread = enb._console.reporting._NodesThread(tracker.progress)
        stats = {node["ip"]: dict(cpu=0.7, usage=USAGE) for node in snapshot}
        with mock.patch.object(enb.parallel._ray, "nodes_snapshot", return_value=[dict(n) for n in snapshot]), \
                mock.patch.object(enb.parallel._ray, "cluster_node_states", return_value=states), \
                mock.patch.object(thread, "remote_stats", return_value=stats):
            tracker.progress.nodes = thread.poll()
        return tracker.progress.nodes

    def render(self, tracker, width=80):
        console = rich.console.Console(width=width, force_terminal=False, color_system=None, file=io.StringIO(),
                                       record=True)
        with mock.patch.object(enb._console.progress.time, "time", return_value=1185.0):
            console.print(tracker.panel)
        return console.export_text()

    SNAPSHOT = [ray_node("host-a", "10.0.0.1", head=True, cpus=4, running=4), ray_node("s2", "10.0.0.2")]
    STATES = [state("node-b", "10.0.0.2", "joined"),
              state("node-c", "10.0.0.3", "down", since=1000.0, error="No route to host", next_retry=1227.0)]


class TestNodeData(BoxTest):
    def test_one_dict_per_node_of_the_cluster_with_all_that_is_known_of_it(self):
        nodes = self.poll(self.box(), self.SNAPSHOT, self.STATES)
        self.assertEqual(["host-a", "node-b", "node-c"], [node["name"] for node in nodes])
        keys = {"name", "head", "ip", "state", "since", "error", "next_retry", "cpus", "running", "cpu", "usage",
                "rows", "failed_rows", "row_seconds", "node_id", "hostname", "datasets", "waiting", "reserved", "live"}
        for node in nodes:
            self.assertEqual(keys, set(node))
            self.assertEqual(".*", node["datasets"])  # no filter: all the datasets
        self.assertEqual(("joined", 8, 0.7), (nodes[1]["state"], nodes[1]["cpus"], nodes[1]["cpu"]))
        self.assertEqual(("down", 0, None, "No route to host"),
                         (nodes[2]["state"], nodes[2]["cpus"], nodes[2]["usage"], nodes[2]["error"]))

    def test_started_but_not_in_ray_is_joining_and_in_ray_but_unreachable_keeps_its_readings(self):
        states = [state("node-b", "10.0.0.2", "down", error="ssh"), state("node-c", "10.0.0.3", "joined")]
        nodes = self.poll(self.box(), self.SNAPSHOT, states)
        self.assertEqual(("down", 8), (nodes[1]["state"], nodes[1]["cpus"]))
        self.assertEqual("joining", nodes[2]["state"])

    def test_only_the_head_in_ray_still_shows_the_missing_nodes(self):
        nodes = self.poll(self.box(), self.SNAPSHOT[:1], self.STATES)
        self.assertEqual(["joined", "joining", "down"], [node["state"] for node in nodes])

    def test_rows_stay_right_when_a_node_leaves_and_comes_back(self):
        identify = lambda node_id, ip, hostname: (False, self.NAMES[ip])
        with mock.patch.object(enb.parallel._ray, "is_ray_enabled", return_value=True), \
                mock.patch.object(enb.parallel._ray, "identify_node", side_effect=identify):
            tracker = self.box()
            model = tracker.progress
            model.watch_summary()
            model.start_counting_rows()
            states = [self.STATES[0]]
            self.poll(tracker, self.SNAPSHOT, states)
            for _ in range(3):
                model.add_computed_row(("id-s2", "10.0.0.2", "s2"), 1.0)
            nodes = self.poll(tracker, self.SNAPSHOT[:1], [dict(states[0], state="down")])
            self.assertEqual(("down", 3), (nodes[1]["state"], nodes[1]["rows"]))
            # it comes back with a new ray id, the same ip; a row may arrive before the next poll
            for _ in range(2):
                model.add_computed_row(("id-new", "10.0.0.2", "s2"), 1.0)
            nodes = self.poll(tracker, [self.SNAPSHOT[0], ray_node("s2", "10.0.0.2", node_id="id-new")], states)
            self.assertEqual(("joined", 5), (nodes[1]["state"], nodes[1]["rows"]))
            self.assertEqual([("node-b", 5)], [(h["name"], h["rows"]) for h in model.node_rows])
            self.assertEqual([{"node-b": "5"}], [{k: v.strip() for k, v in figures.items() if k == "node-b"}
                                                 for figures in tracker.host_rows_figures()])
            self.assertEqual(nodes, model.snapshot().nodes)

    def test_the_time_away_is_not_part_of_the_averages(self):
        clock = [1000.0]
        with mock.patch.object(enb._console.reporting.time, "monotonic", side_effect=lambda: clock[0]):
            tracker = self.box()
            model = tracker.progress
            model.watch_summary()
            for states, snapshot in (([self.STATES[0]], self.SNAPSHOT),
                                     ([dict(self.STATES[0], state="down")], self.SNAPSHOT[:1])):
                self.poll(tracker, snapshot, states)
                clock[0] += 10
                model.sample_summary()
            entry = [e for e in model.summary if e["name"] == "node-b"][0]
        self.assertEqual((5, 8), (entry["jobs"], entry["cpus"]))

    def test_the_actors_follow_the_ray_nodes_not_their_ips(self):
        thread = enb._console.reporting._NodesThread(self.box().progress)
        fake_ray = mock.Mock()
        fake_ray.wait.side_effect = lambda references, **kwargs: (references, [])
        actor_class = mock.Mock()
        with mock.patch.dict(sys.modules, {"ray": fake_ray}), \
                mock.patch.object(enb._console.reporting, "_get_node_monitor_class", return_value=actor_class):
            thread.remote_stats([ray_node("s2", "10.0.0.2", node_id="old")])
            old = thread.actors["old"]
            thread.forget_actors({"new"})
            thread.remote_stats([ray_node("s2", "10.0.0.2", node_id="new")])
        fake_ray.kill.assert_called_once_with(old)
        self.assertEqual(["new"], list(thread.actors))


class TestBox(BoxTest):
    def test_missing_nodes_at_80_columns(self):
        tracker = self.box()
        states = self.STATES + [state("node-d", "10.0.0.4", "error", since=1100.0, next_retry=1150.0,
                                      error="Neither podman nor docker can be run: not found [x] " + "long " * 30)]
        self.poll(tracker, self.SNAPSHOT, states)
        text = self.render(tracker)
        lines = text.splitlines()
        self.assertTrue(all(len(line) == 80 for line in lines), text)
        node_c = [line for line in lines if "node-c" in line]
        self.assertEqual(1, len(node_c), text)
        self.assertIn("down 3m05s, retry in 42s: No route to host", node_c[0])
        node_d = [line for line in lines if "node-d" in line]
        self.assertIn("error 1m25s, retrying: Neither podman", node_d[0])
        self.assertIn("…", node_d[0])
        self.assertIn("Jobs:5/8", [line for line in lines if "node-b" in line][0])

    def test_a_node_that_ray_has_but_enb_run_cannot_reach_has_bars_and_a_note(self):
        tracker = self.box()
        self.poll(tracker, self.SNAPSHOT, [state("node-b", "10.0.0.2", "error", error="Permission denied")])
        lines = self.render(tracker).splitlines()
        position = next(i for i, line in enumerate(lines) if "node-b" in line)
        self.assertIn("Jobs:5/8", lines[position])
        self.assertIn("error 3m05s: Permission denied", lines[position + 1])

    def test_the_lines_of_the_nodes_are_shown_without_the_info_level(self):
        tracker = self.box(info=False)
        self.poll(tracker, self.SNAPSHOT, self.STATES)
        text = self.render(tracker)
        for part in ("host-a", "node-b", "node-c", "Jobs"):
            self.assertIn(part, text)

    def test_the_done_box_tells_which_nodes_are_missing(self):
        clock = [1000.0]
        with mock.patch.object(enb._console.reporting.time, "monotonic", side_effect=lambda: clock[0]):
            tracker = self.box()
            model = tracker.progress
            model.watch_summary()
            self.poll(tracker, self.SNAPSHOT, self.STATES)
            clock[0] += 10
            model.__exit__(None, None, None)
            text = self.render(tracker)
        node_c = [line for line in text.splitlines() if "node-c" in line]
        self.assertEqual(1, len(node_c), text)
        self.assertIn("down 3m05s: No route to host", node_c[0])
        self.assertNotIn("retry", text)
        self.assertIn("Avg. Jobs:5/8", [line for line in text.splitlines() if "node-b" in line][0])


if __name__ == '__main__':
    unittest.main()
