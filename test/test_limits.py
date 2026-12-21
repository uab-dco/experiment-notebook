#!/usr/bin/env python3
"""Tests of the limits that the user changes while a stage runs: their state, the gate of the nodes and the editor."""

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from test_all import options  # pylint: disable=unused-import

import enb
import enb._console.controls as controls
import enb._console.progress
import enb.parallel._limits as limits
import enb.tables._ram_gate as ram_gate

from test_ram_gate import GateCase, request


@contextlib.contextmanager
def cpu_limit(value):
    """The `cpu_limit` option is `value` while the block runs."""
    saved = enb.config.options.cpu_limit
    enb.config.options.cpu_limit = value
    try:
        yield
    finally:
        enb.config.options.cpu_limit = saved


class LimitsCase(unittest.TestCase):
    def setUp(self):
        saved = (limits.Limits.cpu, limits.Limits.memory, dict(limits.Limits.nodes), limits.Limits.aggressiveness)
        self.addCleanup(lambda: (setattr(limits.Limits, "cpu", saved[0]), setattr(limits.Limits, "memory", saved[1]),
                                 setattr(limits.Limits, "aggressiveness", saved[3]),
                                 limits.Limits.nodes.clear(), limits.Limits.nodes.update(saved[2])))
        limits.Limits.cpu, limits.Limits.memory, limits.Limits.aggressiveness = None, None, None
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
            self.assertEqual(dict(cpu=2, memory=0.5, aggressiveness=None), limits.read_in_node(folder, "run-1"))
            self.assertEqual(dict(cpu=None, memory=None, aggressiveness=None), limits.read_in_node(folder, "run-2"))
            self.assertEqual(dict(cpu=None, memory=None, aggressiveness=None), limits.read_in_node(os.path.join(folder, "none"), "run-1"))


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
        # at most what may run in each machine: b has 16 CPUs, but 4 for the rows (its cpu_limit, or those of the pool)
        self.assertEqual([8, 8, 4], [t["current"] for t in controls.Editor.targets])
        self.press("left", "left", "down", "left", "down", "left", "right", "right")
        self.assertEqual([6, 7, 4], [t["value"] for t in controls.Editor.targets])
        self.press("\r")
        self.assertFalse(controls.editing())
        self.assertEqual(6, limits.get("cpu"))
        self.assertEqual((7, None), (limits.get("cpu", "a"), limits.get("cpu", "b")))  # b was not changed

    def test_the_aggressiveness_of_the_ram_gate_is_changed_in_steps_per_machine_with_f8(self):
        with mock.patch("enb._console.settings.last_nodes", self.MACHINES):
            self.press("f8")
        self.assertEqual("aggressiveness", controls.Editor.kind)
        self.assertEqual(["all machines", "a", "b"], [t["name"] for t in controls.Editor.targets])
        self.assertEqual(0.0, controls.Editor.targets[0]["value"])  # the default is conservative
        self.press("right", "right", "right", "down", "left", "down", "right", "right", "\r")
        self.assertFalse(controls.editing())
        self.assertEqual(0.3, limits.get("aggressiveness"))
        self.assertEqual((None, 0.2), (limits.get("aggressiveness", "a"), limits.get("aggressiveness", "b")))  # a was not changed
        self.assertEqual(dict(cpu=None, memory=None, aggressiveness=0.2), limits.node_limits("b"))
        self.assertEqual("0.3", controls.value_text("aggressiveness", 0.3))
        self.assertIn("F8", [key for key, _ in controls.shortcuts()])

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
        self.assertEqual((7, None), (limits.get("cpu"), limits.get("cpu", "a")))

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
        self.assertTrue(rows[1].startswith("▶ all machines") and "8 CPUs" in rows[1] and "at most 8 CPUs" in rows[1])
        self.assertIn("at most 4 CPUs", rows[3])
        self.press("down", "left")
        rows = [row.plain for row in controls.editor_lines(80, 5)]
        self.assertTrue(rows[2].startswith("▶ a") and "7 CPUs" in rows[2] and "(now 8 CPUs)" in rows[2], rows[2])


