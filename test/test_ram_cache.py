#!/usr/bin/env python3
"""Tests of what is kept of the RAM that rows need from one run to the next (enb/tables/_ram_cache.py)."""

import json
import os
import tempfile
import unittest
from unittest import mock

import enb
import enb._cli.project
import enb.tables._ram_cache as ram_cache
import enb.tables._ram_gate as ram_gate

KIND = "Table:RowKind"


def model(size_class_point=(100, 5000), finished=3, samples=(4000, 5000), first=()):
    return dict(keys={KIND: {"30": list(size_class_point)}}, first=[list(pair) for pair in first],
                finished={KIND: finished}, samples={KIND: {"30": list(samples)}}, bumps={})


class TestMerge(unittest.TestCase):
    def test_what_several_know_is_the_most_of_each(self):
        merged = ram_cache.merge([model((100, 5000), 3, (4000, 5000)), model((200, 4000), 5, (4500, 5000), first=[(KIND, 30)])])
        self.assertEqual({KIND: {"30": [200, 5000]}}, merged["keys"])
        self.assertEqual({KIND: 5}, merged["finished"])
        self.assertEqual([[KIND, 30]], merged["first"])

    def test_the_footprints_that_several_have_are_not_repeated_and_the_last_ones_are_kept(self):
        merged = ram_cache.merge([model(samples=(1, 2, 3)), model(samples=(1, 2, 3, 4))])
        self.assertEqual([1, 2, 3, 4], merged["samples"][KIND]["30"])
        with mock.patch.object(enb.tables._ram_budget, "SAMPLES_KEPT", 2):
            self.assertEqual([3, 4], ram_cache.merge([model(samples=(1, 2, 3, 4))])["samples"][KIND]["30"])

    def test_what_an_eviction_asks_for_is_not_kept(self):
        part = model()
        part["bumps"] = {KIND: {"30": [9, 3]}}
        self.assertEqual({}, ram_cache.merge([part])["bumps"])


class TestFile(unittest.TestCase):
    def test_nothing_is_kept_without_the_variable(self):
        with mock.patch.dict(os.environ):
            os.environ.pop(ram_cache.RAM_MODEL_DIR_VARIABLE, None)
            self.assertIsNone(ram_cache.cache_file())
            self.assertEqual({}, ram_cache.read())

    def test_what_was_kept_is_read_and_a_broken_file_is_nothing(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {ram_cache.RAM_MODEL_DIR_VARIABLE: folder}):
            self.assertEqual({}, ram_cache.read())
            ram_cache.write(model())
            self.assertEqual(model(), ram_cache.read())
            with open(ram_cache.cache_file(), "w") as broken:
                broken.write("{not json")
            self.assertEqual({}, ram_cache.read())


class TestInANode(unittest.TestCase):
    def test_a_node_starts_with_the_model_that_was_kept_and_the_gate_reads_it(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ram_gate, "gate_folder", lambda: folder):
            ram_cache._install_in_node("run", model())
            self.assertEqual(model(), ram_cache._read_in_node("run"))
            loaded = ram_gate._load_model(folder, "run")
            self.assertEqual({KIND: 3}, loaded.finished)
            self.assertEqual({KIND: {30: (100, 5000)}}, loaded.keys)
            # What the node learned since is not replaced
            ram_cache._install_in_node("run", model(finished=99))
            self.assertEqual(3, ram_cache._read_in_node("run")["finished"][KIND])

    def test_the_models_of_runs_that_ended_long_ago_are_removed(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ram_gate, "gate_folder", lambda: folder):
            old = ram_gate._weights_path(folder, "old")
            with open(old, "w") as weights:
                json.dump(model(), weights)
            os.utime(old, (1, 1))
            ram_cache._install_in_node("new", model())
            self.assertFalse(os.path.exists(old))
            self.assertTrue(os.path.exists(ram_gate._weights_path(folder, "new")))


