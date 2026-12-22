#!/usr/bin/env python3
"""Tests for the RAM-aware dispatching of rows (enb.tables._ram_budget) and Experiment.dispatch_order.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/06"

import os
import subprocess
import sys
import time
import math
import unittest
from unittest import mock

import pandas as pd

import enb
from enb.config import options
from test_reuse_row_context import OptionContext
from codec_implementations import trivial_codecs

GB = 2 ** 30
MB = 2 ** 20


class FakeFuture:
    """A row that uses `footprint` bytes of RAM while it runs, and completes after a number of polls."""
    running = {}  # position -> footprint
    concurrency = []  # rows running when each row started
    start_order = []
    peak = 0

    def __init__(self, position, footprint, polls):
        FakeFuture.concurrency.append(len(FakeFuture.running))
        FakeFuture.start_order.append(position)
        self.position, self.footprint, self.polls = position, footprint, polls
        FakeFuture.running[position] = footprint
        FakeFuture.peak = max(FakeFuture.peak, sum(FakeFuture.running.values()))

    def poll(self):
        self.polls -= 1
        if self.polls <= 0:
            FakeFuture.running.pop(self.position, None)
            return True
        return False


def fake_get_completed_pending_ids(ids, timeout=0):
    done, pending = [], []
    for future in ids:
        (done if future.poll() else pending).append(future)
    return done, pending


class FakeMeter:
    """The memory in use is what was in use before plus what the running rows use (as soon as they start, or never if
    `visible` is False, as when they have not allocated it yet)."""

    def __init__(self, before=0, visible=True, total=10 ** 15, available=None):
        self.before, self.visible, self.host_total, self.available = before, visible, total, available

    def used(self):
        return self.before + (sum(FakeFuture.running.values()) if self.visible else 0)

    def host_available(self):
        return self.host_total - self.used() if self.available is None else self.available


def measured_model(footprint):
    """A model that already knows what the rows need."""
    model = enb.tables._ram_budget.MemoryModel()
    model.observe(None, 0, footprint)
    return model


class DispatcherCase(unittest.TestCase):
    def setUp(self):
        FakeFuture.running, FakeFuture.concurrency, FakeFuture.start_order, FakeFuture.peak = {}, [], [], 0

    def dispatch(self, footprints, target, sizes=None, polls=4, meter=None, **kwargs):
        starters = [(lambda i=i, f=f: FakeFuture(i, f, polls)) for i, f in enumerate(footprints)]
        kwargs.setdefault("footprint_of", lambda future: future.footprint)
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", fake_get_completed_pending_ids):
            return enb.tables._ram_budget.dispatch_within_budget(starters, sizes or [0] * len(footprints), target,
                                                     meter=meter or FakeMeter(), **kwargs)


class TestDispatch(DispatcherCase):
    def test_rows_are_packed_up_to_the_target_once_what_they_need_is_known(self):
        completed = []
        futures = self.dispatch([10 * GB] * 60, 100 * GB, on_completed=completed.append)
        self.assertEqual(60, len(futures))
        self.assertEqual(list(range(60)), FakeFuture.start_order)
        self.assertEqual(60, completed[-1])
        # 100 GiB hold 9 rows of 10 GiB (with the 10 % margin of the estimates)
        self.assertEqual(8, max(FakeFuture.concurrency))
        self.assertLessEqual(FakeFuture.peak, 100 * GB)
        self.assertGreaterEqual(FakeFuture.peak, 90 * GB)

    def test_only_a_few_rows_wait_in_the_queue_of_the_pool(self):
        """Rows given to the pool beyond its workers cannot be held back any more."""
        self.dispatch([GB] * 60, 1000 * GB, workers=8, state={"model": measured_model(GB)})
        self.assertEqual(8 + 2 - 1, max(FakeFuture.concurrency))
        self.assertEqual(60, len(FakeFuture.start_order))

    def test_rows_without_measurable_memory_get_a_long_queue(self):
        self.dispatch([0] * 2000, 1000 * GB, polls=1, workers=8)
        self.assertGreater(max(FakeFuture.concurrency), 100)

    def test_the_average_use_is_that_of_the_rows_that_are_computing(self):
        """Queued rows use no RAM: they must not make the running ones look smaller."""
        with mock.patch.object(enb.tables._ram_budget, "RAMP_SECONDS", 1e-9):
            self.dispatch([20 * GB] * 12, 100 * GB, polls=5, workers=2)
        self.assertLessEqual(max(FakeFuture.concurrency), 3)

    def test_only_a_few_rows_run_before_any_of_their_kind_finished(self):
        self.dispatch([GB] * 20, 100 * GB)
        self.assertEqual([0, 1], FakeFuture.concurrency[:2])
        self.assertLessEqual(FakeFuture.concurrency[2], 1)  # the third one waits for one to finish
        self.assertGreater(max(FakeFuture.concurrency), 10)  # then many run

    def test_the_number_of_unmeasured_rows_doubles_with_time(self):
        clock = [1000.0]

        def tick():
            clock[0] += 1
            return clock[0]

        with mock.patch.object(enb.tables._ram_budget, "RAMP_SECONDS", 5), mock.patch.object(enb.tables._ram_budget.time, "time", tick):
            self.dispatch([GB] * 30, 1000 * GB, polls=40)
        self.assertGreater(max(FakeFuture.concurrency), 8)  # long rows do not keep the rest waiting

    def test_the_ram_used_by_the_running_rows_limits_the_unmeasured_ones(self):
        with mock.patch.object(enb.tables._ram_budget, "RAMP_SECONDS", 1e-9):  # no limit from the number of unmeasured rows
            self.dispatch([40 * GB] * 8, 100 * GB, polls=5)
        self.assertLessEqual(FakeFuture.peak, 80 * GB)

    def test_ram_expected_but_not_used_yet_is_counted(self):
        state = {"model": enb.tables._ram_budget.MemoryModel()}
        state["model"].observe(None, 0, 30 * GB)
        self.dispatch([30 * GB] * 9, 100 * GB, state=state, meter=FakeMeter(visible=False))
        self.assertEqual(2, max(FakeFuture.concurrency))  # 3 rows of 33 GiB fit, although nothing is used yet

    def test_ram_used_by_others_is_not_given_to_rows(self):
        self.dispatch([10 * GB] * 40, 100 * GB, meter=FakeMeter(before=55 * GB))
        self.assertLessEqual(FakeFuture.peak, 45 * GB)

    def test_one_row_always_runs(self):
        with mock.patch.object(enb.logger, "warn") as warn:
            self.dispatch([50 * GB] * 4, 20 * GB, sizes=[20 * GB] * 4)
        self.assertEqual({0}, set(FakeFuture.concurrency))
        self.assertEqual(1, warn.call_count)

    def test_rows_wait_while_the_machine_has_little_ram_available(self):
        self.dispatch([GB] * 10, 100 * GB, meter=FakeMeter(total=100 * GB, available=GB))
        self.assertEqual({0}, set(FakeFuture.concurrency))

    def test_what_is_measured_is_kept_for_the_next_chunk(self):
        state = {}
        self.dispatch([10 * GB] * 20, 100 * GB, state=state)
        FakeFuture.concurrency = []
        self.dispatch([10 * GB] * 20, 100 * GB, state=state)
        self.assertEqual(list(range(9)), FakeFuture.concurrency[:9])  # packed from the start
        self.assertEqual(8, max(FakeFuture.concurrency))

    def test_each_kind_of_row_has_its_own_estimate(self):
        state = {}
        self.dispatch([30 * GB] * 6 + [GB] * 40, 100 * GB, keys=["heavy"] * 6 + ["light"] * 40, state=state)
        self.assertAlmostEqual(33 * GB, state["model"].estimate("heavy", 0), delta=1)
        self.assertAlmostEqual(1.1 * GB, state["model"].estimate("light", 0), delta=1)
        self.assertGreater(max(FakeFuture.concurrency), 20)

    def test_rows_that_cannot_be_measured_do_not_teach_anything(self):
        state = {}
        self.dispatch([GB] * 4, 100 * GB, state=state, footprint_of=lambda future: None)
        self.assertFalse(state["model"].is_measured(None, 0))

    def test_the_report_is_made_a_few_times_not_per_row(self):
        reports = []

        class Quick:
            def poll(self):
                return True

        with mock.patch.object(enb.parallel, "get_completed_pending_ids", lambda ids, timeout=0: (list(ids), [])):
            enb.tables._ram_budget.dispatch_within_budget([Quick] * 20000, [3000] * 20000, 100 * GB, meter=FakeMeter(),
                                              footprint_of=lambda future: 0, on_calibration=reports.append)
        self.assertTrue(0 < len(reports) < 50)
        for report in reports:
            self.assertEqual({"scale", "row_bytes", "started", "hold", "used", "target"}, set(report))


class TestLiveLimits(DispatcherCase):
    """The limits that the user changes while the rows run (see enb.parallel._limits)."""

    def test_the_cap_of_rows_changes_while_the_rows_run(self):
        caps = {"now": 2}

        def live():
            return caps["now"], None

        def lower_later(count):  # after 10 rows finished, the cap goes up to 5
            if count >= 10:
                caps["now"] = 5

        self.dispatch([0] * 40, 100 * GB, live=live, on_completed=lower_later, footprint_of=lambda future: 0)
        self.assertGreater(max(FakeFuture.concurrency), 2)
        self.assertLessEqual(max(FakeFuture.concurrency), 5)
        self.assertLessEqual(max(FakeFuture.concurrency[:8]), 2)

    def test_quick_rows_are_not_all_queued_while_the_limits_can_change(self):
        """A row given to the pool cannot be taken back: a lower cap applies to the rows not given yet."""
        caps = {"now": None}
        started, at_change = [], []

        def lower_later(count):
            if count >= 40 and not at_change:
                caps["now"] = 2
                at_change.append(len(started))

        starters = [lambda i=i: (started.append(i), FakeFuture(i, 0, 4))[1] for i in range(2000)]
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", fake_get_completed_pending_ids):
            enb.tables._ram_budget.dispatch_within_budget(
                starters, [0] * 2000, 100 * GB, meter=FakeMeter(), footprint_of=lambda future: 0, workers=4,
                live=lambda: (caps["now"], None), on_completed=lower_later)
        self.assertLess(at_change[0], 500)  # not the whole table
        self.assertEqual(2000, len(started))

    def test_the_memory_target_changes_while_the_rows_run(self):
        targets = {"now": 100 * GB}

        def live():
            return None, targets["now"]

        def lower_later(count):
            if count >= 20:
                targets["now"] = 30 * GB

        self.dispatch([10 * GB] * 60, 100 * GB, live=live, on_completed=lower_later)
        self.assertGreaterEqual(max(FakeFuture.concurrency), 7)
        self.assertLessEqual(max(FakeFuture.concurrency[-10:]), 3)


class TestUnlimitedMemory(DispatcherCase):
    """With a `memory_limit` of 0 the rows of the local pool are dispatched too (`plan_memory` False), so that the limits that
    the user sets while the stage runs apply."""

    def test_nothing_holds_the_rows_back_but_the_queue_of_the_pool(self):
        # rows that are not measured yet, and a machine with no RAM available: nothing is held while there are workers
        self.dispatch([10 * GB] * 40, math.inf, plan_memory=False, workers=8,
                      meter=FakeMeter(total=100 * GB, available=GB))
        self.assertEqual(40, len(FakeFuture.start_order))
        self.assertEqual(8 + enb.tables._ram_budget.MIN_QUEUED_ROWS, max(FakeFuture.concurrency) + 1)

    def test_a_cpu_limit_and_a_memory_limit_set_while_the_rows_run_apply(self):
        limits = {"cap": None, "target": None}

        def live():
            return limits["cap"], limits["target"]

        def change(count):
            if count >= 10:
                limits["cap"] = 3
            if count >= 25:
                limits["cap"], limits["target"] = None, 30 * GB

        reports = []
        with mock.patch.object(enb.tables._ram_budget, "REPORT_PERIOD", 0):
            self.dispatch([10 * GB] * 60, math.inf, plan_memory=False, workers=8, live=live, on_completed=change,
                          state={"model": measured_model(10 * GB)}, on_calibration=reports.append)
        concurrency = FakeFuture.concurrency
        self.assertGreaterEqual(max(concurrency[:10]), 8)  # nothing limits them at first
        self.assertLessEqual(max(concurrency[16:25]), 3)  # the CPU limit
        self.assertLessEqual(max(concurrency[-10:]), 2)  # 30 GiB hold 2 rows of 10 GiB with the margin
        self.assertTrue(reports)  # what limits the rows is shown once the memory is planned
        self.assertTrue(all(report["target"] == 30 * GB for report in reports))


class TestSharedPeaks(DispatcherCase):
    """What is planned for rows that do not need their peaks at the same time."""

    class SwapMeter(FakeMeter):
        def __init__(self, free, **kwargs):
            super().__init__(**kwargs)
            self.free = free

        def swap_free(self):
            return self.free

    def concurrency(self, typical, swap):
        FakeFuture.running, FakeFuture.concurrency = {}, []  # several dispatches per test
        model = enb.tables._ram_budget.MemoryModel()
        for _ in range(200):
            model.observe(None, 0, 8 * GB, typical)
        self.dispatch([8 * GB] * 40, 80 * GB, state=dict(model=model), meter=self.SwapMeter(swap, visible=False),
                      details_of=lambda future: (typical, 0, False))
        return max(FakeFuture.concurrency) + 1

    def test_more_rows_run_if_they_use_less_than_their_peak_and_there_is_swap(self):
        sum_of_peaks = self.concurrency(typical=8 * GB, swap=100 * GB)  # rows that always need their peak
        self.assertEqual(sum_of_peaks, self.concurrency(typical=4 * GB, swap=0))  # nothing to absorb the peaks
        shared = self.concurrency(typical=4 * GB, swap=100 * GB)
        self.assertGreaterEqual(shared, sum_of_peaks + 2)
        self.assertLess(shared, 2 * sum_of_peaks)  # never planned below what they typically use
        # little swap: little more than without it
        self.assertEqual(sum_of_peaks + 1, self.concurrency(typical=4 * GB, swap=2 * 9 * GB))

    def test_the_discount(self):
        self.assertEqual(0, enb.tables._ram_budget._unshared_ram(4 * GB, 16 * GB ** 2, 100 * GB))  # one row: its peak
        self.assertAlmostEqual(3 * 4 * GB, enb.tables._ram_budget._unshared_ram(9 * 4 * GB, 9 * (4 * GB) ** 2, 100 * GB), delta=1)
        self.assertEqual(GB, enb.tables._ram_budget._unshared_ram(9 * 4 * GB, 9 * (4 * GB) ** 2, GB))

    def test_what_the_workers_keep_adds_to_the_ram_in_use_with_no_rows(self):
        # the workers keep 4 GB more after their first row, which the next ones do not need again
        for retained, expected in ((0, 11), (4 * GB, 6)):
            with self.subTest(retained=retained):
                FakeFuture.running, FakeFuture.concurrency = {}, []
                meter = FakeMeter(visible=False)
                # (no rows running only before the first one, as rows of different lengths overlap)
                meter.used = lambda: 90 * GB if FakeFuture.running else 0
                finished = []

                def details(future):
                    finished.append(future)
                    return None, retained if len(finished) <= 10 else 0, False

                starters = [(lambda i=i: FakeFuture(i, 8 * GB, 2 + i % 7)) for i in range(80)]
                with mock.patch.object(enb.parallel, "get_completed_pending_ids", fake_get_completed_pending_ids):
                    enb.tables._ram_budget.dispatch_within_budget(
                        starters, [0] * 80, 100 * GB, state=dict(model=measured_model(8 * GB)), meter=meter,
                        footprint_of=lambda future: 8 * GB, details_of=details)
                # 11 rows of 8.8 GB fit in 100 GB, and only 6 once the workers keep 40 GB
                self.assertEqual(expected, max(FakeFuture.concurrency[30:70]) + 1)


class TestWhyRowsAreHeld(DispatcherCase):
    def reasons(self, footprints, **kwargs):
        reports = []
        with mock.patch.object(enb.tables._ram_budget, "REPORT_PERIOD", 0):
            self.dispatch(footprints, kwargs.pop("target", 100 * GB), on_calibration=reports.append, **kwargs)
        return {report["hold"] for report in reports}

    def test_each_reason_is_told(self):
        Status = enb._console.reporting.Status
        self.assertEqual({None, Status.MEASURING}, self.reasons([GB] * 4))
        FakeFuture.running = {}
        self.assertEqual({None, Status.RAM_FULL},
                         self.reasons([40 * GB] * 6, state={"model": measured_model(40 * GB)}))
        FakeFuture.running = {}
        self.assertEqual({None, Status.RAM_LOW},
                         self.reasons([GB] * 4, meter=FakeMeter(total=100 * GB, available=GB),
                                      state={"model": measured_model(GB)}))

    def test_nothing_is_told_while_all_the_workers_are_busy(self):
        self.assertEqual({None}, self.reasons([40 * GB] * 6, workers=2, state={"model": measured_model(40 * GB)}))


class TestDispatchSpeed(unittest.TestCase):
    def test_many_tiny_rows_are_started_in_linear_time(self):
        """Starting a row must not depend on how many rows are queued."""
        class Quick:
            def poll(self):
                return True

        rows = 100000
        start = time.time()
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", lambda ids, timeout=0: (list(ids), [])):
            futures = enb.tables._ram_budget.dispatch_within_budget(
                [Quick] * rows, [3000 + i % 7000 for i in range(rows)], 100 * GB,
                meter=enb.tables._ram_budget.MemoryMeter(), footprint_of=lambda future: 0)
        self.assertEqual(rows, len(futures))
        self.assertLess(time.time() - start, 5)


class TestPercentileEstimate(unittest.TestCase):
    def test_a_percentile_of_the_finished_rows_is_expected_instead_of_the_largest(self):
        model = enb.tables._ram_budget.MemoryModel()
        for footprint in range(1, 21):
            model.observe("k", MB, footprint * GB)
        self.assertAlmostEqual(1.1 * 20 * GB, model.estimate("k", MB), delta=0.01 * GB)
        self.assertAlmostEqual(1.1 * 20 * GB, model.estimate("k", MB, percentile=100), delta=0.01 * GB)
        self.assertAlmostEqual(1.1 * 10.5 * GB, model.estimate("k", MB, percentile=50), delta=0.01 * GB)
        self.assertAlmostEqual(1.1 * 18.1 * GB, model.estimate("k", MB, percentile=90), delta=0.01 * GB)

    def test_the_minimum_scale_stands_for_what_is_not_measured_and_no_longer_applies_to_a_percentile_once_measured(self):
        model = enb.tables._ram_budget.MemoryModel()
        for footprint in range(1, 21):
            model.observe("k", GB, footprint * GB / 2)  # 0.5 to 10 GB for an input of 1 GB
        self.assertAlmostEqual(16 * GB, model.estimate("k", GB, min_scale=16.0), delta=0.01 * GB)  # the largest: the floor holds
        self.assertAlmostEqual(16 * GB, model.estimate("k", GB, min_scale=16.0, percentile=100), delta=0.01 * GB)
        self.assertAlmostEqual(1.1 * 5.25 * GB, model.estimate("k", GB, min_scale=16.0, percentile=50), delta=0.01 * GB)
        few = enb.tables._ram_budget.MemoryModel()
        for footprint in range(1, 6):
            few.observe("k", GB, footprint * GB / 2)
        self.assertAlmostEqual(16 * GB, few.estimate("k", GB, min_scale=16.0, percentile=50), delta=0.01 * GB)

    def test_with_few_rows_the_largest_is_used(self):
        model = enb.tables._ram_budget.MemoryModel()
        for footprint in range(1, 6):
            model.observe("k", MB, footprint * GB)
        self.assertAlmostEqual(1.1 * 5 * GB, model.estimate("k", MB, percentile=50), delta=0.01 * GB)

    def test_the_first_rows_of_the_workers_do_not_count_as_samples(self):
        model = enb.tables._ram_budget.MemoryModel()
        for _ in range(12):
            model.observe("k", MB, 9 * GB, first=True)
        self.assertEqual({}, model.samples)


class TestMemoryModel(unittest.TestCase):
    def test_a_fixed_cost_on_small_inputs_is_not_taken_as_a_ratio(self):
        """A codec needs about the same 4 GiB for any small input: that must not be read as a huge expansion factor
        and applied to larger inputs."""
        model = enb.tables._ram_budget.MemoryModel()
        for size in (MB, 2 * MB, 3 * MB):
            model.observe("codec", size, 4 * GB)
        self.assertAlmostEqual(4.4 * GB, model.estimate("codec", 2 * MB), delta=0.1 * GB)
        self.assertLess(model.estimate("codec", GB), 8 * GB)
        self.assertGreaterEqual(model.estimate("codec", GB), 4.4 * GB)

    def test_a_fixed_part_plus_a_proportional_part_is_learned(self):
        model = enb.tables._ram_budget.MemoryModel()
        for size in (10 * MB, 100 * MB, 400 * MB, GB):
            model.observe("k", size, 4 * GB + 10 * size)
        for size in (10 * MB, 200 * MB, GB, 2 * GB):
            needed = 4 * GB + 10 * size
            estimate = model.estimate("k", size)
            self.assertGreaterEqual(estimate, needed)  # never below what the rows need
            self.assertLessEqual(estimate, 1.4 * needed)

    def test_what_was_needed_for_smaller_inputs_is_expected_again(self):
        model = enb.tables._ram_budget.MemoryModel()
        model.observe("k", MB, 9 * GB)
        model.observe("k", 100 * MB, 2 * GB)
        self.assertGreaterEqual(model.estimate("k", 50 * MB), 9 * GB)

    def test_extrapolation_is_at_most_proportional(self):
        model = enb.tables._ram_budget.MemoryModel()
        model.observe("k", 100 * MB, GB)
        model.observe("k", 200 * MB, 4 * GB)  # a steep line between close sizes
        self.assertLessEqual(model.estimate("k", 2000 * MB), 1.1 * 40 * GB + 1)

    def test_sizes_not_measured_yet(self):
        model = enb.tables._ram_budget.MemoryModel()
        self.assertEqual(MB, model.estimate("k", MB))  # small inputs: their size
        self.assertEqual(4 * 200 * MB, model.estimate("k", 200 * MB))  # big inputs are assumed to expand
        model.observe("k", 10 * MB, GB)
        self.assertTrue(model.is_measured("k", 20 * MB))
        self.assertFalse(model.is_measured("k", 100 * MB))
        self.assertFalse(model.is_measured("other", MB))

    def test_min_ram_scale_is_a_lower_bound(self):
        model = enb.tables._ram_budget.MemoryModel()
        self.assertEqual(8 * GB, model.estimate("k", GB, min_scale=8))
        model.observe("k", GB, 2 * GB)
        self.assertEqual(8 * GB, model.estimate("k", GB, min_scale=8))


class TestFirstRows(unittest.TestCase):
    def test_the_first_row_of_a_worker_only_counts_while_there_is_nothing_else(self):
        model = enb.tables._ram_budget.MemoryModel()
        model.observe("k", GB, 9 * GB, first=True)
        self.assertTrue(model.is_measured("k", GB))
        self.assertAlmostEqual(1.1 * 9 * GB, model.estimate("k", GB), delta=1)
        model.observe("k", GB, 0)  # a row too short to be sampled does not tell what rows need
        self.assertAlmostEqual(1.1 * 9 * GB, model.estimate("k", GB), delta=1)
        self.assertTrue(model.observe("k", GB, 5 * GB))
        self.assertAlmostEqual(1.1 * 5 * GB, model.estimate("k", GB), delta=1)
        model.observe("k", GB, 12 * GB, first=True)  # and then first rows do not count
        self.assertAlmostEqual(1.1 * 5 * GB, model.estimate("k", GB), delta=1)

    def test_a_first_row_counts_if_the_others_needed_nothing(self):
        model = enb.tables._ram_budget.MemoryModel()
        model.observe("k", GB, 0)
        self.assertTrue(model.observe("k", GB, 9 * GB, first=True))
        self.assertAlmostEqual(1.1 * 9 * GB, model.estimate("k", GB), delta=1)

    def test_typical_ratio(self):
        model = enb.tables._ram_budget.MemoryModel()
        self.assertEqual(1.0, model.typical_ratio("k", GB))
        for _ in range(100):
            model.observe("k", GB, 8 * GB, 4 * GB)
        self.assertAlmostEqual(0.5, model.typical_ratio("k", GB), places=3)
        for _ in range(100):  # rows that need their peak all the time
            model.observe("k", GB, 8 * GB, 8 * GB)
        self.assertAlmostEqual(1.0, model.typical_ratio("k", GB), places=3)
        self.assertEqual(1.0, model.typical_ratio("k", 100 * GB))


# macOS keeps in the resident size of a process much of what it frees, and reuses it
freed_memory_leaves = unittest.skipIf(sys.platform == "darwin", "freed memory stays in the resident size on macOS")


class TestMeasuringRows(unittest.TestCase):
    """What a worker measures for each row (in this process here)."""

    def setUp(self):
        patcher = mock.patch.object(enb.tables._ram_budget, "SAMPLE_PERIOD", 0.05)
        patcher.start()
        self.addCleanup(patcher.stop)
        sys.__dict__.pop(enb.tables._ram_budget.SAMPLER_ATTRIBUTE, None)
        self.addCleanup(sys.__dict__.pop, enb.tables._ram_budget.SAMPLER_ATTRIBUTE, None)

    def footprint(self, compute):
        def row():
            compute()
            return pd.Series({"a": 1})

        return enb.tables._ram_budget.run_measured(row).attrs[enb.tables._ram_budget.FOOTPRINT_ATTRIBUTE]

    def test_the_peak_of_the_row_is_measured(self):
        def compute():
            data = bytearray(b"x") * (300 * MB)
            time.sleep(0.7)
            del data

        self.assertGreater(self.footprint(compute), 200 * MB)

    def test_the_programs_run_by_the_row_are_included(self):
        def compute():
            subprocess.run([sys.executable, "-I", "-c",
                            "import time; data = bytearray(b'x') * (300 * 2 ** 20); time.sleep(1.5)"], check=True)

        self.assertGreater(self.footprint(compute), 200 * MB)

    def attributes(self, compute):
        def row():
            compute()
            return pd.Series({"a": 1})

        return enb.tables._ram_budget.run_measured(row).attrs

    @freed_memory_leaves
    def test_what_the_worker_already_held_is_not_part_of_the_next_rows(self):
        kept = []

        def keeps():
            kept.append(bytearray(b"x") * (300 * MB))
            time.sleep(0.7)

        first = self.attributes(keeps)
        self.assertTrue(first[enb.tables._ram_budget.FIRST_ROW_ATTRIBUTE])
        self.assertGreater(first[enb.tables._ram_budget.RETAINED_ATTRIBUTE], 200 * MB)
        second = self.attributes(lambda: time.sleep(0.7))
        self.assertFalse(second[enb.tables._ram_budget.FIRST_ROW_ATTRIBUTE])
        self.assertLess(second[enb.tables._ram_budget.FOOTPRINT_ATTRIBUTE], 100 * MB)
        self.assertLess(abs(second[enb.tables._ram_budget.RETAINED_ATTRIBUTE]), 100 * MB)

        def releases():
            kept.clear()
            time.sleep(0.7)

        self.assertLess(self.attributes(releases)[enb.tables._ram_budget.RETAINED_ATTRIBUTE], -200 * MB)

    @freed_memory_leaves
    def test_the_typical_ram_of_a_row_is_its_average(self):
        def short_peak():
            time.sleep(0.5)
            data = bytearray(b"x") * (300 * MB)
            time.sleep(0.2)
            del data
            time.sleep(1.5)

        attributes = self.attributes(short_peak)
        self.assertGreater(attributes[enb.tables._ram_budget.FOOTPRINT_ATTRIBUTE], 200 * MB)
        self.assertLess(attributes[enb.tables._ram_budget.TYPICAL_ATTRIBUTE], 150 * MB)
        # with too few samples, the peak
        with mock.patch.object(enb.tables._ram_budget, "MIN_TYPICAL_SAMPLES", 10 ** 6):
            attributes = self.attributes(short_peak)
        self.assertEqual(attributes[enb.tables._ram_budget.FOOTPRINT_ATTRIBUTE], attributes[enb.tables._ram_budget.TYPICAL_ATTRIBUTE])

    def test_short_rows_are_not_sampled(self):
        self.assertEqual(0, self.footprint(lambda: None))

    def test_results_without_attributes_are_returned_unchanged(self):
        error = ValueError("x")
        self.assertIs(error, enb.tables._ram_budget.run_measured(lambda: error))

        class Failed:
            def get(self):
                raise error

        self.assertIsNone(enb.tables._ram_budget.result_footprint(Failed()))


class TestMemoryMeter(unittest.TestCase):
    def test_readings(self):
        meter = enb.tables._ram_budget.MemoryMeter()
        self.assertGreater(meter.used(), 0)
        self.assertGreater(meter.host_available(), 0)
        self.assertLessEqual(meter.used(), meter.host_total)

    def test_swapped_memory_does_not_count_as_in_use(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            for name, text in (("memory.current", str(50 * GB)), ("memory.swap.current", str(7 * GB)),
                               ("memory.swap.max", str(10 * GB)),
                               ("memory.stat", f"anon 1\ninactive_file {GB}\n")):
                with open(os.path.join(directory, name), "w") as f:
                    f.write(text)
            with mock.patch("psutil.swap_memory", lambda: mock.Mock(used=7 * GB, free=100 * GB)):
                meter = enb.tables._ram_budget.MemoryMeter()
                meter._cgroup_dir, meter._read_at = directory, 0
                self.assertEqual(49 * GB, meter.used())
                self.assertEqual(3 * GB, meter.swap_free())  # what the cgroup may still use
        # without a cgroup limit
        with mock.patch("psutil.swap_memory", lambda: mock.Mock(used=11 * GB, free=5 * GB)), \
                mock.patch("psutil.virtual_memory", lambda: mock.Mock(total=100 * GB, available=40 * GB)):
            meter = enb.tables._ram_budget.MemoryMeter()
            meter._cgroup_dir = None
            self.assertEqual(60 * GB, meter.used())
            self.assertEqual(5 * GB, meter.swap_free())

    def test_the_memory_of_a_process_includes_what_is_swapped_out(self):
        rollup = "Rss: 300 kB\nPss: 200 kB\nSwap: 150 kB\nSwapPss: 100 kB\n"
        with mock.patch("builtins.open", mock.mock_open(read_data=rollup)):
            self.assertEqual(300 * 1024, enb.tables._ram_budget._process_memory(1))

    def test_the_target_is_a_fraction_of_the_ram_within_the_cgroup_limit(self):
        meter = enb.tables._ram_budget.MemoryMeter()
        meter.host_total, meter.cgroup_limit = 100 * GB, None
        self.assertEqual(90 * GB, meter.target(0.9))
        meter.cgroup_limit = 95 * GB
        self.assertAlmostEqual(90 * GB, meter.target(0.9), delta=1)
        self.assertAlmostEqual(0.97 * 95 * GB, meter.target(0.99), delta=1)


class TestMinRamScaleParameter(unittest.TestCase):
    def setUp(self):
        enb.tables._ram_budget._deprecation_issued[0] = False

    def test_defaults_and_new_name(self):
        self.assertEqual((0.9, enb.tables._ram_budget.tuning.min_ram_scale), enb.tables._ram_budget.validate_parameters(None, None))
        self.assertEqual((0.5, 7.0), enb.tables._ram_budget.validate_parameters(0.5, 7))
        self.assertFalse(enb.tables._ram_budget._deprecation_issued[0])
        with self.assertRaises(ValueError):
            enb.tables._ram_budget.validate_parameters(0.5, -1)

    def test_old_name_works_with_one_warning(self):
        with mock.patch.object(enb.logger, "warn") as warn:
            self.assertEqual((0.5, 3.0), enb.tables._ram_budget.validate_parameters(0.5, input_ram_scale=3))
            self.assertEqual((0.5, 4.0), enb.tables._ram_budget.validate_parameters(0.5, input_ram_scale=4))
        self.assertEqual(1, warn.call_count)
        self.assertIn("min_ram_scale", warn.call_args[0][0])
        with mock.patch.object(enb.logger, "warn"):
            self.assertEqual((0.5, 2.0), enb.tables._ram_budget.validate_parameters(0.5, 2, 2))
            with self.assertRaisesRegex(ValueError, "different values"):
                enb.tables._ram_budget.validate_parameters(0.5, 2, 3)

    def test_tables_accept_both_names(self):
        table = enb.tables.Table(index="i", min_ram_scale=6)
        self.assertEqual(6.0, table.min_ram_scale)
        self.assertEqual(6.0, table.input_ram_scale)
        with mock.patch.object(enb.logger, "warn"):
            self.assertEqual(5.0, enb.tables.Table(index="i", input_ram_scale=5).min_ram_scale)


class TestMemoryLimit(unittest.TestCase):
    """The single parameter that limits the memory of the rows: a percentage, a fraction or a size."""

    def parse(self, value, total=2 ** 36, **kwargs):
        return enb._misc.parse_memory_limit(value, host_total=total, **kwargs)

    def test_forms(self):
        for value, expected in (("90%", 0.9), ("0.9", 0.9), (0.9, 0.9), ("120%", 1.2), (1.2, 1.2), ("24GB", 0.375),
                                ("24g", 0.375), ("1.5 GiB", 1.5 / 64), ("512M", 0.5 / 64), ("0", 0.0), (0, 0.0),
                                ("off", 0.0), (None, 0.0), (" 50 % ", 0.5)):
            self.assertAlmostEqual(expected, self.parse(value), msg=repr(value))

    def test_invalid(self):
        for value in ("abc", "-1", "-5%", "inf", "nan", "24x", True, "%", "GB"):
            with self.assertRaisesRegex(ValueError, "Invalid memory_limit"):
                self.parse(value)
        with self.assertRaisesRegex(ValueError, "Invalid ram_fraction"):
            self.parse("x", name="ram_fraction")
        with self.assertRaisesRegex(ValueError, "size is not allowed"):
            self.parse("24GB", allow_sizes=False)
        self.assertEqual(0.8, self.parse("80%", allow_sizes=False))

    def test_priority_and_swap(self):
        validate = enb.tables._ram_budget.validate_parameters
        self.assertEqual((0.5, 1.0), validate(None, None, None, "50%"))
        self.assertEqual((0.6, 1.0), validate("60%", None, None, None))  # former name
        self.assertEqual((0.5, 1.0), validate(0.6, None, None, "50%"))  # the new one has priority
        self.assertEqual((1.2, 1.0), validate(None, None, None, "120%"))  # over the RAM: the swap may be used
        self.assertEqual((0.0, 1.0), validate(None, None, None, "off"))
        saved = options.memory_limit, options.ram_fraction
        try:
            options.memory_limit = "70%"
            self.assertEqual((0.7, 1.0), validate(None, None))
            options.ram_fraction = "0.3"  # the option with its former name
            self.assertEqual((0.3, 1.0), validate(None, None))
        finally:
            options.memory_limit, options.ram_fraction = saved
        with self.assertRaises(ValueError):
            validate(None, None, None, "-1")

    def test_tables_take_it(self):
        self.assertEqual(0.8, enb.tables.Table(index="i", memory_limit="80%").ram_fraction)
        self.assertEqual(1.5, enb.tables.Table(index="i", memory_limit=1.5).ram_fraction)
        self.assertEqual(0.4, enb.tables.Table(index="i", ram_fraction=0.4).ram_fraction)

    def test_the_option_is_checked(self):
        saved = options.memory_limit
        try:
            options.memory_limit = "50%"
            self.assertEqual("50%", options.memory_limit)
            with self.assertRaisesRegex(ValueError, "Invalid memory_limit"):
                options.memory_limit = "lots"
        finally:
            options.memory_limit = saved


class TestParameters(unittest.TestCase):
    def test_defaults_and_validation(self):
        self.assertEqual(enb.tables._ram_budget.validate_parameters(None, None), (0.9, 1.0))
        self.assertEqual(enb.tables._ram_budget.validate_parameters(0.5, 2), (0.5, 2.0))
        with self.assertRaises(ValueError):
            enb.tables._ram_budget.validate_parameters(-0.1, 1)
        with self.assertRaises(ValueError):
            enb.tables._ram_budget.validate_parameters(0.8, -1)

    def test_options_give_the_defaults(self):
        old = (options.ram_fraction, enb.tables._ram_budget.tuning.input_ram_scale)
        try:
            options.ram_fraction, enb.tables._ram_budget.tuning.input_ram_scale = 0.3, 4
            self.assertEqual(enb.tables._ram_budget.validate_parameters(None, None), (0.3, 4.0))
            self.assertEqual(enb.tables._ram_budget.validate_parameters(0.5, None), (0.5, 4.0))
        finally:
            options.ram_fraction, enb.tables._ram_budget.tuning.input_ram_scale = old

    def test_available_ram_is_positive(self):
        self.assertGreater(enb.tables._ram_budget.available_ram_bytes(), 0)

    def test_in_target_order(self):
        indices = [("a", "t1"), ("a", "t2"), ("b", "t1"), ("b", "t2")]
        locs = [enb.tables.indices_to_internal_loc(i) for i in indices]
        needed = {locs[2], locs[1]}
        self.assertEqual(enb.Table._in_target_order(indices, locs, needed), [("a", "t2"), ("b", "t1")])


class PlainExperiment(enb.Experiment):
    fake_target = None

    @enb.tables.column_function("path_len")
    def set_path_len(self, index, row):
        row[_column_name] = len(index[0])

    def _ram_target_bytes(self):
        return self.fake_target if self.fake_target is not None else super()._ram_target_bytes()


class TestExperiments(OptionContext):
    def tasks(self):
        return [enb.experiments.ExperimentTask(param_dict=dict(p=p)) for p in (1, 2, 3)]

    def make_experiment(self, name, **kwargs):
        persistence = os.path.join(self.tmp, name)
        os.makedirs(persistence)
        return PlainExperiment(tasks=self.tasks(), dataset_paths=self.make_images(),
                               csv_experiment_path=os.path.join(persistence, "e.csv"),
                               csv_dataset_path=os.path.join(persistence, "d.csv"), **kwargs)

    def test_tiny_budget_gives_same_results(self):
        free = self.make_experiment("free", ram_fraction=0).get_df()
        tight_experiment = self.make_experiment("tight", ram_fraction=0.5, input_ram_scale=2)
        tight_experiment.fake_target = 100  # smaller than what is in use: rows run one at a time
        tight = tight_experiment.get_df()
        self.assertEqual(list(free.index), list(tight.index))
        self.assertEqual(list(free["path_len"]), list(tight["path_len"]))

    def test_target_and_kind_of_row(self):
        exp = self.make_experiment("budget", ram_fraction=0.5, min_ram_scale=0.5)
        meter = enb.tables._ram_budget.MemoryMeter()
        self.assertAlmostEqual(meter.target(0.5), exp._ram_target_bytes(), delta=1)
        path = exp.target_file_paths[0]
        self.assertEqual(exp.row_input_bytes((path, "task")), os.path.getsize(os.path.join(options.project_root, path)))
        keys = {exp.row_ram_key((path, task.name)) for task in exp.tasks}
        self.assertEqual({"PlainExperiment:ExperimentTask"}, keys)  # the class of the task, whatever its parameters
        self.assertEqual("PlainExperiment:None", exp.row_ram_key((path, "unknown")))
        self.assertEqual("DispatcherCase", type("DispatcherCase", (enb.Table,), {})(index="i").row_ram_key(3))
        exp.ram_fraction = 0
        self.assertIsNone(exp._ram_target_bytes())

    def test_default_row_input_bytes(self):
        exp = self.make_experiment("rib")
        real = os.path.join(self.tmp, "real.bin")
        with open(real, "wb") as f:
            f.write(b"x" * 1234)
        link = os.path.join(self.tmp, "link.bin")
        link2 = os.path.join(self.tmp, "link2.bin")
        try:
            os.symlink(real, link)
            os.symlink(link, link2)
        except OSError:  # Windows only lets some users make links
            self.skipTest("links cannot be made here")
        self.assertEqual(exp.row_input_bytes(real), 1234)
        self.assertEqual(exp.row_input_bytes(link2), 1234)  # dereferenced
        self.assertEqual(exp.row_input_bytes((link, "some_task")), 1234)
        self.assertEqual(exp.row_input_bytes([real, 3]), 1234)
        self.assertEqual(exp.row_input_bytes(self.tmp), 0)  # directory
        self.assertEqual(exp.row_input_bytes(os.path.join(self.tmp, "missing")), 0)
        self.assertEqual(exp.row_input_bytes(7), 0)
        self.assertEqual(exp.row_input_bytes(("not a path", 1)), 0)

    def test_rows_are_measured_and_learned_in_a_real_run(self):
        class PathTable(enb.Table):
            def column_size(self, index, row):
                return os.path.getsize(index)

        paths = []
        for i in range(6):
            paths.append(os.path.join(self.tmp, f"f{i}.bin"))
            with open(paths[-1], "wb") as f:
                f.write(b"y" * (10 + i))
        table = PathTable(index="path")
        df = table.get_df(target_indices=paths)
        self.assertEqual([10, 11, 12, 13, 14, 15], list(df["size"]))
        self.assertTrue(table._ram_state["model"].is_measured("PathTable", 15))

    def test_parameters_reach_table(self):
        persistence = os.path.join(self.tmp, "params")
        os.makedirs(persistence)
        exp = PlainExperiment(tasks=self.tasks(), dataset_paths=self.make_images(),
                              csv_experiment_path=os.path.join(persistence, "e.csv"),
                              csv_dataset_path=os.path.join(persistence, "d.csv"),
                              ram_fraction=0.3, input_ram_scale=4)
        self.assertEqual((exp.ram_fraction, exp.input_ram_scale), (0.3, 4.0))

    def test_compression_experiment_accepts_parameters(self):
        persistence = os.path.join(self.tmp, "comp")
        os.makedirs(persistence)
        exp = enb.compression.LosslessCompressionExperiment(
            codecs=[trivial_codecs.TrivialLosslessCodec()], dataset_paths=self.make_images(),
            csv_experiment_path=os.path.join(persistence, "e.csv"),
            csv_dataset_path=os.path.join(persistence, "d.csv"),
            ram_fraction=0.4, input_ram_scale=3)
        self.assertEqual((exp.ram_fraction, exp.input_ram_scale), (0.4, 3.0))
        df = exp.get_df()
        self.assertEqual(len(df), len(exp.target_file_paths))

    def test_dispatch_order(self):
        exp = PlainExperiment(tasks=self.tasks(), dataset_paths=self.make_images(),
                              csv_experiment_path=os.path.join(self.tmp, "e.csv"),
                              csv_dataset_path=os.path.join(self.tmp, "d.csv"))
        indices = [(f, t) for f in ("a", "b") for t in ("t1", "t2")]
        self.assertEqual(list(exp.order_for_dispatch(indices)), indices)
        exp.dispatch_order = "task"
        self.assertEqual([i[1] for i in exp.order_for_dispatch(indices)], ["t1", "t1", "t2", "t2"])
        exp.dispatch_order = "random"
        self.assertEqual(sorted(exp.order_for_dispatch(indices)), sorted(indices))
        exp.dispatch_order = "bogus"
        with self.assertRaises(ValueError):
            exp.order_for_dispatch(indices)


if __name__ == '__main__':
    unittest.main()


class TestAggressiveness(unittest.TestCase):
    """What the gate reserves for a row between its peak and what rows of its kind use on average."""

    def model(self):
        model = enb.tables._ram_budget.MemoryModel()
        model._typical_ratios[("k", model._size_class(100))] = 0.5
        return model

    def test_no_aggressiveness_reserves_the_peak(self):
        self.assertEqual(1000, self.model().reserved("k", 100, 1000, 0.0))

    def test_full_aggressiveness_reserves_what_is_typical(self):
        self.assertEqual(500, self.model().reserved("k", 100, 1000, 1.0))

    def test_unknown_ratio_reserves_the_peak(self):
        self.assertEqual(1000, self.model().reserved("other", 100, 1000, 1.0))

    def test_evictions_lower_it_and_time_restores_it(self):
        model = self.model()
        now = 1e6
        self.assertEqual(0.6, model.effective_aggressiveness(0.6, now))
        model.kills = [now]
        self.assertAlmostEqual(0.3, model.effective_aggressiveness(0.6, now))
        later = now + 20 * enb.tables._ram_budget.KILL_HALF_LIFE_SECONDS
        self.assertGreater(model.effective_aggressiveness(0.6, later), 0.59)