class TestEditorBounds(TestEditor):
    def test_the_cpus_of_a_machine_are_at_most_what_may_run_there(self):
        # a node with a cpu_limit of 6 in the cluster CSV: ray has 6 CPUs there, whatever the limit that the box shows now
        machines = [dict(name="a", cpus=2, total_cpus=16, max_cpus=6), dict(name="b", cpus=12, total_cpus=12)]
        limits.set_limit("cpu", 2, "a")
        controls.open_editor("cpu", machines)
        self.assertEqual([(12, 12), (6, 2), (12, 12)], [(t["maximum"], t["current"]) for t in controls.Editor.targets])
        controls.Editor.selected = 1
        self.press(*["right"] * 10)
        self.assertEqual(6, controls.Editor.targets[1]["value"])
        self.assertIn("at most 6 CPUs", controls.editor_lines(80, 4)[2].plain)

    def test_the_local_machine_without_a_box_is_the_pool(self):
        with mock.patch("enb._console.settings.last_nodes", []), cpu_limit(3):
            controls.open_editor("cpu")
        most = max(os.cpu_count() or 1, 3)  # over the cpu_limit of the options, up to the CPUs of the machine
        self.assertEqual([most, most], [t["maximum"] for t in controls.Editor.targets])

    def test_the_box_shows_at_most_what_may_run(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(2)
        reporter.progress.max_jobs, reporter.progress.running_jobs = 4, 1
        with mock.patch("os.cpu_count", return_value=16):
            limits.set_limit("cpu", 50, limits.this_machine())  # more than the CPUs of the machine
            machine = enb._console.progress.machine_nodes(reporter)[0]
            self.assertEqual((16, 16), (machine["cpus"], machine["max_cpus"]))
            limits.set_limit("cpu", 9, limits.this_machine())  # more than the cpu_limit (4): allowed
            self.assertEqual(9, enb._console.progress.machine_nodes(reporter)[0]["cpus"])
            self.assertEqual(9, reporter.progress.jobs_allowed())
        limits.set_limit("cpu", 2, limits.this_machine())
        self.assertEqual(2, enb._console.progress.machine_nodes(reporter)[0]["cpus"])

    def test_the_memory_limit_of_a_machine_starts_from_its_cluster_csv_value(self):
        usage = dict(ram_total=100, swap_total=100)
        machines = [dict(name="a", usage=usage, ram_floor=0.1), dict(name="b", usage=usage, ram_floor=0.67),
                    dict(name="c", usage=usage, ram_floor=None)]
        with mock.patch.object(controls, "_memory_default", return_value=0.0):  # unlimited by the options
            controls.open_editor("memory", machines)
            self.assertEqual([0, 0.9, 0.33, 0], [t["current"] for t in controls.Editor.targets])
            self.assertIn("90%", controls.editor_lines(80, 5)[2].plain)
            self.assertIn("33%", controls.editor_lines(80, 5)[3].plain)
            self.assertIn("unlimited", controls.editor_lines(80, 5)[4].plain)
            # what the user sets for a machine is above the csv value
            limits.set_limit("memory", 0.5, "a")
            controls.open_editor("memory", machines)
            self.assertEqual(0.5, controls.Editor.targets[1]["current"])

    def test_an_unlimited_memory_can_be_limited_and_unlimited_again(self):
        machines = [dict(name="a", usage=dict(ram_total=100, swap_total=0))]
        with mock.patch.object(controls, "_memory_default", return_value=0.0):
            controls.open_editor("memory", machines)
            self.assertEqual([0, 0], [t["current"] for t in controls.Editor.targets])
            self.assertIn("unlimited", controls.editor_lines(80, 3)[1].plain)
            self.press("left")  # the central default, not the end of the range
            self.assertEqual(limits.START_MEMORY, controls.Editor.targets[0]["value"])
            self.press("left")
            self.assertEqual(0.85, controls.Editor.targets[0]["value"])
            self.press("\r")
            self.assertEqual(0.85, limits.get("memory"))
            controls.open_editor("memory", machines)
            self.press("right")  # the default again, from a limit of 85%: 90%
            self.assertEqual(0.9, controls.Editor.targets[0]["value"])
            self.press("right", "right", "right")  # the most, then past it: unlimited, as the options say
            self.assertEqual(0, controls.Editor.targets[0]["value"])
            self.press("\r")
            self.assertIsNone(limits.get("memory"))
        controls.open_editor("memory", machines)  # with a memory_limit, the most is the end
        self.press(*["right"] * 30)
        self.assertEqual(1.0, controls.Editor.targets[0]["value"])

    def test_the_editor_fits_in_few_rows_with_many_machines(self):
        import rich.console  # pylint: disable=import-outside-toplevel
        machines = [dict(name=f"node{i:02d}", cpus=8, total_cpus=8) for i in range(12)]
        console = rich.console.Console(width=60, color_system=None)
        for width in (30, 60):
            for rows in range(2, 7):
                for selected in (0, 5, 12):
                    controls.open_editor("cpu", machines)
                    controls.Editor.selected = selected
                    lines = controls.editor_lines(width, rows)
                    self.assertEqual(rows, len(lines))
                    rendered = [console.render_lines(line, console.options.update(width=width, height=1), pad=True)[0]
                                for line in lines]
                    texts = ["".join(segment.text for segment in line) for line in rendered]
                    self.assertTrue(all(len(text) == width for text in texts), texts)
                    self.assertEqual(1, sum("▶" in text for text in texts), texts)  # the selected one is always seen
                    self.assertIn(f"{selected + 1}/13", texts[0])  # not all fit: which one it is
                    if width == 60:
                        self.assertIn("Esc cancel", texts[0])

    def test_the_editor_says_when_the_nodes_cannot_apply_the_limits(self):
        controls.open_editor("cpu", self.MACHINES)
        self.assertNotIn("ram_gate", controls.editor_lines(120, 3)[0].plain)
        saved = enb.tables._ram_budget.tuning.ram_gate
        self.addCleanup(setattr, enb.tables._ram_budget.tuning, "ram_gate", saved)
        enb.tables._ram_budget.tuning.ram_gate = False
        with mock.patch("enb.parallel._ray.is_ray_enabled", return_value=True):
            self.assertIn("the RAM gate is off", controls.editor_lines(120, 3)[0].plain)

    def test_the_editor_replaces_the_log_also_outside_the_box(self):
        import io  # pylint: disable=import-outside-toplevel
        import rich.console  # pylint: disable=import-outside-toplevel
        import enb._console.screen as screen  # pylint: disable=import-outside-toplevel
        scr = screen.Screen()
        controls.open_editor("cpu", self.MACHINES)
        for height in (4, 8, 30):
            console = rich.console.Console(file=io.StringIO(), force_terminal=False, width=100, height=height,
                                           color_system=None)
            console.print(screen._ScreenView(scr), end="")
            frame = console.file.getvalue().splitlines()
            self.assertEqual(height, len(frame))
            self.assertTrue(any("CPU limit" in line for line in frame), frame)


class TestGateOfTheNodes(LimitsCase):
    def test_rows_handed_back_go_to_the_node_with_room_under_its_limit(self):
        nodes = [dict(node_id="A", name="a", cpus=8, running=2), dict(node_id="B", name="b", cpus=4, running=1)]
        restarted = []
        deferred = ram_gate.RowDeferred("B")
        with mock.patch("enb.parallel.get_completed_pending_ids", lambda ids, timeout: (list(ids), [])), \
                mock.patch.object(ram_gate, "_deferred", lambda row_id: deferred if row_id == "row" else None), \
                mock.patch("enb.parallel._ray.nodes_snapshot", lambda: nodes):
            limits.set_limit("cpu", 2, "a")  # a has 6 free CPUs for ray, but the user leaves it 2, both in use
            ram_gate.wait_for_rows(["row"], restart=lambda position, deferrals, node: restarted.append(node) or "again")
            self.assertEqual([None], restarted)  # no other node has room: any node
            limits.set_limit("cpu", None, "a")
            restarted.clear()
            ram_gate.wait_for_rows(["row"], restart=lambda position, deferrals, node: restarted.append(node) or "again")
            self.assertEqual(["A"], restarted)

    def test_each_node_can_have_its_own_gate_folder(self):
        with mock.patch.dict(os.environ, {ram_gate.GATE_FOLDER_VARIABLE: "/somewhere/gate"}):
            self.assertEqual("/somewhere/gate", ram_gate.gate_folder())
        with mock.patch.dict(os.environ, {ram_gate.GATE_FOLDER_VARIABLE: ""}):
            self.assertTrue(os.path.basename(ram_gate.gate_folder()).startswith("enb_ram_gate_"))


class TestNodesThatJoinLater(LimitsCase):
    def test_the_limits_are_sent_again_when_a_node_joins_if_any_is_set(self):
        import types  # pylint: disable=import-outside-toplevel
        alive = [dict(NodeID="A", Alive=True)]
        fake_ray = types.SimpleNamespace(is_initialized=lambda: True, nodes=lambda: alive)
        self.addCleanup(setattr, limits._Published, "nodes", set(limits._Published.nodes))
        limits._Published.nodes = {"A"}
        with mock.patch.dict(sys.modules, {"ray": fake_ray}), mock.patch.object(limits, "publish") as publish:
            self.assertTrue(limits.watch_once("run"))
            alive.append(dict(NodeID="B", Alive=True))
            self.assertTrue(limits.watch_once("run"))
            publish.assert_not_called()  # nothing set: a node without the file has no limits either
            limits.set_limit("cpu", 2, "b")
            self.assertTrue(limits.watch_once("run"))
            publish.assert_called_once_with("run")
            fake_ray.is_initialized = lambda: False
            self.assertFalse(limits.watch_once("run"))  # the stage ended


class TestLimitsOfAProcess(LimitsCase):
    def test_a_new_table_of_the_stage_keeps_them_and_a_new_stage_starts_from_the_options(self):
        limits.set_limit("cpu", 2, limits.this_machine())
        limits.set_limit("memory", 0.5)
        with cpu_limit(8):
            cap, target = enb.tables.Table(index="i")._live_limits()
        self.assertEqual(2, cap)
        self.assertAlmostEqual(enb.tables._ram_budget.MemoryMeter().target(0.5), target, delta=2 ** 30)
        # each stage is a process of its own: what was set in this one is not in it
        code = ("import enb.parallel._limits as l; import enb.tables; "
                "print(l.Limits.cpu, l.Limits.memory, l.Limits.nodes, enb.tables.Table(index='i')._live_limits())")
        output = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                                cwd=os.path.dirname(os.path.abspath(__file__)),
                                env=dict(os.environ, PYTHONPATH=os.pathsep.join(
                                    [os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__)))] +
                                    [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p])))
        self.assertIn("None None {} (None, None)", output.stdout + output.stderr)


