#!/usr/bin/env python3
"""Tests for the node-wide admission of rows (enb.tables._ram_gate), with simulated memory: no test fills the RAM.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/14"

import contextlib
import gc
import json
import os
import pickle
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import enb
import enb.tables._ram_budget
import enb.tables._ram_gate as ram_gate
from enb.config import options

GB = 2 ** 30
MB = 2 ** 20


@contextlib.contextmanager
def option(name, value):
    """Set an option of enb (or one of the internal values of the dispatch) while the block runs."""
    holder = enb.tables._ram_budget.tuning if hasattr(enb.tables._ram_budget.tuning, name) else options
    previous = getattr(holder, name)
    setattr(holder, name, value)
    try:
        yield
    finally:
        setattr(holder, name, previous)


@contextlib.contextmanager
def nothing_logged(case):
    """A context where `case` fails if anything is logged, at any level."""
    gc.collect()  # a table of another test that is collected meanwhile warns that its get_df was never called
    with contextlib.ExitStack() as stack:
        calls = [stack.enter_context(mock.patch.object(enb.logger, name))
                 for name in ("core", "error", "warn", "message", "verbose", "info", "debug")]
        yield
    for call in calls:
        call.assert_not_called()


def request(kind="kind", size=0, floor=0.1, run="run", min_scale=1.0, percentile=100.0, evict=False, **more):
    return dict(floor=floor, kind=kind, size=size, run=run, min_scale=min_scale, percentile=percentile, evict=evict, **more)


class GateCase(unittest.TestCase):
    """A gate in a temporary folder, on a node of 16 GB with `self.available` bytes available."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="test_ram_gate_")
        self.addCleanup(directory.cleanup)
        self.folder = os.path.join(directory.name, "gate")
        self.available, self.shm = 10 * GB, (8 * GB, 8 * GB)
        for name, replacement in (("gate_folder", lambda: self.folder),
                                  ("_node_memory", lambda: (self.available, 16 * GB)),
                                  ("_shm_usage", lambda: self.shm),
                                  ("POLL_SECONDS", (0.01, 0.02))):
            patch = mock.patch.object(ram_gate, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)
        # The swap of the node: not busy unless a test says so (`swap_rate` bytes/s; `swapping` seconds that it has been over the limit)
        self.swap_rate, self.swapping = None, 0.0
        for name, replacement in (("swap_activity", lambda now=None: self.swap_rate),
                                  ("swapping_for", lambda now=None: self.swapping)):
            patch = mock.patch.object(ram_gate, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)
        self.tickets = []
        self.addCleanup(lambda: [ticket.release() for ticket in self.tickets])

    def ticket(self, **kwargs):
        ticket = ram_gate.Ticket(request(**kwargs))
        self.tickets.append(ticket)
        return ticket

    def learn(self, footprint, kind="kind", size=0):
        """A row of this kind finishes, having needed `footprint` bytes."""
        ticket = self.ticket(kind=kind, size=size, floor=0)
        self.assertIsNone(ticket.try_admit())
        ticket.footprint = footprint
        ticket.release()

    def later(self, seconds):
        """A context where the gate sees that many seconds more."""
        now = time.monotonic() + seconds
        return mock.patch.object(ram_gate.time, "monotonic", return_value=now)


class TestFloor(unittest.TestCase):
    def test_the_floor_follows_ram_fraction_and_the_options(self):
        with option("ram_gate", True), option("ram_gate_floor", None):
            self.assertAlmostEqual(0.1, ram_gate.floor_fraction(0.9))
            self.assertAlmostEqual(0.4, ram_gate.floor_fraction(0.6))
            self.assertEqual(0, ram_gate.floor_fraction(1.0))
            self.assertEqual(0, ram_gate.floor_fraction(1.5))  # the swap is meant to be used
            self.assertIsNone(ram_gate.floor_fraction(0))  # no limits
        with option("ram_gate", True), option("ram_gate_floor", 0.25):
            self.assertEqual(0.25, ram_gate.floor_fraction(0.9))
            self.assertEqual(0.25, ram_gate.floor_fraction(1.5))
            self.assertIsNone(ram_gate.floor_fraction(0))
        with option("ram_gate", False):
            self.assertIsNone(ram_gate.floor_fraction(0.9))


