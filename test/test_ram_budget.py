#!/usr/bin/env python3
"""Tests for the RAM-aware dispatching of rows (enb.ram_budget) and Experiment.dispatch_order.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/06"

import os
import subprocess
import sys
import time
import unittest
from unittest import mock

import pandas as pd

import enb
import enb.atable as atable
from enb.config import options
import enb.experiment
import enb.ram_budget as ram_budget
from enb import icompression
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
    model = ram_budget.MemoryModel()
    model.observe(None, 0, footprint)
    return model


class DispatcherCase(unittest.TestCase):
    def setUp(self):
        FakeFuture.running, FakeFuture.concurrency, FakeFuture.start_order, FakeFuture.peak = {}, [], [], 0

    def dispatch(self, footprints, target, sizes=None, polls=4, meter=None, **kwargs):
        starters = [(lambda i=i, f=f: FakeFuture(i, f, polls)) for i, f in enumerate(footprints)]
        kwargs.setdefault("footprint_of", lambda future: future.footprint)
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", fake_get_completed_pending_ids):
            return ram_budget.dispatch_within_budget(starters, sizes or [0] * len(footprints), target,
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
        with mock.patch.object(ram_budget, "RAMP_SECONDS", 1e-9):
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

        with mock.patch.object(ram_budget, "RAMP_SECONDS", 5), mock.patch.object(ram_budget.time, "time", tick):
            self.dispatch([GB] * 30, 1000 * GB, polls=40)
        self.assertGreater(max(FakeFuture.concurrency), 8)  # long rows do not keep the rest waiting

    def test_the_ram_used_by_the_running_rows_limits_the_unmeasured_ones(self):
        with mock.patch.object(ram_budget, "RAMP_SECONDS", 1e-9):  # no limit from the number of unmeasured rows
            self.dispatch([40 * GB] * 8, 100 * GB, polls=5)
        self.assertLessEqual(FakeFuture.peak, 80 * GB)

    def test_ram_expected_but_not_used_yet_is_counted(self):
        state = {"model": ram_budget.MemoryModel()}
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
            ram_budget.dispatch_within_budget([Quick] * 20000, [3000] * 20000, 100 * GB, meter=FakeMeter(),
                                              footprint_of=lambda future: 0, on_calibration=reports.append)
        self.assertTrue(0 < len(reports) < 50)
        for report in reports:
            self.assertEqual({"scale", "row_bytes", "started", "hold", "used", "target"}, set(report))


class TestWhyRowsAreHeld(DispatcherCase):
    def reasons(self, footprints, **kwargs):
        reports = []
        with mock.patch.object(ram_budget, "REPORT_PERIOD", 0):
            self.dispatch(footprints, kwargs.pop("target", 100 * GB), on_calibration=reports.append, **kwargs)
        return {report["hold"] for report in reports}

    def test_each_reason_is_told(self):
        Status = enb.reporting.Status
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
            futures = ram_budget.dispatch_within_budget(
                [Quick] * rows, [3000 + i % 7000 for i in range(rows)], 100 * GB,
                meter=ram_budget.MemoryMeter(), footprint_of=lambda future: 0)
        self.assertEqual(rows, len(futures))
        self.assertLess(time.time() - start, 5)


class TestMemoryModel(unittest.TestCase):
    def test_a_fixed_cost_on_small_inputs_is_not_taken_as_a_ratio(self):
        """A codec needs about the same 4 GiB for any small input: that must not be read as a huge expansion factor
        and applied to larger inputs."""
        model = ram_budget.MemoryModel()
        for size in (MB, 2 * MB, 3 * MB):
            model.observe("codec", size, 4 * GB)
        self.assertAlmostEqual(4.4 * GB, model.estimate("codec", 2 * MB), delta=0.1 * GB)
        self.assertLess(model.estimate("codec", GB), 8 * GB)
        self.assertGreaterEqual(model.estimate("codec", GB), 4.4 * GB)

    def test_a_fixed_part_plus_a_proportional_part_is_learned(self):
        model = ram_budget.MemoryModel()
        for size in (10 * MB, 100 * MB, 400 * MB, GB):
            model.observe("k", size, 4 * GB + 10 * size)
        for size in (10 * MB, 200 * MB, GB, 2 * GB):
            needed = 4 * GB + 10 * size
            estimate = model.estimate("k", size)
            self.assertGreaterEqual(estimate, needed)  # never below what the rows need
            self.assertLessEqual(estimate, 1.4 * needed)

    def test_what_was_needed_for_smaller_inputs_is_expected_again(self):
        model = ram_budget.MemoryModel()
        model.observe("k", MB, 9 * GB)
        model.observe("k", 100 * MB, 2 * GB)
        self.assertGreaterEqual(model.estimate("k", 50 * MB), 9 * GB)

    def test_extrapolation_is_at_most_proportional(self):
        model = ram_budget.MemoryModel()
        model.observe("k", 100 * MB, GB)
        model.observe("k", 200 * MB, 4 * GB)  # a steep line between close sizes
        self.assertLessEqual(model.estimate("k", 2000 * MB), 1.1 * 40 * GB + 1)

    def test_sizes_not_measured_yet(self):
        model = ram_budget.MemoryModel()
        self.assertEqual(MB, model.estimate("k", MB))  # small inputs: their size
        self.assertEqual(4 * 200 * MB, model.estimate("k", 200 * MB))  # big inputs are assumed to expand
        model.observe("k", 10 * MB, GB)
        self.assertTrue(model.is_measured("k", 20 * MB))
        self.assertFalse(model.is_measured("k", 100 * MB))
        self.assertFalse(model.is_measured("other", MB))

    def test_min_ram_scale_is_a_lower_bound(self):
        model = ram_budget.MemoryModel()
        self.assertEqual(8 * GB, model.estimate("k", GB, min_scale=8))
        model.observe("k", GB, 2 * GB)
        self.assertEqual(8 * GB, model.estimate("k", GB, min_scale=8))


class TestMeasuringRows(unittest.TestCase):
    """What a worker measures for each row (in this process here)."""

    def setUp(self):
        patcher = mock.patch.object(ram_budget, "SAMPLE_PERIOD", 0.05)
        patcher.start()
        self.addCleanup(patcher.stop)
        ram_budget._samplers.clear()
        self.addCleanup(ram_budget._samplers.clear)

    def footprint(self, compute):
        def row():
            compute()
            return pd.Series({"a": 1})

        return ram_budget.run_measured(row).attrs[ram_budget.FOOTPRINT_ATTRIBUTE]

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

    def test_short_rows_are_not_sampled(self):
        self.assertEqual(0, self.footprint(lambda: None))

    def test_results_without_attributes_are_returned_unchanged(self):
        error = ValueError("x")
        self.assertIs(error, ram_budget.run_measured(lambda: error))

        class Failed:
            def get(self):
                raise error

        self.assertIsNone(ram_budget.result_footprint(Failed()))


class TestMemoryMeter(unittest.TestCase):
    def test_readings(self):
        meter = ram_budget.MemoryMeter()
        self.assertGreater(meter.used(), 0)
        self.assertGreater(meter.host_available(), 0)
        self.assertLessEqual(meter.used(), meter.host_total)

    def test_swapped_memory_counts_as_in_use(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            for name, text in (("memory.current", str(50 * GB)), ("memory.swap.current", str(7 * GB)),
                               ("memory.stat", f"anon 1\ninactive_file {GB}\n")):
                with open(os.path.join(directory, name), "w") as f:
                    f.write(text)
            meter = ram_budget.MemoryMeter()
            meter._cgroup_dir, meter._read_at = directory, 0
            self.assertEqual(56 * GB, meter.used())
        # without a cgroup limit, the swap of the machine added since the meter was created
        swap = [mock.Mock(used=3 * GB)]
        with mock.patch("psutil.swap_memory", lambda: swap[0]), \
                mock.patch("psutil.virtual_memory", lambda: mock.Mock(total=100 * GB, available=40 * GB)):
            meter = ram_budget.MemoryMeter()
            meter._cgroup_dir = None
            self.assertEqual(60 * GB, meter.used())
            swap[0], meter._read_at = mock.Mock(used=11 * GB), 0
            self.assertEqual(68 * GB, meter.used())

    def test_the_memory_of_a_process_includes_what_is_swapped_out(self):
        rollup = "Rss: 300 kB\nPss: 200 kB\nSwap: 150 kB\nSwapPss: 100 kB\n"
        with mock.patch("builtins.open", mock.mock_open(read_data=rollup)):
            self.assertEqual(300 * 1024, ram_budget._process_memory(1))

    def test_the_target_is_a_fraction_of_the_ram_within_the_cgroup_limit(self):
        meter = ram_budget.MemoryMeter()
        meter.host_total, meter.cgroup_limit = 100 * GB, None
        self.assertEqual(90 * GB, meter.target(0.9))
        meter.cgroup_limit = 95 * GB
        self.assertAlmostEqual(90 * GB, meter.target(0.9), delta=1)
        self.assertAlmostEqual(0.97 * 95 * GB, meter.target(0.99), delta=1)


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


class TestParameters(unittest.TestCase):
    def test_defaults_and_validation(self):
        self.assertEqual(ram_budget.validate_parameters(None, None), (0.9, 1.0))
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
    fake_target = None

    @atable.column_function("path_len")
    def set_path_len(self, index, row):
        row[_column_name] = len(index[0])

    def _ram_target_bytes(self):
        return self.fake_target if self.fake_target is not None else super()._ram_target_bytes()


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
        tight_experiment.fake_target = 100  # smaller than what is in use: rows run one at a time
        tight = tight_experiment.get_df()
        self.assertEqual(list(free.index), list(tight.index))
        self.assertEqual(list(free["path_len"]), list(tight["path_len"]))

    def test_target_and_kind_of_row(self):
        exp = self.make_experiment("budget", ram_fraction=0.5, min_ram_scale=0.5)
        meter = ram_budget.MemoryMeter()
        self.assertAlmostEqual(meter.target(0.5), exp._ram_target_bytes(), delta=1)
        path = exp.target_file_paths[0]
        self.assertEqual(exp.row_input_bytes((path, "task")), os.path.getsize(os.path.join(options.project_root, path)))
        keys = {exp.row_ram_key((path, task.name)) for task in exp.tasks}
        self.assertEqual({"PlainExperiment:ExperimentTask"}, keys)  # the class of the task, whatever its parameters
        self.assertEqual("PlainExperiment:None", exp.row_ram_key((path, "unknown")))
        self.assertEqual("DispatcherCase", type("DispatcherCase", (atable.ATable,), {})(index="i").row_ram_key(3))
        exp.ram_fraction = 0
        self.assertIsNone(exp._ram_target_bytes())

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

    def test_rows_are_measured_and_learned_in_a_real_run(self):
        class PathTable(atable.ATable):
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
