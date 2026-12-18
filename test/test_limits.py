#!/usr/bin/env python3
"""Tests of the limits that the user changes while a stage runs: their state, the gate of the nodes and the editor."""

import json
import os
import tempfile
import unittest
from unittest import mock

from test_all import options  # pylint: disable=unused-import

import enb
import enb._console.controls as controls
import enb.parallel._limits as limits
import enb.tables._ram_gate as ram_gate

from test_ram_gate import GateCase, request


class LimitsCase(unittest.TestCase):
    def setUp(self):
        saved = (limits.Limits.cpu, limits.Limits.memory, dict(limits.Limits.nodes))
        self.addCleanup(lambda: (setattr(limits.Limits, "cpu", saved[0]), setattr(limits.Limits, "memory", saved[1]),
                                 limits.Limits.nodes.clear(), limits.Limits.nodes.update(saved[2])))
        limits.Limits.cpu, limits.Limits.memory = None, None
        limits.Limits.nodes.clear()


class TestState(LimitsCase):
    def test_a_machine_has_its_own_limit_else_the_one_of_all_else_none(self):
        self.assertIsNone(limits.effective("cpu", "a"))
        limits.set_limit("cpu", 4)
        self.assertEqual(4, limits.effective("cpu", "a"))
        limits.set_limit("cpu", 2, "a")
        self.assertEqual((2, 4), (limits.effective("cpu", "a"), limits.effective("cpu", "b")))
        limits.set_limit("cpu", None, "a")
        self.assertEqual(4, limits.effective("cpu", "a"))
        with self.assertRaises(ValueError):
            limits.set_limit("disk", 1)

    def test_the_local_limits_do_not_pass_the_pool_nor_the_machine(self):
        name = limits.this_machine()
        self.assertIsNone(limits.local_workers(8))
        limits.set_limit("cpu", 20, name)
        self.assertEqual(8, limits.local_workers(8))
        limits.set_limit("cpu", 3, name)
        self.assertEqual(3, limits.local_workers(8))
        limits.set_limit("memory", 0.5)
        self.assertEqual(0.5, limits.local_memory_fraction())