class TestAdmission(GateCase):
    def test_one_row_always_runs_and_the_next_waits_for_memory(self):
        self.available = 0
        self.shm = (0, 8 * GB)
        first, second = self.ticket(), self.ticket()
        self.assertEqual(2, ram_gate.waiting_count())
        self.assertIsNone(first.try_admit())
        self.assertEqual("memory", second.try_admit())
        self.assertEqual(1, ram_gate.waiting_count())
        first.release()
        self.assertIsNone(second.try_admit())
        self.assertEqual(0, ram_gate.waiting_count())

    def test_rows_wait_while_memory_is_under_the_floor(self):
        self.learn(0)
        self.assertIsNone(self.ticket().try_admit())
        second = self.ticket()
        self.available = 1.5 * GB  # the floor is 1.6 of 16 GB
        self.assertEqual("memory", second.try_admit())
        self.available = 1.7 * GB
        self.assertIsNone(second.try_admit())

    def test_rows_wait_while_shared_memory_is_almost_full_even_with_no_floor(self):
        self.assertIsNone(self.ticket(floor=0).try_admit())
        second = self.ticket(floor=0)
        self.shm = (0.04 * 8 * GB, 8 * GB)
        self.assertEqual("memory", second.try_admit())
        self.shm = (0.06 * 8 * GB, 8 * GB)
        self.assertIsNone(second.try_admit())

    def test_with_no_floor_the_ram_is_not_looked_at(self):
        """ram_fraction >= 1: rows start at once, also when nothing is available."""
        self.available = 0
        for _ in range(12):
            self.assertIsNone(self.ticket(floor=0).try_admit())

    def test_rows_of_an_unknown_kind_start_one_after_another(self):
        self.assertIsNone(self.ticket().try_admit())
        second, third = self.ticket(), self.ticket()
        self.assertEqual("turn", second.try_admit())
        with self.later(ram_gate.SETTLE_SECONDS + 0.1):
            self.assertIsNone(second.try_admit())
            self.assertEqual("turn", third.try_admit())  # the second one has just started

    def test_measured_rows_that_keep_starting_do_not_hold_an_unknown_one(self):
        """A stream of short rows of a measured kind must not starve a row of a kind not measured yet."""
        self.learn(MB, kind="light")
        for _ in range(3):
            self.assertIsNone(self.ticket(kind="light").try_admit())
        self.assertIsNone(self.ticket(kind="heavy").try_admit())

    def test_rows_that_need_no_memory_are_not_staggered(self):
        self.learn(0)
        for _ in range(12):
            self.assertIsNone(self.ticket().try_admit())

    def test_rows_that_need_no_memory_do_not_wait_for_a_row_being_measured(self):
        self.learn(0, kind="light")
        self.assertIsNone(self.ticket(kind="heavy").try_admit())
        self.assertIsNone(self.ticket(kind="light").try_admit())

    def test_what_the_rows_need_is_kept_free_while_they_start(self):
        self.learn(3 * GB)
        self.available = 8.5 * GB  # 6.9 above the floor: two rows of 3 GB (plus margin) may start together, not three
        first, second, third = self.ticket(), self.ticket(), self.ticket()
        self.assertIsNone(first.try_admit())
        self.assertIsNone(second.try_admit())
        self.assertEqual("memory", third.try_admit())
        # What they have not allocated is kept for them, however long ago they started
        with self.later(100):
            self.assertEqual("memory", third.try_admit())
        # Their memory shows now in what is available, and they say what they have allocated
        self.available = 2.5 * GB
        first.note_memory(3 * GB)
        second.note_memory(3 * GB)
        self.assertEqual("memory", third.try_admit())
        self.available = 6 * GB  # the third one, and the margin of the other two
        self.assertIsNone(third.try_admit())

    def test_the_peak_of_a_running_row_tells_what_its_kind_needs(self):
        """Before any row finished: what the running ones use is expected of the others."""
        self.available = 6 * GB
        first, second = self.ticket(), self.ticket()
        self.assertIsNone(first.try_admit())
        first.note_memory(5 * GB)
        with self.later(ram_gate.SETTLE_SECONDS + 0.1):
            self.assertEqual("memory", second.try_admit())  # 6 - 5 is under the floor
            self.available = 7 * GB
            self.assertIsNone(second.try_admit())

    def test_a_big_input_of_an_unknown_kind_is_expected_to_need_several_times_its_size(self):
        self.assertIsNone(self.ticket(kind="other").try_admit())
        second = self.ticket(size=2.5 * GB)
        with self.later(ram_gate.SETTLE_SECONDS + 0.1):
            self.assertEqual("memory", second.try_admit())  # four times 2.5 GB do not fit in 10 GB minus the floor
            self.available = 12 * GB
            self.assertIsNone(second.try_admit())

    def test_what_is_learned_from_a_running_row_applies_to_it(self):
        first, second = self.ticket(), self.ticket()
        self.assertIsNone(first.try_admit())
        self.assertEqual("turn", second.try_admit())
        self.learn(GB)  # another one of the kind finishes (they ran one at a time before)
        self.assertIsNone(second.try_admit())

    def test_a_much_larger_input_is_not_known(self):
        self.learn(0, size=MB)
        self.assertIsNone(self.ticket(size=MB).try_admit())
        self.assertIsNone(self.ticket(size=2 * MB).try_admit())
        big = [self.ticket(size=10 * MB), self.ticket(size=10 * MB)]
        with self.later(ram_gate.SETTLE_SECONDS + 0.1):  # the memory of the two others shows by then
            self.assertIsNone(big[0].try_admit())
            self.assertEqual("turn", big[1].try_admit())

    def test_what_was_learned_in_another_run_is_not_used(self):
        self.learn(0)
        self.assertIsNone(self.ticket(run="other").try_admit())
        self.assertEqual("turn", self.ticket(run="other").try_admit())

    def test_the_largest_need_of_a_kind_is_kept(self):
        self.learn(2 * GB, size=MB)
        self.learn(GB, size=MB)
        with open(os.path.join(self.folder, "weights-run.json")) as weights_file:
            self.assertEqual({"kind": {"20": [MB, 2 * GB]}}, json.load(weights_file)["keys"])

    def test_the_folder_is_private(self):
        self.ticket()
        if os.name != "nt":  # Windows has no permission bits
            self.assertEqual(0o700, os.stat(self.folder).st_mode & 0o777)


class TestModelSummary(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, enb.tables._ram_budget.LocalModel, "current", enb.tables._ram_budget.LocalModel.current)
        enb.tables._ram_budget.LocalModel.current = None  # what a local run left must not show

    def test_the_line_a_plus_b_x_of_what_the_head_learned(self):
        model = enb.tables._ram_budget.MemoryModel()
        for size, footprint in ((1e8, 1.5e9), (2e8, 2.5e9), (4e8, 4.5e9), (8e8, 8.5e9)):
            for _ in range(3):
                model.observe("Biome", size, footprint, typical=0.5 * footprint)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ram_gate, "gate_folder", lambda: folder):
            self.assertEqual([], ram_gate.model_summary())
            ram_gate._save_model(folder, ram_gate.run_token(), model)
            (summary,) = ram_gate.model_summary(percentile=100)
        self.assertEqual("Biome", summary["kind"])
        self.assertEqual(12, summary["rows"])
        self.assertFalse(summary["flat"])
        self.assertAlmostEqual(5e8, summary["a"], delta=1e8)  # 5e8 + 10 x
        self.assertAlmostEqual(10.0, summary["b"], delta=1.0)
        self.assertEqual(8e8, summary["largest"])


class TestPercentile(GateCase):
    """With `percentile` below 100 the rows are planned for a typical peak, not for the largest one seen."""

    def learn_many(self):
        for footprint in [GB] * 11 + [12 * GB]:
            self.learn(footprint)

    def admits_a_second_row(self, percentile, peak=None):
        """True if a second row starts while another one of the same kind runs, planned with `percentile`."""
        running = self.ticket(percentile=percentile)
        self.assertIsNone(running.try_admit())
        if peak is not None:
            running.note_memory(peak)
        second = self.ticket(percentile=percentile)
        admitted = second.try_admit() is None
        for ticket in (second, running):
            ticket.release()
        return admitted

    def test_the_largest_peak_holds_rows_back_and_a_typical_one_does_not(self):
        self.learn_many()
        self.available = 10 * GB  # the floor is 1.6 GB of 16: 8.4 GB of headroom
        self.assertFalse(self.admits_a_second_row(100.0))  # 12 GB x 1.1 is expected of each
        self.assertTrue(self.admits_a_second_row(50.0))  # the median peak is 1 GB

    def test_the_peak_of_a_running_row_does_not_set_what_the_others_need_with_a_percentile(self):
        self.learn_many()
        self.available = 6 * GB
        self.assertFalse(self.admits_a_second_row(100.0, peak=10 * GB))
        self.assertTrue(self.admits_a_second_row(50.0, peak=10 * GB))

    def test_few_rows_use_the_largest_and_old_model_files_without_samples_still_load(self):
        for footprint in [GB] * 5 + [12 * GB]:
            self.learn(footprint)
        model = ram_gate._load_model(self.folder, "run")
        self.assertAlmostEqual(13.2 * GB, model.estimate("kind", 0, 1.0, 50.0), delta=0.01 * GB)  # under 10 rows
        path = ram_gate._weights_path(self.folder, "run")
        with open(path) as file:
            data = json.load(file)
        data.pop("samples")
        with open(path, "w") as file:
            json.dump(data, file)
        self.assertAlmostEqual(13.2 * GB, ram_gate._load_model(self.folder, "run").estimate("kind", 0, 1.0, 50.0),
                               delta=0.01 * GB)


