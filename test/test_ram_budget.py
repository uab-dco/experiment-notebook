#!/usr/bin/env python3
"""Tests for the RAM-aware dispatching of rows (enb.ram_budget) and Experiment.dispatch_order.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/06"

import os
import unittest
from unittest import mock

import enb
import enb.atable as atable
from enb.config import options
import enb.experiment
import enb.ram_budget as ram_budget
from enb import icompression
from enb.config import options
from test_reuse_row_context import OptionContext
from codec_implementations import trivial_codecs


class FakeFuture:
    """Completes after a number of polls; records the peak weight of running futures."""
    running = {}
    peak = 0.0
    start_order = []

    def __init__(self, position, weight, polls):
        self.position, self.weight, self.polls = position, weight, polls
        FakeFuture.running[position] = weight
        FakeFuture.peak = max(FakeFuture.peak, sum(FakeFuture.running.values()))
        FakeFuture.start_order.append(position)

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



class ConcurrencyFuture(FakeFuture):
    """FakeFuture that records how many rows were running when it started."""
    concurrency = []

    def __init__(self, position, weight, polls):
        ConcurrencyFuture.concurrency.append(len(FakeFuture.running))
        super().__init__(position, weight, polls)


class FakeProbe:
    """Memory probe: the workers use `scale` times the weight of the running rows above an idle baseline."""

    def __init__(self, scale, available=10 ** 15):
        self.scale, self._available = scale, available

    def children_rss(self):
        return [100 * 2 ** 20] + [100 * 2 ** 20 + self.scale * w for w in FakeFuture.running.values()]

    def available(self):
        return self._available

    def total(self):
        return 10 ** 15


class TestDispatchSpeed(unittest.TestCase):
    def test_many_tiny_rows_are_started_in_linear_time(self):
        """Starting a row must not depend on how many rows are queued (it used to sum the cost of all of them)."""
        import time as time_module
        class QuickFuture:
            """Completes at the first poll; constant time to create."""

            def poll(self):
                return True

        rows = 40000
        weights = [3000] * rows
        starters = [QuickFuture for _ in range(rows)]
        start = time_module.time()
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", fake_get_completed_pending_ids):
            futures = ram_budget.dispatch_within_budget(starters, weights, budget=10 ** 12,
                                                        probe=FakeProbe(scale=0))
        elapsed = time_module.time() - start
        self.assertEqual(rows, len(futures))
        self.assertLess(elapsed, 5, f"{rows} tiny rows took {elapsed:.1f} s to dispatch")


class TestMemoryProbe(unittest.TestCase):
    def test_total_ram_is_read_once(self):
        probe = ram_budget.MemoryProbe()
        with mock.patch.object(probe._psutil, "virtual_memory", return_value=mock.Mock(total=123)) as virtual_memory:
            self.assertEqual(123, probe.total())
            self.assertEqual(123, probe.total())
            self.assertEqual(1, virtual_memory.call_count)

    def test_many_tiny_rows_with_the_real_probe(self):
        import time as time_module

        class QuickFuture:
            def poll(self):
                return True

        rows = 100000
        start = time_module.time()
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", lambda ids, timeout=0: (list(ids), [])):
            ram_budget.dispatch_within_budget([QuickFuture] * rows, [3000] * rows, budget=10 ** 12,
                                              probe=ram_budget.MemoryProbe())
        self.assertLess(time_module.time() - start, 3)


class OverheadProbe:
    """Every running row makes its worker use `overhead` bytes, whatever the size of the input."""

    def __init__(self, overhead, available=10 ** 15):
        self.overhead, self._available = overhead, available

    def children_rss(self):
        return [100 * 2 ** 20] + [100 * 2 ** 20 + self.overhead for _ in FakeFuture.running]

    def available(self):
        return self._available

    def total(self):
        return 10 ** 15


class TestMinRamScaleParameter(unittest.TestCase):
    def setUp(self):
        ram_budget._deprecation_issued[0] = False

    def test_defaults_and_new_name(self):
        self.assertEqual((options.ram_fraction, options.min_ram_scale), ram_budget.validate_parameters(None, None))
        self.assertEqual((0.5, 7.0), ram_budget.validate_parameters(0.5, 7))
        self.assertFalse(ram_budget._deprecation_issued[0])
        with self.assertRaises(ValueError):
            ram_budget.validate_parameters(0.5, -1)

    def test_old_name_works_with_one_warning(self):
        with mock.patch.object(enb.logger, "warn") as warn:
            self.assertEqual((0.5, 3.0), ram_budget.validate_parameters(0.5, input_ram_scale=3))
            self.assertEqual((0.5, 4.0), ram_budget.validate_parameters(0.5, input_ram_scale=4))
        self.assertEqual(1, warn.call_count)
        self.assertIn("min_ram_scale", warn.call_args[0][0])
        with mock.patch.object(enb.logger, "warn"):
            self.assertEqual((0.5, 2.0), ram_budget.validate_parameters(0.5, 2, 2))
            with self.assertRaisesRegex(ValueError, "different values"):
                ram_budget.validate_parameters(0.5, 2, 3)

    def test_tables_accept_both_names(self):
        table = atable.ATable(index="i", min_ram_scale=6)
        self.assertEqual(6.0, table.min_ram_scale)
        self.assertEqual(6.0, table.input_ram_scale)
        with mock.patch.object(enb.logger, "warn"):
            self.assertEqual(5.0, atable.ATable(index="i", input_ram_scale=5).min_ram_scale)


class TestMeasuredOverhead(unittest.TestCase):
    TINY = 1024

    def setUp(self):
        FakeFuture.running, FakeFuture.peak, FakeFuture.start_order = {}, 0.0, []
        ConcurrencyFuture.concurrency = []
        patcher = mock.patch.object(ram_budget, "PROBE_PERIOD", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def dispatch(self, probe, state, rows=30, budget=2 * 2 ** 30, polls=6):
        weights = [self.TINY] * rows
        starters = [(lambda i=i, w=w: ConcurrencyFuture(i, w, polls)) for i, w in enumerate(weights)]
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", fake_get_completed_pending_ids):
            return ram_budget.dispatch_within_budget(starters, weights, budget, probe=probe, state=state)

    def test_small_inputs_that_use_a_lot_of_ram_limit_the_next_rows_and_chunks(self):
        state = {}
        probe = OverheadProbe(overhead=500 * 2 ** 20)
        self.dispatch(probe, state)  # the first rows are all started before anything can be measured
        self.assertGreaterEqual(state["row_overhead"], 500 * 2 ** 20)
        ConcurrencyFuture.concurrency = []
        self.dispatch(probe, state)  # the next chunk knows: 2 GiB / 500 MiB = 4 rows at most
        self.assertLessEqual(max(ConcurrencyFuture.concurrency), 3)
        self.assertGreaterEqual(max(ConcurrencyFuture.concurrency), 1)

    def test_a_small_overhead_is_ignored(self):
        state = {}
        self.dispatch(OverheadProbe(overhead=10 * 2 ** 20), state)
        ConcurrencyFuture.concurrency = []
        self.dispatch(OverheadProbe(overhead=10 * 2 ** 20), state)
        self.assertGreater(max(ConcurrencyFuture.concurrency), 10)

    def test_many_small_rows_do_not_teach_a_big_ratio_for_big_rows(self):
        state = {}
        weights = [2 * 2 ** 20] * 100  # their sum is over the big row size
        starters = [(lambda i=i, w=w: FakeFuture(i, w, 5)) for i, w in enumerate(weights)]
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", fake_get_completed_pending_ids):
            ram_budget.dispatch_within_budget(starters, weights, 10 ** 12, probe=OverheadProbe(300 * 2 ** 20),
                                              state=state)
        self.assertEqual(1.0, state["factor"])

    def test_unreadable_memory_is_said_once_and_only_the_weights_are_used(self):
        class BlindProbe(FakeProbe):
            def children_rss(self):
                return []

        state = {}
        with mock.patch.object(enb.logger, "verbose") as verbose:
            self.dispatch(BlindProbe(scale=0), state, rows=12)
            self.dispatch(BlindProbe(scale=0), state, rows=12)
        messages = [c[0][0] for c in verbose.call_args_list if "cannot be read" in c[0][0]]
        self.assertEqual(1, len(messages))
        self.assertIn("min_ram_scale", messages[0])
        self.assertEqual(1.0, state["factor"])


class TestMeasuredScale(unittest.TestCase):
    BIG = 300 * 2 ** 20

    def setUp(self):
        FakeFuture.running, FakeFuture.peak, FakeFuture.start_order = {}, 0.0, []
        ConcurrencyFuture.concurrency = []
        patcher = mock.patch.object(ram_budget, "PROBE_PERIOD", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def dispatch(self, probe, rows=12, budget=5 * 2 ** 30):
        weights = [self.BIG] * rows
        starters = [(lambda i=i, w=w: ConcurrencyFuture(i, w, 5)) for i, w in enumerate(weights)]
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", fake_get_completed_pending_ids):
            return ram_budget.dispatch_within_budget(starters, weights, budget, probe=probe)

    def test_unmeasured_big_rows_count_several_times_their_input(self):
        self.dispatch(FakeProbe(scale=0))
        # 5 GiB budget, 300 MiB rows counted 4 times until one completes: the first wave has 4 rows, not 12
        self.assertEqual([0, 1, 2, 3], ConcurrencyFuture.concurrency[:4])
        self.assertLessEqual(ConcurrencyFuture.concurrency[4], 3)

    def test_rows_between_64_and_256_mib_are_bounded_too(self):
        weights = [150 * 2 ** 20] * 20
        starters = [(lambda i=i, w=w: ConcurrencyFuture(i, w, 200)) for i, w in enumerate(weights)]
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", fake_get_completed_pending_ids):
            ram_budget.dispatch_within_budget(starters, weights, 5 * 2 ** 30, probe=FakeProbe(scale=0))
        # 150 MiB rows count 4 times (600 MiB) until one completes: 5 GiB holds 8 of them in the first wave, not 20
        self.assertEqual(list(range(8)), ConcurrencyFuture.concurrency[:8])
        self.assertLessEqual(ConcurrencyFuture.concurrency[8], 7)

    def test_assumed_scale_is_dropped_when_a_big_row_completed(self):
        self.dispatch(FakeProbe(scale=0))
        # nothing measured above the input size: afterwards more rows than the assumed 4 run together
        self.assertGreater(max(ConcurrencyFuture.concurrency), 3)

    def test_measured_ratio_limits_the_rows_that_run_at_once(self):
        self.dispatch(FakeProbe(scale=30))
        # the workers use 30 times the input: 9 GB per row, over the budget: after the first measurement, rows run alone
        self.assertEqual(0, ConcurrencyFuture.concurrency[-1])
        self.assertLessEqual(ConcurrencyFuture.concurrency.count(0), 12)
        self.assertTrue(all(c <= 3 for c in ConcurrencyFuture.concurrency))
        self.assertGreaterEqual(sum(1 for c in ConcurrencyFuture.concurrency if c == 0), 6)

    def test_rows_are_held_when_the_available_ram_is_low_but_one_always_runs(self):
        futures = self.dispatch(FakeProbe(scale=0, available=1))
        self.assertEqual(12, len(futures))
        self.assertEqual({0}, set(ConcurrencyFuture.concurrency))

class TestDispatchWithinBudget(unittest.TestCase):
    def setUp(self):
        FakeFuture.running, FakeFuture.peak, FakeFuture.start_order = {}, 0.0, []

    def dispatch(self, weights, budget, polls=3):
        starters = [(lambda i=i, w=w: FakeFuture(i, w, polls)) for i, w in enumerate(weights)]
        completed = []
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", fake_get_completed_pending_ids):
            futures = ram_budget.dispatch_within_budget(starters, weights, budget, on_completed=completed.append)
        return futures, completed

    def test_budget_is_respected_and_order_kept(self):
        futures, completed = self.dispatch([10] * 12, budget=35)
        self.assertEqual(FakeFuture.start_order, list(range(12)))
        self.assertLessEqual(FakeFuture.peak, 35)
        self.assertGreaterEqual(FakeFuture.peak, 30)
        self.assertEqual(len(futures), 12)
        self.assertEqual(completed[-1], 12)

    def test_oversized_row_runs_alone(self):
        futures, _ = self.dispatch([5, 100, 5, 5], budget=20)
        self.assertEqual(len(futures), 4)
        self.assertEqual(FakeFuture.start_order, [0, 1, 2, 3])
        self.assertEqual(FakeFuture.peak, 100)

    def test_zero_weights_all_run_together(self):
        self.dispatch([0] * 6, budget=1)
        self.assertEqual(len(FakeFuture.start_order), 6)


class TestParameters(unittest.TestCase):
    def test_defaults_and_validation(self):
        self.assertEqual(ram_budget.validate_parameters(None, None), (0.8, 1.0))
        self.assertEqual(ram_budget.validate_parameters(0.5, 2), (0.5, 2.0))
        with self.assertRaises(ValueError):
            ram_budget.validate_parameters(-0.1, 1)
        with self.assertRaises(ValueError):
            ram_budget.validate_parameters(0.8, -1)

    def test_options_give_the_defaults(self):
        old = (options.ram_fraction, options.input_ram_scale)
        try:
            options.ram_fraction, options.input_ram_scale = 0.3, 4
            self.assertEqual(ram_budget.validate_parameters(None, None), (0.3, 4.0))
            self.assertEqual(ram_budget.validate_parameters(0.5, None), (0.5, 4.0))
        finally:
            options.ram_fraction, options.input_ram_scale = old

    def test_available_ram_is_positive(self):
        self.assertGreater(ram_budget.available_ram_bytes(), 0)

    def test_in_target_order(self):
        indices = [("a", "t1"), ("a", "t2"), ("b", "t1"), ("b", "t2")]
        locs = [atable.indices_to_internal_loc(i) for i in indices]
        needed = [("b", "t1"), ("a", "t2")]
        self.assertEqual(atable.ATable._in_target_order(indices, locs, needed), [("a", "t2"), ("b", "t1")])


class PlainExperiment(enb.experiment.Experiment):
    fake_available = None

    @atable.column_function("path_len")
    def set_path_len(self, index, row):
        row[_column_name] = len(index[0])

    def available_ram_bytes(self):
        return self.fake_available if self.fake_available is not None else super().available_ram_bytes()


class TestExperiments(OptionContext):
    def tasks(self):
        return [enb.experiment.ExperimentTask(param_dict=dict(p=p)) for p in (1, 2, 3)]

    def make_experiment(self, name, **kwargs):
        persistence = os.path.join(self.tmp, name)
        os.makedirs(persistence)
        return PlainExperiment(tasks=self.tasks(), dataset_paths=self.make_images(),
                               csv_experiment_path=os.path.join(persistence, "e.csv"),
                               csv_dataset_path=os.path.join(persistence, "d.csv"), **kwargs)

    def test_tiny_budget_gives_same_results(self):
        free = self.make_experiment("free", ram_fraction=0).get_df()
        tight_experiment = self.make_experiment("tight", ram_fraction=0.5, input_ram_scale=2)
        tight_experiment.fake_available = 100  # smaller than any row: rows run one at a time
        tight = tight_experiment.get_df()
        self.assertEqual(list(free.index), list(tight.index))
        self.assertEqual(list(free["path_len"]), list(tight["path_len"]))

    def test_budget_and_weights(self):
        exp = self.make_experiment("budget", ram_fraction=0.8, input_ram_scale=0.5)
        exp.fake_available = 1000
        self.assertEqual(exp._ram_budget_bytes(), 800)
        path = exp.target_file_paths[0]
        self.assertEqual(exp.row_input_bytes((path, "task")), os.path.getsize(os.path.join(options.project_root, path)))
        exp.ram_fraction = 0
        self.assertIsNone(exp._ram_budget_bytes())

    def test_default_row_input_bytes(self):
        exp = self.make_experiment("rib")
        real = os.path.join(self.tmp, "real.bin")
        with open(real, "wb") as f:
            f.write(b"x" * 1234)
        link = os.path.join(self.tmp, "link.bin")
        os.symlink(real, link)
        link2 = os.path.join(self.tmp, "link2.bin")
        os.symlink(link, link2)
        self.assertEqual(exp.row_input_bytes(real), 1234)
        self.assertEqual(exp.row_input_bytes(link2), 1234)  # dereferenced
        self.assertEqual(exp.row_input_bytes((link, "some_task")), 1234)
        self.assertEqual(exp.row_input_bytes([real, 3]), 1234)
        self.assertEqual(exp.row_input_bytes(self.tmp), 0)  # directory
        self.assertEqual(exp.row_input_bytes(os.path.join(self.tmp, "missing")), 0)
        self.assertEqual(exp.row_input_bytes(7), 0)
        self.assertEqual(exp.row_input_bytes(("not a path", 1)), 0)

    def test_table_with_path_index_gets_a_budget(self):
        class PathTable(atable.ATable):
            fake_available = 1000

            def available_ram_bytes(self):
                return self.fake_available

        table = PathTable(index="path")
        path = os.path.join(self.tmp, "f.bin")
        with open(path, "wb") as f:
            f.write(b"y" * 10)
        self.assertEqual(table.row_input_bytes(path), 10)
        self.assertEqual(table._ram_budget_bytes(), 800)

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
        exp = icompression.LosslessCompressionExperiment(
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
