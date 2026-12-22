#!/usr/bin/env python3
"""Unit tests for the enb's ray subsystem.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2021/08/18"

import importlib.util
import unittest
from unittest import mock
import enb
import time

class TestRay(unittest.TestCase):
    if enb.parallel.is_ray_enabled():
        def test_ray_is_automatically_started(self):
            try:
                import ray
            except ImportError:
                print("ray not installed: skipping")
                
            enb.parallel.init()
            assert ray.is_initialized()

        def test_progress_run(self):
            try:
                import ray
            except ImportError:
                print("ray not installed: skipping")
                
            self.test_ray_is_automatically_started()

            sleep_time = 0.5

            @ray.remote
            def wait_a(_):
                time.sleep(sleep_time)

            @ray.remote
            def wait_b(_):
                time.sleep(sleep_time / 2)

            target_ids = [wait_a.remote(ray.put(_)) for _ in range(5)] \
                         + [wait_b.remote(ray.put(_)) for _ in range(5)]

            pg = enb.parallel.ProgressiveGetter(id_list=target_ids, iteration_period=0.6)

            for i, _ in enumerate(pg):
                assert len(pg.completed_ids) < len(target_ids)
                assert i < 10, pg

            # All ids should be immediately ready after iterating the ProgressiveGet instance
            ray.get(target_ids, timeout=0)
    else:
        def test_skip(self):
            enb.logger.verbose("Skipping ray test because a ray ssh cluster is not selected.")


@unittest.skipUnless(importlib.util.find_spec("ray"), "ray is not installed")
class TestAutoscalerOutput(unittest.TestCase):
    """The status that the ray autoscaler prints in the driver is a debug message, not part of the screen of the experiment."""

    def test_autoscaler_lines_go_to_the_debug_level_and_the_rest_to_ray(self):
        import ray._private.worker as ray_worker
        original = ray_worker.print_to_stdstream
        seen = []
        ray_worker.print_to_stdstream = lambda data, ignore_prefix: seen.append(data["lines"])
        self.addCleanup(setattr, ray_worker, "print_to_stdstream", original)
        enb.parallel._ray.route_autoscaler_output_to_debug()
        enb.parallel._ray.route_autoscaler_output_to_debug()  # twice does not wrap twice
        debug = []
        with mock.patch.object(enb.parallel._ray.logger, "debug", debug.append):
            ray_worker.print_to_stdstream(dict(pid="autoscaler", lines=["Pending Demands:", " (none)"]), False)
            ray_worker.print_to_stdstream(dict(pid=1234, lines=["hello"]), False)
        self.assertEqual([["hello"]], seen)
        self.assertEqual(["ray autoscaler: Pending Demands:", "ray autoscaler:  (none)"], debug)


if __name__ == '__main__':
    unittest.main()