class TestInternalTuning(unittest.TestCase):
    def test_the_dispatch_is_tuned_inside_and_not_by_options(self):
        tuning = enb.tables._ram_budget.tuning
        self.assertEqual((True, None, 90.0, True), (tuning.ram_gate, tuning.ram_gate_floor, tuning.ram_gate_percentile,
                                                    tuning.ram_gate_evict))
        for name in ("ram_gate", "ram_gate_floor", "ram_gate_percentile", "ram_gate_evict", "min_ram_scale",
                     "input_ram_scale"):
            self.assertFalse(hasattr(type(options), name), name)  # not options of the .ini files nor the command line

    def test_the_defaults_are_conservative_and_the_user_may_change_the_aggressiveness_while_the_stage_runs(self):
        self.assertEqual(0.0, enb.tables._ram_budget.tuning.aggressiveness)

    def test_the_requests_of_the_rows_carry_the_internal_values(self):
        table = enb.tables.Table(index="i")
        with mock.patch.object(ram_gate, "machine_floors", return_value={"192.0.2.1": 0.1}):
            [request] = table._ram_gate_requests([0])
        self.assertEqual((90.0, True), (request["percentile"], request["evict"]))


class TestWhyARowWaits(GateCase):
    def test_the_debug_log_says_what_holds_a_row(self):
        for footprint in [GB] * 11 + [12 * GB]:
            self.learn(footprint)
        self.available = 10 * GB
        running = self.ticket(percentile=100.0)
        self.assertIsNone(running.try_admit())
        waiting = self.ticket(percentile=100.0)
        self.assertEqual("memory", waiting.try_admit())
        self.assertIn("expected to need 13.2 GiB", waiting.waiting_for)
        self.assertIn("over the", waiting.waiting_for)
        for ticket in (waiting, running):
            ticket.release()


class TestEviction(GateCase):
    """With `evict`, when the node is about to run out of RAM the row that most exceeds what it was expected to need is
    killed (here: recorded), and rows like it are expected to need what it had needed."""

    def setUp(self):
        super().setUp()
        self.killed, self.victims = [], []
        patch = mock.patch.object(ram_gate, "_terminate_row", lambda: self.killed.append(True))
        patch.start()
        self.addCleanup(patch.stop)
        for footprint in [GB] * 11 + [12 * GB]:
            self.learn(footprint)
        self.running = []

    def start(self, peak, **kwargs):
        ticket = self.ticket(floor=0, percentile=50.0, evict=True, **kwargs)
        self.assertIsNone(ticket.try_admit())
        ticket.note_memory(peak)  # the node has memory: nothing is killed
        self.running.append((ticket, peak))
        return ticket

    def squeeze(self):
        """The node is about to run out of RAM: each running row sees it, in turn."""
        self.available = 0.01 * 16 * GB
        for ticket, peak in self.running:
            before = len(self.killed)
            ticket.note_memory(peak)
            if len(self.killed) > before:
                self.victims.append(ticket)
        return len(self.killed)

    def test_only_the_row_that_most_exceeds_what_it_was_expected_to_need_is_killed(self):
        self.start(GB)
        big = self.start(9 * GB)
        self.start(2 * GB)
        self.assertEqual(0, len(self.killed))
        self.assertEqual(1, self.squeeze())
        self.assertEqual([big], self.victims)
        # rows like it are now expected to need what it had needed, whatever the percentile
        model = ram_gate._load_model(self.folder, "run")
        self.assertGreaterEqual(model.estimate("kind", 0, 1.0, 50.0), 9 * GB)
        self.assertLess(model.estimate("kind", 0, 1.0, 50.0), 9.5 * GB * 1.1)

    def test_no_other_row_is_killed_until_the_cooldown_has_passed(self):
        for peak in (GB, 9 * GB, 8 * GB):
            self.start(peak)
        self.assertEqual(1, self.squeeze())
        self.assertEqual(1, self.squeeze())  # the memory that the first one frees is not seen yet
        with mock.patch.object(ram_gate.time, "time", return_value=time.time() + ram_gate.EVICT_COOLDOWN_SECONDS + 1):
            self.assertEqual(2, self.squeeze())

    def test_if_no_row_exceeds_its_expectation_the_youngest_is_killed(self):
        first = self.start(GB)
        time.sleep(0.01)
        second = self.start(GB)
        self.squeeze()
        self.assertEqual([second], self.victims)

    def test_the_only_row_of_the_node_and_rows_without_the_option_are_never_killed(self):
        self.start(9 * GB)
        self.assertEqual(0, self.squeeze())
        other = self.ticket(floor=0, percentile=50.0, evict=False)
        self.assertIsNone(other.try_admit())
        other.note_memory(11 * GB)
        self.available = 0
        other.note_memory(11 * GB)
        self.assertEqual(0, len(self.killed))

    def test_with_memory_available_nothing_is_killed(self):
        self.start(GB)
        self.start(9 * GB)
        self.available = 0.5 * 16 * GB
        for ticket, peak in self.running:
            ticket.note_memory(peak)
        self.assertEqual(0, len(self.killed))

    def test_the_expectation_after_an_eviction_lasts_for_a_number_of_rows(self):
        model = enb.tables._ram_budget.MemoryModel()
        for _ in range(12):
            model.observe("k", MB, GB)
        model.bump("k", MB, 9 * GB, rows=3)
        self.assertGreaterEqual(model.estimate("k", MB, percentile=50), 9 * GB)
        for _ in range(3):
            model.observe("k", MB, GB)
        self.assertLess(model.estimate("k", MB, percentile=50), 2 * GB)  # the rows that finished taught otherwise


@unittest.skipIf(os.name == "nt", "kills with SIGKILL the worker and the `sleep` that it runs: POSIX only")
class TestTerminateRow(unittest.TestCase):
    def test_the_worker_and_the_programs_that_it_runs_are_killed(self):
        import signal  # pylint: disable=import-outside-toplevel
        import subprocess  # pylint: disable=import-outside-toplevel
        import sys  # pylint: disable=import-outside-toplevel
        code = ("import subprocess, sys, time; import enb.tables._ram_gate as g; "
                "c = subprocess.Popen(['sleep', '10']); sys.stdout.write(f'{c.pid}\\n'); sys.stdout.flush(); time.sleep(0.2); "
                "g._terminate_row()")
        worker = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                                  env=dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path)))
        child = int(worker.stdout.readline())
        self.assertEqual(-signal.SIGKILL, worker.wait(timeout=30))
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)