class RealRows(enb.Table):
    """Rows that sleep ROW_SECONDS and write when they start and end in the file LOG_VARIABLE of the environment."""
    ROW_SECONDS = 0.3
    LOG_VARIABLE = "ENB_TEST_LIMITS_LOG"

    def column_value(self, index, row):
        start = time.time()
        time.sleep(self.ROW_SECONDS)
        with open(os.environ[self.LOG_VARIABLE], "a") as log:
            log.write(f"{start} {time.time()}\n")
        return index


class TestRealRowsOfTheLocalPool(LimitsCase):
    """Real rows in the processes of the local pool, with the CPU limit changed while they run."""

    @staticmethod
    def running_at_once(spans, since, until):
        """The most rows that were running at once from `since` to `until`."""
        events = sorted([(start, 1) for start, _ in spans] + [(end, -1) for _, end in spans])
        most = running = 0
        for when, change in events:
            running += change
            if since <= when < until:
                most = max(most, running)
        return most

    def test_the_cpu_limit_applies_to_the_rows_that_start_after_it(self):
        pool = min(6, os.cpu_count() or 1)
        if pool < 4:
            self.skipTest("this machine has fewer than 4 CPUs")
        for ram_fraction in (0.9, 0):
            with tempfile.TemporaryDirectory() as folder, cpu_limit(pool), \
                    mock.patch.dict(os.environ, {RealRows.LOG_VARIABLE: os.path.join(folder, "rows.log")}):
                log = os.environ[RealRows.LOG_VARIABLE]
                limits.Limits.nodes.clear()
                changes = []

                def spans():
                    try:
                        with open(log) as rows:
                            return [tuple(map(float, line.split())) for line in rows if line.strip()]
                    except OSError:
                        return []

                def change():  # once rows run, the limit goes down to 2; later it is removed
                    deadline = time.time() + 60
                    for done, value in ((pool, 2), (pool + 12, None)):
                        while len(spans()) < done and time.time() < deadline:
                            time.sleep(0.02)
                        limits.set_limit("cpu", value, limits.this_machine())
                        changes.append(time.time())

                thread = threading.Thread(target=change, daemon=True)
                thread.start()
                table = RealRows(index="i", csv_support_path=os.path.join(folder, "t.csv"), ram_fraction=ram_fraction)
                table.get_df(target_indices=list(range(4 * pool + 24)))
                thread.join(10)
                rows = spans()
                self.assertEqual(4 * pool + 24, len(rows))
                self.assertEqual(2, len(changes))
                # the rows that run when the limit is set end, and those that were already handed to the pool (a few more
                # than its processes) start and end: then at most 2 run at once
                limited = self.running_at_once(rows, changes[0] + 2.5 * RealRows.ROW_SECONDS, changes[1])
                self.assertEqual(2, limited, (ram_fraction, rows, changes))
                self.assertGreater(self.running_at_once(rows, changes[1] + 1.5 * RealRows.ROW_SECONDS, time.time()), 2,
                                   ram_fraction)


