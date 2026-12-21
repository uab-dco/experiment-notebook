#!/usr/bin/env python3
"""`cohort:` filters in the datasets column of a cluster file."""
import json
import os
import tempfile
import unittest
from unittest import mock

from test_all import options
import enb


class TestCohortFilters(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        for name in ("scene.raw", "mask.raw", "other.raw"):
            with open(os.path.join(self.folder.name, name), "w") as file:
                file.write("x")
        self.data = enb.Dataset(self.folder.name, cohorts={"scenes": "scene*", "masks": "mask*"})
        enb.parallel._ray._cohort_files.clear()

    def path(self, name):
        return os.path.join(self.folder.name, name)

    def test_filters(self):
        self.assertEqual("cohort:scenes|masks", enb.parallel._ray.normalized_pattern(" cohort:scenes|masks "))
        for wrong in ("cohort:", "cohort:a|", "raw|cohort:a"):
            with self.assertRaises(ValueError):
                enb.parallel._ray.normalized_pattern(wrong)

    def test_rows_go_to_the_nodes_of_their_cohort(self):
        filters = [dict(node_ip="a", pattern="cohort:scenes"), dict(node_ip="b", pattern="cohort:scenes|masks")]
        with mock.patch.dict(os.environ, {enb.parallel._ray.CLUSTER_FILTERS_VARIABLE: json.dumps(filters)}):
            self.assertIsNone(enb.parallel._ray.row_resources((self.path("scene.raw"), "task")))  # both nodes
            self.assertEqual(["enb_grp_2"], list(enb.parallel._ray.row_resources(self.path("mask.raw"))))  # node b
            self.assertEqual(["enb_grp_0"], list(enb.parallel._ray.row_resources(self.path("other.raw"))))  # the head


if __name__ == "__main__":
    unittest.main()