class TestWarmUp(GateCase):
    """How many rows run at once while what they need is not known (rows may allocate it long after they start)."""

    def setUp(self):
        super().setUp()
        self.available = 1000 * GB  # only what is known about the rows holds them
        self.start = time.monotonic()
        self.running = []

    def at(self, seconds):
        """A context where the gate sees that many seconds since the start of the test."""
        return mock.patch.object(ram_gate.time, "monotonic", return_value=self.start + seconds)

    def admit(self, seconds, **kwargs):
        """From this time on, start rows of this request one by one, SETTLE_SECONDS apart, while they may; return how
        many run."""
        while len(self.running) < 100:
            with self.at(seconds):
                ticket = self.ticket(**kwargs)
                reason = ticket.try_admit()
            if reason is not None:
                ticket.release()
                break
            self.running.append(ticket)
            seconds += ram_gate.SETTLE_SECONDS + 0.1
        return len(self.running)

    def grow(self, seconds, rows, peak):
        with self.at(seconds):
            for ticket in rows:
                ticket.note_memory(peak)

    def test_steady_rows_double_each_time_they_have_run_twice_as_long(self):
        wait = enb.tables._ram_budget.RAMP_SECONDS
        self.assertEqual(2, self.admit(0))
        self.assertEqual(2, self.admit(wait - 5))
        self.assertEqual(4, self.admit(wait + 3))
        self.assertEqual(4, self.admit(3 * wait - 5))  # they are steady, but it is too soon
        self.assertEqual(8, self.admit(3 * wait + 5))
        self.assertEqual(8, self.admit(7 * wait - 20))
        self.assertEqual(16, self.admit(7 * wait + 5))

    def test_no_more_rows_start_while_the_memory_of_one_grows_long_after_it_started(self):
        wait = enb.tables._ram_budget.RAMP_SECONDS
        self.assertEqual(2, self.admit(0))
        self.grow(2 * wait, self.running, GB)
        self.assertEqual(2, self.admit(2 * wait + 1))
        self.grow(10 * wait, self.running[:1], 2 * GB)
        self.assertEqual(2, self.admit(10 * wait + 1))
        self.assertGreater(self.admit(11 * wait + 1), 2)  # steady again

    def test_a_little_growth_is_not_growth(self):
        wait = enb.tables._ram_budget.RAMP_SECONDS
        self.assertEqual(2, self.admit(0))
        self.grow(1, self.running, GB)
        for step in range(1, 4):
            self.grow(step * wait, self.running, GB + step * MB)
        self.assertEqual(4, self.admit(wait + 3))
        self.assertEqual(8, self.admit(3 * wait + 5))

    def test_the_rows_of_a_kind_double_with_each_one_that_finishes(self):
        self.learn(GB)
        self.assertEqual(4, self.admit(0))
        self.learn(GB)
        self.assertEqual(8, self.admit(20))
        self.learn(GB)
        self.assertEqual(16, self.admit(40))

    def test_growing_rows_of_a_measured_kind_wait_for_more_finished_ones(self):
        wait = enb.tables._ram_budget.RAMP_SECONDS
        self.learn(GB)
        self.assertEqual(4, self.admit(0))
        self.grow(2 * wait, self.running[:1], GB)
        self.assertEqual(4, self.admit(2 * wait + 1))
        self.learn(GB)
        self.assertEqual(8, self.admit(2 * wait + 2))

    def test_what_is_free_still_limits_measured_rows(self):
        for _ in range(10):
            self.learn(3 * GB)
        self.available = 12 * GB  # 10.4 above the floor: three rows of 3 GB and their margin
        self.assertEqual(3, self.admit(0))

    def test_a_kind_without_running_rows_is_not_held_by_the_others(self):
        self.assertEqual(2, self.admit(0, kind="heavy"))
        self.grow(100, self.running, GB)
        self.assertEqual(3, self.admit(101, kind="second"))
        self.assertEqual(4, self.admit(110, kind="third"))
        self.assertEqual(4, self.admit(120, kind="fourth"))  # twice PROBING_ROWS at most

    def test_a_running_row_does_not_scale_up_what_a_finished_bigger_row_needed(self):
        self.learn(GB, size=200 * MB)
        first = self.ticket(size=100 * MB)
        self.assertIsNone(first.try_admit())
        first.note_memory(4 * GB)
        self.available = 1.6 * GB + 1.1 * 4 * GB  # the floor, and the estimate of 4 GB with its margin
        with self.at(100):
            self.assertIsNone(self.ticket(size=190 * MB).try_admit())  # not 1.9 times 4 GB

    def test_a_running_row_scales_up_for_inputs_bigger_than_any_finished_one(self):
        first = self.ticket(size=100 * MB)
        self.assertIsNone(first.try_admit())
        first.note_memory(4 * GB)
        self.available = 1.6 * GB + 5 * GB
        with self.at(100):
            self.assertEqual("memory", self.ticket(size=190 * MB).try_admit())

    def test_small_rows_do_not_need_what_a_bigger_running_row_holds(self):
        self.learn(GB, size=100 * MB)
        self.learn(4 * GB, size=400 * MB)
        big = self.ticket(size=400 * MB)
        self.assertIsNone(big.try_admit())
        big.note_memory(4 * GB)
        self.available = 1.6 * GB + 3.2 * GB  # three rows of 1 GB and their margin above the floor
        self.assertEqual(3, self.admit(100, size=100 * MB))

    def test_a_bigger_running_row_counts_in_proportion_to_the_inputs(self):
        self.learn(GB, size=100 * MB)
        self.learn(4 * GB, size=400 * MB)
        big = self.ticket(size=400 * MB)
        self.assertIsNone(big.try_admit())
        big.note_memory(8 * GB)  # twice what was known: a row of a quarter of its input may need 2 GB
        self.available = 1.6 * GB + 1.9 * GB
        with self.at(100):
            self.assertEqual("memory", self.ticket(size=100 * MB).try_admit())
        self.available = 1.6 * GB + 2.1 * GB
        with self.at(100):
            self.assertIsNone(self.ticket(size=100 * MB).try_admit())

    def test_before_a_row_finishes_a_bigger_running_one_counts_in_full(self):
        big = self.ticket(size=400 * MB)
        self.assertIsNone(big.try_admit())
        big.note_memory(8 * GB)
        self.available = 1.6 * GB + 5 * GB
        with self.at(100):
            self.assertEqual("memory", self.ticket(size=100 * MB).try_admit())

    def test_finished_rows_are_counted(self):
        self.learn(GB)
        self.learn(0)
        with open(os.path.join(self.folder, "weights-run.json")) as weights_file:
            self.assertEqual({"kind": 2}, json.load(weights_file)["finished"])