class TestNodeFile(LimitsCase):
    def test_a_node_reads_what_the_head_wrote_for_its_run_only(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(ram_gate, "gate_folder", lambda: folder):
                limits._write_in_node("run-1", dict(cpu=2, memory=0.5))
            limits._Cache.read.clear()
            self.assertEqual(dict(cpu=2, memory=0.5), limits.read_in_node(folder, "run-1"))
            self.assertEqual(dict(cpu=None, memory=None), limits.read_in_node(folder, "run-2"))
            self.assertEqual(dict(cpu=None, memory=None), limits.read_in_node(os.path.join(folder, "none"), "run-1"))


class TestGate(GateCase):
    def live(self, **limits_in_node):
        limits._Cache.read.clear()
        with open(os.path.join(self.folder, limits.FILE_NAME), "w") as limits_file:
            json.dump(dict(limits_in_node, run="run"), limits_file)

    def ticket(self, **kwargs):
        ticket = super().ticket(**kwargs)
        ticket.request["live"] = True
        return ticket

    def setUp(self):
        super().setUp()
        os.makedirs(self.folder, exist_ok=True)
        patch = mock.patch.object(limits, "CACHE_SECONDS", 0.0)
        patch.start()
        self.addCleanup(patch.stop)

    def test_at_most_the_limit_of_rows_run_at_once_in_the_node(self):
        self.live(cpu=2, memory=None)
        first, second, third = (self.ticket(floor=None) for _ in range(3))
        self.assertIsNone(first.try_admit())
        self.assertIsNone(second.try_admit())
        self.assertEqual("turn", third.try_admit())
        second.release()
        self.assertIsNone(third.try_admit())
        self.live(cpu=1, memory=None)  # lowered while they run: no more start
        fourth = self.ticket(floor=None)
        self.assertEqual("turn", fourth.try_admit())
        self.live(cpu=None, memory=None)
        self.assertIsNone(fourth.try_admit())

    def test_the_memory_limit_leaves_free_the_rest_of_the_ram(self):
        self.learn(4 * 2 ** 30)
        running = self.ticket(floor=None)
        self.assertIsNone(running.try_admit())  # nothing limits it without a limit set
        self.available = 3 * 2 ** 30
        other = self.ticket(floor=None)
        self.assertIsNone(other.try_admit())
        other.release()
        self.live(cpu=None, memory=0.5)  # 8 GiB of the 16 may be used: 8 GiB must stay available, and 3 are
        other = self.ticket(floor=None)
        self.assertEqual("memory", other.try_admit())


class TestEditor(LimitsCase):
    MACHINES = [dict(name="a", cpus=8, total_cpus=8), dict(name="b", cpus=4, total_cpus=16)]

    def setUp(self):
        super().setUp()
        self.addCleanup(controls.close_editor, False)
        patch = mock.patch.object(limits, "publish")
        self.publish = patch.start()
        self.addCleanup(patch.stop)

    def press(self, *names):
        for name in names:
            self.assertTrue(controls.handle_key(name))

    def test_the_cpu_limit_of_all_the_machines_or_one_is_chosen_with_the_arrows(self):
        controls.open_editor("cpu", self.MACHINES)
        self.assertEqual(["all machines", "a", "b"], [t["name"] for t in controls.Editor.targets])
        self.assertEqual([16, 8, 4], [t["current"] for t in controls.Editor.targets])
        self.press("left", "left", "down", "left", "down", "right", "right")
        self.assertEqual([14, 7, 6], [t["value"] for t in controls.Editor.targets])
        self.press("\r")
        self.assertFalse(controls.editing())
        self.assertEqual(14, limits.get("cpu"))
        self.assertEqual((7, 6), (limits.get("cpu", "a"), limits.get("cpu", "b")))

    def test_escape_changes_nothing_and_the_editor_takes_all_the_keys(self):
        controls.open_editor("memory", self.MACHINES)
        self.assertEqual(0.9, round(controls.Editor.targets[0]["value"], 2))
        self.press("left", "x", "tab")
        self.assertEqual(0.85, round(controls.Editor.targets[0]["value"], 2))
        self.press("\x1b")
        self.assertFalse(controls.editing())
        self.assertIsNone(limits.get("memory"))

    def test_the_value_of_all_the_machines_replaces_the_one_of_each(self):
        limits.set_limit("cpu", 3, "a")
        controls.open_editor("cpu", self.MACHINES)
        self.press("left", "\r")
        self.assertEqual((15, None), (limits.get("cpu"), limits.get("cpu", "a")))

    def test_the_keys_open_and_close_the_editors_and_the_limits_are_sent_to_the_nodes(self):
        with mock.patch.object(controls, "open_editor", wraps=controls.open_editor) as opened:
            controls.Editor.kind = None
            with mock.patch("enb._console.settings.last_nodes", self.MACHINES):
                self.press("f5")
            self.assertEqual("cpu", controls.Editor.kind)
            self.press("f5")
            self.assertFalse(controls.editing())
        controls.open_editor("memory", self.MACHINES)
        self.press("left", "\r")
        with mock.patch("threading.Thread") as thread:
            controls.open_editor("memory", self.MACHINES)
            self.press("left", "\r")
        self.assertTrue(thread.called)

    def test_the_memory_limit_cannot_pass_the_ram_and_swap_of_each_machine(self):
        machines = [dict(name="a", usage=dict(ram_total=100, swap_total=50)), dict(name="b", usage=dict(ram_total=100, swap_total=0))]
        controls.open_editor("memory", machines)
        self.assertEqual([1.5, 1.5, 1.0], [t["maximum"] for t in controls.Editor.targets])
        controls.Editor.selected = 2
        self.press(*["right"] * 5)
        self.assertEqual(1.0, controls.Editor.targets[2]["value"])  # b has no swap
        controls.Editor.selected = 1
        self.press(*["right"] * 20)
        self.assertEqual(1.5, controls.Editor.targets[1]["value"])
        self.assertIn("at most 150%", controls.editor_lines(80, 5)[2].plain)
        self.assertEqual(1.5, limits.max_memory(100, 50))
        self.assertEqual(1.0, limits.max_memory(100, 0))

    def test_the_editor_is_drawn_in_the_place_of_the_log(self):
        controls.open_editor("cpu", self.MACHINES)
        rows = [row.plain for row in controls.editor_lines(80, 5)]
        self.assertEqual(5, len(rows))
        self.assertTrue(rows[0].startswith("CPU limit") and rows[0].endswith("Esc cancel"))
        self.assertTrue(rows[1].startswith("▶ all machines") and "16 CPUs" in rows[1])
        self.press("down", "left")
        rows = [row.plain for row in controls.editor_lines(80, 5)]
        self.assertTrue(rows[2].startswith("▶ a") and "7 CPUs" in rows[2] and "(now 8 CPUs)" in rows[2], rows[2])


class TestWhatTheBoxShows(LimitsCase):
    def test_the_reserved_part_follows_the_memory_limit(self):
        import enb._console.reporting as reporting  # pylint: disable=import-outside-toplevel
        self.assertEqual({"ram": 0.5, "swap": 1.0}, reporting.reserved_for_fraction(0.5, 100, 50))
        self.assertEqual({"ram": 0.5}, reporting.reserved_for_fraction(0.5, 100, None))
        self.assertEqual({"swap": 0.5}, reporting.reserved_for_fraction(1.25, 100, 50))  # 25 of the 50 of swap
        self.assertEqual({}, reporting.reserved_for_fraction(2.0, 100, 50))
        self.assertEqual({}, reporting.reserved_for_fraction(0, 100, 50))

    def test_the_settings_rows_show_the_limits_set_while_the_stage_runs(self):
        import enb._console.boxes as boxes  # pylint: disable=import-outside-toplevel
        from test_boxes import settings_data  # pylint: disable=import-outside-toplevel
        before = dict(boxes._setting_rows(settings_data()))
        limits.set_limit("cpu", 6)
        limits.set_limit("memory", 0.75)
        limits.set_limit("memory", 0.5, "a")
        rows = dict(boxes._setting_rows(settings_data()))
        self.assertEqual("6 CPUs", rows["cpu limit"])
        self.assertEqual("75% · some machines differ", rows["mem limit"])
        self.assertNotEqual(before["mem limit"], rows["mem limit"])


if __name__ == "__main__":
    unittest.main()