class TestRaisingOverTheCpuLimit(TestRealRowsOfTheLocalPool):
    def test_the_cpu_limit_applies_to_the_rows_that_start_after_it(self):
        pass  # (tested by the parent)

    def test_the_limit_can_be_raised_over_the_cpu_limit_of_the_options(self):
        if (os.cpu_count() or 1) < 4:
            self.skipTest("this machine has fewer than 4 CPUs")
        with tempfile.TemporaryDirectory() as folder, cpu_limit(2), \
                mock.patch.dict(os.environ, {RealRows.LOG_VARIABLE: os.path.join(folder, "rows.log")}):
            log = os.environ[RealRows.LOG_VARIABLE]
            enb.parallel.shutdown_pool()  # one of 2 processes is made
            changes = []

            def change():
                deadline = time.time() + 60
                while time.time() < deadline and not (os.path.exists(log) and os.path.getsize(log)):
                    time.sleep(0.02)
                limits.set_limit("cpu", 4, limits.this_machine())
                changes.append(time.time())

            thread = threading.Thread(target=change, daemon=True)
            thread.start()
            table = RealRows(index="i", csv_support_path=os.path.join(folder, "t.csv"))
            table.get_df(target_indices=list(range(40)))
            thread.join(10)
            with open(log) as rows_file:
                rows = [tuple(map(float, line.split())) for line in rows_file if line.strip()]
            self.assertEqual(40, len(rows))
            self.assertEqual(4, self.running_at_once(rows, changes[0] + 2.5 * RealRows.ROW_SECONDS, time.time()))
        enb.parallel.shutdown_pool()


class TestWhatTheBoxShows(LimitsCase):
    def test_the_reserved_part_follows_the_memory_limit(self):
        import enb._console.reporting as reporting  # pylint: disable=import-outside-toplevel
        self.assertEqual({"ram": 0.5, "swap": 1.0}, reporting.reserved_for_fraction(0.5, 100, 50))
        self.assertEqual({"ram": 0.5}, reporting.reserved_for_fraction(0.5, 100, None))
        self.assertEqual({"swap": 0.5}, reporting.reserved_for_fraction(1.25, 100, 50))  # 25 of the 50 of swap
        self.assertEqual({}, reporting.reserved_for_fraction(2.0, 100, 50))
        self.assertEqual({}, reporting.reserved_for_fraction(0, 100, 50))


if __name__ == "__main__":
    unittest.main()