class TestAdmitted(GateCase):
    def test_the_row_waits_until_there_is_memory(self):
        self.learn(0)
        self.assertIsNone(self.ticket().try_admit())
        self.available = GB
        started = threading.Event()

        def row():
            with ram_gate.admitted(request()):
                started.set()

        thread = threading.Thread(target=row, daemon=True)
        thread.start()
        self.assertFalse(started.wait(0.3))
        self.assertEqual(1, ram_gate.waiting_count())
        self.available = 4 * GB
        self.assertTrue(started.wait(5))
        thread.join(5)
        self.assertEqual(0, ram_gate.waiting_count())

    def test_the_row_is_removed_however_it_ends_or_while_it_waits(self):
        def files():
            return [name for name in os.listdir(self.folder) if name.endswith((".wait", ".run"))]

        with self.assertRaises(KeyError):
            with ram_gate.admitted(request()):
                self.assertEqual(1, len(files()))
                raise KeyError("row")
        self.assertEqual([], files())
        self.assertIsNone(self.ticket().try_admit())
        with mock.patch.object(ram_gate.time, "sleep", side_effect=KeyboardInterrupt):  # stopped while waiting
            with self.assertRaises(KeyboardInterrupt):
                with ram_gate.admitted(request()):
                    self.fail("it cannot start")
        self.assertEqual(1, len(files()))

    def test_without_request_or_folder_the_row_starts_at_once(self):
        with ram_gate.admitted(None) as ticket:
            self.assertIsNone(ticket)
        self.assertFalse(os.path.exists(self.folder))
        with open(self.folder, "w"):
            pass  # a file where the folder should be
        with mock.patch.object(enb.logger, "warn") as warn:
            with ram_gate.admitted(request()) as ticket:
                self.assertIsNone(ticket)
        warn.assert_called_once()
        self.assertEqual(0, ram_gate.waiting_count())

    def test_a_row_that_waits_for_other_rows_does_not_hold_them(self):
        """A row that computes a table: the rows that wait in the node must not wait for it."""
        self.available = 0
        with ram_gate.admitted(request()):
            other = self.ticket()
            self.assertEqual("turn", other.try_admit())
            with ram_gate.waiting_for_other_rows():
                self.assertIsNone(other.try_admit())
                other.release()
            third = self.ticket()
            self.assertIsNotNone(third.try_admit())  # it counts as running again
        self.assertIsNone(third.try_admit())
        with ram_gate.waiting_for_other_rows():  # outside a row
            pass

    def test_two_threads_of_a_row_may_wait_at_once(self):
        with ram_gate.admitted(request()) as ticket:
            with ticket.suspended(), ticket.suspended():
                self.assertEqual(["lock"], os.listdir(self.folder))
            self.assertEqual(1, len([name for name in os.listdir(self.folder) if name.endswith(".run")]))


class TestPeaks(GateCase):
    def data(self):
        name, = [name for name in os.listdir(self.folder) if name.endswith(".run")]
        with open(os.path.join(self.folder, name)) as row_file:
            return json.load(row_file)

    def test_a_row_writes_its_peak_while_it_runs_and_nothing_afterwards(self):
        ticket = self.ticket()
        self.assertIsNone(ticket.try_admit())
        ticket.note_memory(2 * GB)
        self.assertEqual(2 * GB, self.data()["peak"])
        ticket.note_memory(GB)  # it is the peak
        self.assertEqual(2 * GB, self.data()["peak"])
        with ticket.suspended():
            ticket.note_memory(3 * GB)  # not running: nothing to write
        self.assertEqual(2 * GB, self.data()["peak"])
        ticket.release()
        ticket.note_memory(4 * GB)
        self.assertEqual(["lock"], os.listdir(self.folder))

    def test_the_sampler_of_a_row_tells_what_it_needed_so_far(self):
        told = []
        sizes = iter([100 * MB, 400 * MB, 300 * MB])
        with mock.patch.object(enb.tables._ram_budget, "process_tree_memory", lambda pid: next(sizes)), \
                mock.patch.object(enb.tables._ram_budget, "SAMPLE_PERIOD", 3600):
            sampler = enb.tables._ram_budget._RowMemorySampler()
            sampler.row_started(told.append)
            sampler._sample(sampler.started, periodic=True)
            sampler._sample(sampler.started, periodic=True)
        self.assertEqual([300 * MB, 300 * MB], told)

    def test_a_row_that_waits_for_tasks_does_not_hold_the_others(self):
        """enb.parallel.get in a row, with ray: what it waits for may need the waiting rows to end."""
        self.available = 0
        states = []

        def look(*_, **__):
            other = self.ticket()
            states.append(other.try_admit())
            other.release()
            return []

        fake_ray = mock.Mock(get=look, wait=look)
        with mock.patch.object(enb.parallel._ray, "ray", fake_ray, create=True), ram_gate.admitted(request()):
            enb.parallel._ray.get([])
            enb.parallel._ray.get_completed_pending_ids([], timeout=1)
            enb.parallel._ray.get_completed_pending_ids([], timeout=0)  # it does not wait
        self.assertEqual([None, None, "memory"], states)


