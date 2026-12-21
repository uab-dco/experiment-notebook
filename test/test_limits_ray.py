#!/usr/bin/env python3
"""Tests of the limits that the user changes while a stage runs, with a real ray cluster of two nodes in this machine
(see limits_ray_cluster.py): the limits that the head sends to the nodes change how many rows run at once in each one.
Skipped if ray is not installed or the cluster cannot start."""

import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest

from test_all import options  # pylint: disable=unused-import

import enb

#: Seconds that the cluster may take to start and compute the rows
TIMEOUT_SECONDS = 240


def running_at_once(rows, ip, since, until):
    """The most rows of the node `ip` that were running at once from `since` to `until`."""
    events = sorted([(row["start"], 1) for row in rows if row["ip"] == ip]
                    + [(row["end"], -1) for row in rows if row["ip"] == ip])
    most = running = 0
    for when, change in events:
        running += change
        if since <= when < until:
            most = max(most, running)
    return most


@unittest.skipIf(importlib.util.find_spec("ray") is None, "ray is not installed")
class TestLimitsWithRay(unittest.TestCase):
    result = None

    @classmethod
    def setUpClass(cls):
        here = os.path.dirname(os.path.abspath(__file__))
        cls.work = tempfile.TemporaryDirectory(prefix="enb_limits_ray_")
        path = os.path.join(cls.work.name, "result.json")
        environment = dict(os.environ, PYTHONPATH=os.pathsep.join(
            [os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__))), here]
            + [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]))
        process = subprocess.Popen([sys.executable, os.path.join(here, "limits_ray_cluster.py"), path, cls.work.name],
                                   cwd=cls.work.name, env=environment, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, start_new_session=True)
        try:
            output, _ = process.communicate(timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.send_signal(signal.SIGTERM)  # it stops the processes of its cluster
            output, _ = process.communicate(timeout=60)
        if os.path.exists(path):
            with open(path) as result:
                cls.result = json.load(result)
        cls.output = output

    @classmethod
    def tearDownClass(cls):
        cls.work.cleanup()

    def setUp(self):
        if self.result is None:
            self.skipTest(f"the ray cluster of two nodes could not run in this machine: {self.output[-2000:]}")

    def most(self, phase, ip):
        """The most rows that ran at once in the node `ip` in the phase of that position, from one row after it began
        (rows that were running when the limits changed go on)."""
        phases, rows = self.result["phases"], self.result["rows"]
        since = phases[phase]["began"] + 1.2 * 0.5
        until = phases[phase + 1]["set"] if phase + 1 < len(phases) else self.result["ended"]
        return running_at_once(rows, ip, since, until)

    def test_the_limits_sent_to_the_nodes_change_how_many_rows_run_in_each(self):
        head, node = self.result["head"], self.result["node"]
        self.assertGreater(self.most(1, head), 1)
        self.assertEqual(1, self.most(1, node))  # cpu limit of 1 in the node only
        self.assertEqual((2, 2), (self.most(2, head), self.most(2, node)))  # 2 in all, raised in the node
        self.assertEqual(1, self.most(3, node))  # the memory limit of 5% of the RAM: one row at a time
        self.assertGreater(self.most(3, head), 1)
        self.assertGreater(self.most(4, node), 1)  # nothing limits them any more


if __name__ == "__main__":
    unittest.main()