class FakeCluster:
    """The nodes of a cluster for the thread that keeps the model: each one has the model of its gate folder."""

    def __init__(self, ids):
        self.nodes = {node: {} for node in ids}

    def keeper(self, initial):
        cluster = self
        keeper = ram_cache._Keeper.__new__(ram_cache._Keeper)
        import threading
        keeper.run_token, keeper.initial, keeper.sent = "run", initial, set()
        keeper.stopped, keeper._lock = threading.Event(), threading.Lock()
        keeper._nodes = lambda: [dict(NodeID=node) for node in cluster.nodes]

        def on_each(function, nodes, *args):
            results = []
            for node in nodes:
                if function is ram_cache._install_in_node:
                    known = cluster.nodes[node["NodeID"]]
                    cluster.nodes[node["NodeID"]] = ram_cache.merge([known, args[0]]) if known and args[1:] and args[1] \
                        else known or args[0]
                    results.append(None)
                else:
                    results.append(cluster.nodes[node["NodeID"]])
            return results

        keeper._on_each = on_each
        return keeper


class TestKeeper(unittest.TestCase):
    def test_the_nodes_that_join_get_the_model_once_and_what_they_learn_is_kept(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {ram_cache.RAM_MODEL_DIR_VARIABLE: folder}):
            ram_cache.write(model((100, 5000), 3))
            cluster = FakeCluster(["head", "node"])
            keeper = cluster.keeper(ram_cache.read())
            keeper.send()
            self.assertEqual(model((100, 5000), 3), cluster.nodes["node"])
            cluster.nodes["late"] = {}
            keeper.send()
            self.assertEqual(model((100, 5000), 3), cluster.nodes["late"])
            # The node learned: bigger rows and more of them
            cluster.nodes["node"] = model((100, 7000), 10, (4000, 5000, 7000))
            keeper.save()
            kept = ram_cache.read()
            self.assertEqual([100, 7000], kept["keys"][KIND]["30"])
            self.assertEqual(10, kept["finished"][KIND])
            self.assertEqual([4000, 5000, 7000], kept["samples"][KIND]["30"])

    def test_each_node_learns_what_the_others_learned(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {ram_cache.RAM_MODEL_DIR_VARIABLE: folder}):
            cluster = FakeCluster(["head", "node"])
            keeper = cluster.keeper({})
            cluster.nodes["head"] = model((100, 9000), 30, tuple(range(10)))   # the head ran many rows
            cluster.nodes["node"] = model((100, 6000), 2, (7000, 7500))          # the node only two
            keeper.save()
            self.assertEqual(30, cluster.nodes["node"]["finished"][KIND])
            self.assertEqual([100, 9000], cluster.nodes["node"]["keys"][KIND]["30"])
            self.assertIn(7500, cluster.nodes["node"]["samples"][KIND]["30"])
            self.assertIn(9, cluster.nodes["node"]["samples"][KIND]["30"])

    def test_a_node_that_learned_meanwhile_adds_what_it_is_given_to_what_it_knows(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ram_gate, "gate_folder", lambda: folder):
            ram_cache._install_in_node("run", model((100, 6000), 2, (7000,)))
            ram_cache._install_in_node("run", model((100, 9000), 30, (1, 2)), True)
            known = ram_cache._read_in_node("run")
            self.assertEqual(30, known["finished"][KIND])
            self.assertEqual([7000, 1, 2], known["samples"][KIND]["30"])

    def test_nothing_is_kept_if_the_nodes_know_nothing_new(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {ram_cache.RAM_MODEL_DIR_VARIABLE: folder}):
            cluster = FakeCluster(["head"])
            cluster.keeper({}).save()
            self.assertFalse(os.path.exists(ram_cache.cache_file()))

    def test_it_does_not_start_without_the_variable_or_ray(self):
        with mock.patch.dict(os.environ), mock.patch.object(ram_cache._Keeper, "current", None):
            os.environ.pop(ram_cache.RAM_MODEL_DIR_VARIABLE, None)
            ram_cache.start("run")
            self.assertIsNone(ram_cache._Keeper.current)


class TestClean(unittest.TestCase):
    def test_enb_clean_removes_the_kept_model_with_the_container_definition(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(enb, "user_config_dir", os.path.join(tmp, "config")):
            project = os.path.join(tmp, "project")
            os.makedirs(project)
            model_dir = os.path.join(enb._cli.project.project_run_dir(project), enb._cli.project.RAM_MODEL_DIR_NAME)
            os.makedirs(model_dir)
            with open(os.path.join(model_dir, ram_cache.FILE_NAME), "w") as kept:
                json.dump(model(), kept)
            with mock.patch.object(enb._cli.project, "find_engine", lambda engine=None: None):
                enb._cli.project.clean_project(project)
            self.assertFalse(os.path.exists(enb._cli.project.project_run_dir(project)))


if __name__ == "__main__":
    unittest.main()