class TestDeferral(GateCase):
    """A row that waits too long gives its CPU back, and the head starts it again."""

    def test_patience_grows_up_to_a_limit(self):
        self.assertEqual(ram_gate.PATIENCE_SECONDS, ram_gate.patience(0))
        self.assertEqual(2 * ram_gate.PATIENCE_SECONDS, ram_gate.patience(1))
        self.assertEqual(ram_gate.MAX_PATIENCE_SECONDS, ram_gate.patience(1000))

    def test_a_row_that_waited_as_long_as_it_may_is_not_computed(self):
        self.learn(0)
        running = self.ticket()
        self.assertIsNone(running.try_admit())
        self.available = 0
        table = Numbers(index="index", persist=False)
        df = enb.tables.table.pd.DataFrame(columns=list(table.column_to_properties))

        def compute(**kwargs):
            return enb.tables.table.parallel_compute_one_row(
                atable_instance=table, filtered_df=df, index=3, loc="3",
                column_fun_tuples=[("square", table.column_to_properties["square"].fun)], overwrite=None, **kwargs)

        with mock.patch.object(table, "compute_one_row") as compute_one_row:
            started = time.monotonic()
            result = compute(gate=dict(request(), patience=0.2))
            self.assertGreaterEqual(time.monotonic() - started, 0.2)
            compute_one_row.assert_not_called()
        self.assertIsInstance(result, ram_gate.RowDeferred)
        self.assertIsInstance(pickle.loads(pickle.dumps(result)), ram_gate.RowDeferred)
        self.assertEqual(0, ram_gate.waiting_count())
        self.assertEqual(1, len([name for name in os.listdir(self.folder) if name.endswith(".run")]))

    def test_the_head_starts_again_the_rows_that_were_handed_back(self):
        results = {"a": "A", "b0": ram_gate.RowDeferred("slow"), "b1": ram_gate.RowDeferred("slow"), "b2": "B",
                   "c": ValueError("row")}
        restarts, running, completed, finished = [], [], [], []

        def get(ids):
            if isinstance(results[ids[0]], Exception) and not isinstance(results[ids[0]], ram_gate.RowDeferred):
                raise results[ids[0]]
            return [results[ids[0]]]

        def restart(position, deferrals, node):
            restarts.append((position, deferrals, node))
            return f"b{deferrals}"

        def node(name, cpus, running):
            return dict(node_id=name, cpus=cpus, running=running)

        # The first time another node has a free CPU; the second one, only the node where the row waited
        snapshots = iter([[node("slow", 4, 1), node("full", 4, 4), node("free", 4, 1), node("less", 4, 3)],
                          [node("slow", 4, 1), node("full", 4, 4)]])

        with mock.patch.object(enb.parallel, "get_completed_pending_ids", lambda ids, timeout: (ids[:2], ids[2:])), \
                mock.patch.object(enb.parallel, "get", get), \
                mock.patch.object(enb.parallel._ray, "nodes_snapshot", lambda: next(snapshots)), \
                nothing_logged(self):
            ids = ram_gate.wait_for_rows(["a", "b0", "c"], restart, on_running=running.append,
                                         on_completed=completed.append, on_finished=finished.extend)
        self.assertEqual(["a", "b2", "c"], ids)
        self.assertEqual([(1, 1, "free"), (1, 2, None)], restarts)
        self.assertEqual(["a", "c", "b2"], finished)  # not those handed back
        self.assertEqual(0, running[-1])
        self.assertEqual(3, completed[-1])


    def test_the_head_starts_at_once_the_rows_that_were_lost_and_does_not_count_them_as_done(self):
        lost = enb.parallel.WorkerLostError("worker died")
        results = {"a": "A", "x0": lost, "x1": lost, "x2": "X", "y0": lost, "y1": lost, "y2": lost, "y3": lost}
        restarts, completed, finished, warnings = [], [], [], []

        def get(ids):
            if isinstance(results[ids[0]], Exception):
                raise results[ids[0]]
            return [results[ids[0]]]

        def restart(position, deferrals, node):
            restarts.append((position, deferrals, node))
            return f"{'x' if position == 1 else 'y'}{sum(1 for r in restarts if r[0] == position)}"

        with mock.patch.object(enb.parallel, "get_completed_pending_ids", lambda ids, timeout: (list(ids), [])), \
                mock.patch.object(enb.parallel, "get", get), \
                mock.patch.object(enb.logger, "warn", warnings.append):
            ids = ram_gate.wait_for_rows(["a", "x0", "y0"], restart, on_completed=completed.append,
                                         on_finished=finished.extend)
        self.assertEqual(["a", "x2", "y3"], ids)
        # The one that was lost twice computes; the other one, lost more than MAX_LOST_RESTARTS times, is left to be
        # reported as lost when the rows are collected
        self.assertEqual(2 + ram_gate.MAX_LOST_RESTARTS, len(restarts))
        self.assertEqual(["a", "x2", "y3"], finished)
        self.assertEqual(2 + ram_gate.MAX_LOST_RESTARTS, len(warnings))
        self.assertIn("lost", warnings[0])
        self.assertEqual(3, completed[-1])


#: What another process runs: a gate like that of GateCase with no memory available, in the folder of its argument
CHILD_SETUP = """
import os, sys, time
import enb.tables._ram_gate as ram_gate
folder = sys.argv[1]
ram_gate.gate_folder = lambda: folder
ram_gate._node_memory = lambda: (0, 16 * 2 ** 30)
ram_gate._shm_usage = lambda: None
ram_gate.POLL_SECONDS = (0.01, 0.02)
request = dict(floor=0.1, kind="kind", size=0, run="run", min_scale=1.0)
"""

#: Take a place in the gate (running if asked to) and wait to be killed; with "fork", a child keeps the lock
HOLD_A_PLACE = CHILD_SETUP + """
ticket = ram_gate.Ticket(request)
if "admit" in sys.argv:
    assert ticket.try_admit() is None
child = 0
if "fork" in sys.argv:
    child = os.fork()
    if not child:
        os.close(1)
        time.sleep(60)
        os._exit(0)
sys.__stdout__.write(f"{child}\\n")  # enb replaces print
sys.__stdout__.flush()
time.sleep(60)
"""

#: One row of 0.2 s, which writes when it started and ended
RUN_A_ROW = CHILD_SETUP + """
with ram_gate.admitted(request):
    start = time.monotonic()
    time.sleep(0.2)
    sys.__stdout__.write(f"SPAN {start} {time.monotonic()}\\n")
    sys.__stdout__.flush()
"""


class TestOtherProcesses(GateCase):
    def start(self, script, *arguments):
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                           PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__))))
        process = subprocess.Popen([sys.executable, "-c", script, self.folder, *arguments], env=environment,
                                   cwd=os.path.dirname(self.folder), stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        return process

    @staticmethod
    def kill(pid):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)

    def test_a_killed_worker_holds_nothing(self):
        self.available = 0
        for arguments in (("admit",), (), ("admit", "fork")):
            with self.subTest(arguments=arguments):
                if "fork" in arguments and os.name == "nt":
                    continue  # the program of the child is `sleep`, and the kill is SIGKILL
                process = self.start(HOLD_A_PLACE, *arguments)
                child = int(process.stdout.readline())
                if child:
                    self.addCleanup(self.kill, child)
                if "admit" in arguments:
                    waiting = self.ticket()
                    self.assertIsNotNone(waiting.try_admit())
                else:
                    self.assertEqual(1, ram_gate.waiting_count())
                process.kill()
                process.wait()
                if "admit" in arguments:
                    self.assertIsNone(waiting.try_admit())
                    waiting.release()
                self.assertEqual(0, ram_gate.waiting_count())
                self.assertEqual(["lock"], os.listdir(self.folder))

    def test_processes_with_no_memory_run_their_rows_one_at_a_time(self):
        processes = [self.start(RUN_A_ROW) for _ in range(5)]
        ordered = sorted(tuple(map(float, process.communicate(timeout=120)[0].split()[-2:])) for process in processes)
        self.assertEqual(5, len(ordered))
        for (_, end), (next_start, _) in zip(ordered, ordered[1:]):
            self.assertLessEqual(end, next_start)


class Numbers(enb.tables.Table):
    def column_square(self, index, row):
        return int(index) ** 2


class TestRows(GateCase):
    def test_the_head_tells_each_row_its_kind_and_floor(self):
        table = Numbers(index="index", persist=False, ram_fraction=0.8)
        with option("ram_gate", True), option("ram_gate_floor", None):
            requests = table._ram_gate_requests([2, 3])
            self.assertEqual(["Numbers:Numbers"] * 2, [r["kind"] for r in requests])
            self.assertEqual([0, 0], [r["size"] for r in requests])
            self.assertAlmostEqual(0.2, requests[0]["floor"])
            self.assertEqual(requests[0]["run"], requests[1]["run"])
            json.dumps(requests)
            # the rows of a table computed within a row are not held back
            with mock.patch.object(enb.parallel._ray, "is_parallel_process", return_value=True):
                self.assertEqual([None, None], table._ram_gate_requests([2, 3]))
        with option("ram_gate", False):
            self.assertEqual([None, None], table._ram_gate_requests([2, 3]))

    def test_the_time_of_a_row_does_not_include_the_wait(self):
        table = Numbers(index="index", persist=False)
        self.learn(0)
        running = self.ticket()
        self.assertIsNone(running.try_admit())
        self.available = 0
        timer = threading.Timer(0.6, running.release)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        df = enb.tables.table.pd.DataFrame(columns=list(table.column_to_properties))
        row = enb.tables.table.parallel_compute_one_row(
            atable_instance=table, filtered_df=df, index=3, loc="3",
            column_fun_tuples=[("square", table.column_to_properties["square"].fun)], overwrite=None,
            gate=request())
        self.assertGreaterEqual(time.monotonic() - started, 0.5)
        self.assertEqual(9, row["square"])
        _, seconds = enb.tables._ram_budget.row_origin(row)
        self.assertLess(seconds, 0.4)


FLOORS = {"10.0.0.1": 0.25, "10.0.0.2": 0.0}


@contextlib.contextmanager
def cluster_floors(floors=None):
    """As in the head of a cluster of `enb run` whose CSV gives these floors (FLOORS by default)."""
    with mock.patch.dict(os.environ, {enb.parallel._ray.CLUSTER_RAM_FLOORS_VARIABLE:
                                      json.dumps(FLOORS if floors is None else floors)}):
        yield


def on_machine(ip):
    """As in a worker of the ray node with this address."""
    return mock.patch.object(enb.parallel._ray, "worker_node", return_value=("id", ip, "name"))


class TestMachineFloors(GateCase):
    """The ram_floor column of the cluster CSV."""

    def requests(self, ram_fraction):
        table = Numbers(index="index", persist=False, ram_fraction=ram_fraction)
        return table._ram_gate_requests([2, 3])

    def test_a_floor_turns_the_gate_on_with_ram_fraction_0(self):
        with option("ram_gate", True), option("ram_gate_floor", None):
            # without a floor, the rows still look at the limits that the user changes while the stage runs
            self.assertEqual([(None, True)] * 2, [(r["floor"], r["live"]) for r in self.requests(0)])
            with cluster_floors():
                made = self.requests(0)
                self.assertEqual([None, None], [r["floor"] for r in made])
                self.assertEqual([FLOORS, FLOORS], [r["machine_floors"] for r in made])
                json.dumps(made)
                with mock.patch.object(enb.parallel._ray, "is_parallel_process", return_value=True):
                    self.assertEqual([None, None], self.requests(0))  # a table computed within a row
            with cluster_floors({}):
                self.assertEqual([(None, True)] * 2, [(r["floor"], r["live"]) for r in self.requests(0)])
        with option("ram_gate", False), cluster_floors():
            self.assertEqual([None, None], self.requests(0))
            self.assertEqual([None, None], self.requests(0.9))
            self.assertEqual({}, ram_gate.machine_floors())

    def test_each_machine_takes_its_own_floor(self):
        with option("ram_gate", True), option("ram_gate_floor", 0.5), cluster_floors():
            for ram_fraction, run_floor in ((0, None), (0.9, 0.5)):
                made = self.requests(ram_fraction)[0]
                with on_machine("10.0.0.1"):
                    mine = ram_gate._request_in_this_node(made)
                    self.assertEqual((0.25, True), (mine["floor"], mine["of_machine"]))
                with on_machine("10.0.0.2"):  # 0 is a value: the gate is on, the RAM not looked at
                    self.assertEqual(0.0, ram_gate._request_in_this_node(made)["floor"])
                with on_machine("10.0.0.3"):
                    other = ram_gate._request_in_this_node(made)
                    if run_floor is None:
                        self.assertIsNone(other["floor"])  # as without the column: only the limits of the user apply
                    else:
                        self.assertEqual(run_floor, other["floor"])
                        self.assertNotIn("of_machine", other)

    def test_a_row_is_only_held_back_in_the_machines_with_a_floor(self):
        with cluster_floors():
            made = dict(request(floor=None), machine_floors=FLOORS)
        with on_machine("10.0.0.3"), ram_gate.admitted(made) as ticket:
            self.assertIsNone(ticket)
            self.assertFalse(os.path.exists(self.folder))
        with on_machine("10.0.0.1"), ram_gate.admitted(made) as ticket:
            self.assertEqual(0.25, ticket.request["floor"])

    def meter(self, available, limit=None, container_free=None):
        """A machine of 100 GB with `available` GB available and, maybe, a container with a memory limit."""
        meter = mock.Mock(host_total=100 * GB, cgroup_limit=None if limit is None else limit * GB)
        meter.host_available.return_value = available * GB
        free = available if container_free is None else min(available, container_free)
        return (mock.patch.object(enb.tables._ram_budget, "MemoryMeter", return_value=meter),
                mock.patch.object(enb.tables._ram_budget, "available_ram_bytes", return_value=free * GB))

    def test_the_floor_is_of_the_ram_of_the_machine(self):
        for args, expected in ((dict(available=30), 10),
                               # in a container that could use 95 GB, what counts is what the machine has free
                               (dict(available=30, limit=95, container_free=60), 10),
                               (dict(available=15, limit=95, container_free=60), -5),
                               # and the container must not reach its limit (3% of it stays free)
                               (dict(available=60, limit=50, container_free=4), 2.5)):
            first, second = self.meter(**args)
            with self.subTest(**args), first, second:
                self.assertAlmostEqual(expected, ram_gate._machine_headroom(0.2) / GB)

    def test_rows_wait_while_the_machine_is_under_its_floor(self):
        made = dict(request(floor=0.2), of_machine=True)
        self.learn(1 * GB)
        headroom = [0]
        with mock.patch.object(ram_gate, "_machine_headroom", lambda floor: headroom[0]):
            tickets = [ram_gate.Ticket(made), ram_gate.Ticket(made)]
            self.tickets += tickets
            self.assertIsNone(tickets[0].try_admit())  # one row always runs
            with self.later(10):
                self.assertEqual("memory", tickets[1].try_admit())
                headroom[0] = 5 * GB
                self.assertIsNone(tickets[1].try_admit())


class TestRayNotes(unittest.TestCase):
    def test_the_head_only_tells_that_ram_is_not_limited_with_the_gate_off(self):
        table = Numbers(index="index", persist=False)
        table.ram_fraction = 0.9
        issued = enb.tables._ram_budget.ray_note_issued
        self.addCleanup(issued.__setitem__, 0, issued[0])
        issued[0] = False
        with mock.patch.object(enb.parallel._ray, "is_ray_enabled", return_value=True):
            with option("ram_gate", True), nothing_logged(self):
                self.assertIsNone(table._ram_target_bytes())
            with option("ram_gate", False), mock.patch.object(enb.logger, "verbose") as verbose:
                self.assertIsNone(table._ram_target_bytes())
                self.assertIsNone(table._ram_target_bytes())
                self.assertEqual(1, verbose.call_count)
                self.assertIn("ram_gate=False", verbose.call_args.args[0])


class TestProgress(unittest.TestCase):
    def test_waiting_rows_are_not_counted_as_running(self):
        progress = enb._console.reporting.TableProgress(Numbers(index="index", persist=False), row_count=10,
                                                        chunk_size=None)
        progress.max_jobs = 12
        progress._max_jobs_checked_at = time.time() + 100
        with option("ram_gate", True), \
                mock.patch.object(enb.parallel._ray, "is_ray_enabled", return_value=True), \
                mock.patch.object(ram_gate, "waiting_count", return_value=9):
            progress.update_running_jobs(40)
            self.assertEqual((3, 9), (progress.running_jobs, progress.waiting_rows))
            progress.nodes = [dict(head=True, waiting=9), dict(head=False, waiting=2)]
            progress.update_running_jobs(40)
            self.assertEqual((1, 11), (progress.running_jobs, progress.waiting_rows))
            progress.nodes = []
            self.assertEqual(11, progress.snapshot().waiting_rows)
            progress.update_running_jobs(0)
            self.assertEqual((0, 0), (progress.running_jobs, progress.waiting_rows))
        progress.update_running_jobs(5)  # without ray, nothing waits there
        self.assertEqual((5, 0), (progress.running_jobs, progress.waiting_rows))

    def test_the_panel_of_one_computer_does_not_tell_that_rows_wait(self):
        import io
        import rich.console
        from test_progress import new_box
        tracker = new_box(10, info=False)  # below the info level, the line of the only host is not shown
        tracker.progress.waiting_rows = 9
        console = rich.console.Console(width=120, force_terminal=False, file=io.StringIO(), record=True)
        console.print(tracker.panel)
        text = console.export_text()
        self.assertNotIn("waiting", text)
        self.assertNotIn("Jobs", text)


class TestSwapping(GateCase):
    """A node that moves data to and from its swap is slower with more rows: none starts, and the youngest goes."""

    def test_no_row_starts_while_the_node_is_swapping(self):
        self.assertIsNone(self.ticket(floor=0).try_admit())
        second = self.ticket(floor=0)
        self.swap_rate = 64 * 2 ** 20
        self.assertEqual("memory", second.try_admit())
        self.assertIn("swapping", second.waiting_for)
        self.swap_rate = 1.0  # the swap is quiet again (what is stored in it does not matter)
        self.assertIsNone(second.try_admit())

    def test_the_request_can_turn_the_swap_stop_off(self):
        self.assertIsNone(self.ticket(floor=0).try_admit())
        second = self.ticket(floor=0, swap_stop=False)
        self.swap_rate = 64 * 2 ** 20
        self.assertIsNone(second.try_admit())

    def test_the_youngest_row_is_killed_if_the_swap_is_busy_for_long_even_with_ram_available(self):
        killed = []
        with mock.patch.object(ram_gate, "_terminate_row", lambda: killed.append(True)):
            tickets = []
            for _ in range(3):
                ticket = self.ticket(floor=0, evict=True)
                self.assertIsNone(ticket.try_admit())
                tickets.append(ticket)
            for ticket in tickets:
                ticket.note_memory(GB)
            self.assertEqual([], killed)  # RAM is available and the swap is quiet
            self.swapping = ram_gate.SWAP_EVICT_SECONDS - 1
            for ticket in tickets:
                ticket.note_memory(GB)
            self.assertEqual([], killed)  # not for long enough yet
            self.swapping = ram_gate.SWAP_EVICT_SECONDS
            victims = []
            for ticket in tickets:
                before = len(killed)
                ticket.note_memory(GB)
                if len(killed) > before:
                    victims.append(ticket)
            self.assertEqual([tickets[-1]], victims)


class TestLiveAggressiveness(GateCase):
    def test_the_value_that_the_user_chose_replaces_the_one_of_the_request(self):
        for chosen, expected in ((None, 0.0), (0.7, 0.7)):
            seen = []
            real = enb.tables._ram_budget.MemoryModel.effective_aggressiveness
            self.learn(GB)
            self.assertIsNone(self.ticket(floor=0.1).try_admit())
            ticket = self.ticket(floor=0.1, aggressiveness=0.0) if False else self.ticket(floor=0.1)
            ticket.request["aggressiveness"], ticket.request["live"] = 0.0, True
            live = dict(cpu=None, memory=None, aggressiveness=chosen)
            with mock.patch.object(enb.parallel._limits, "read_in_node", lambda folder, run: live), \
                    mock.patch.object(enb.tables._ram_budget.MemoryModel, "effective_aggressiveness",
                                      lambda model, value, now=None: seen.append(value) or real(model, value, now)):
                ticket.try_admit()
            self.assertEqual([expected], seen[:1], chosen)
            ticket.release()


class TestSwapActivity(unittest.TestCase):
    def setUp(self):
        ram_gate._Swap.samples, ram_gate._Swap.since = [], None
        self.addCleanup(setattr, ram_gate._Swap, "samples", [])
        self.addCleanup(setattr, ram_gate._Swap, "since", None)

    def test_the_rate_needs_a_few_seconds_of_samples_and_the_time_over_the_limit_is_kept(self):
        import collections
        Swap = collections.namedtuple("Swap", "sin sout")
        moved = [0]
        with mock.patch("psutil.swap_memory", lambda: Swap(moved[0], 0)):
            self.assertIsNone(ram_gate.swap_activity(100.0))  # the first sample says nothing
            moved[0] = 10 * ram_gate.SWAP_ACTIVITY_LIMIT
            self.assertIsNone(ram_gate.swap_activity(101.0))  # less than two seconds
            moved[0] = 40 * ram_gate.SWAP_ACTIVITY_LIMIT
            self.assertAlmostEqual(20 * ram_gate.SWAP_ACTIVITY_LIMIT, ram_gate.swap_activity(102.0))
            self.assertAlmostEqual(0.0, ram_gate.swapping_for(102.0))
            self.assertAlmostEqual(3.0, ram_gate.swapping_for(105.0), delta=0.5)
            for t in (106.0, 120.0, 140.0):  # quiet from now on: the window forgets the old traffic
                ram_gate.swap_activity(t)
            self.assertEqual(0.0, ram_gate.swapping_for(150.0))


if __name__ == '__main__':
    unittest.main()