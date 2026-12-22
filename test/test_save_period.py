#!/usr/bin/env python3
"""Tests for the adaptive chunk size driven by options.save_period (and the deprecated chunk_size override).
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import os
import tempfile
import time
import unittest
from unittest import mock

import pandas as pd
import rich.text

import enb
from enb.config import options


def setUpModule():
    # These tests are about the sizes that follow `save_period`, with small tables: the defaults (long chunks of at least 20
    # rows per worker, see the end of this file) are replaced
    chunks = enb.tables._chunks
    patches = [mock.patch.object(chunks, "CHUNK_ROUNDS", 4), mock.patch.object(chunks, "CHUNK_SECONDS", 0.0),
               mock.patch.object(chunks, "CONTINUOUS_FIRST_ROWS", None)]
    for patch in patches:
        patch.start()
    unittest.addModuleCleanup(lambda: [patch.stop() for patch in patches])


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def simulate(chunker, clock, total_rows, cost_of_row, checkpoint=0.0):
    """Process total_rows with the chunker and return the list of chunk sizes. cost_of_row(i) is the time
    (s) of row i."""
    sizes = []
    done = 0
    while done < total_rows:
        size = min(chunker.next_chunk_size(), total_rows - done)
        clock.now += sum(cost_of_row(i) for i in range(done, done + size)) + checkpoint
        chunker.chunk_done(size)
        sizes.append(size)
        done += size
    return sizes


class TestAdaptiveChunker(unittest.TestCase):
    def make(self, save_period=1.0, workers=4):
        clock = FakeClock()
        return enb.tables._chunks.AdaptiveChunker(save_period=save_period, workers=workers, clock=clock), clock

    def test_probe_size(self):
        for workers, expected in ((1, 16), (2, 16), (4, 16), (5, 20), (8, 32)):
            chunker, _ = self.make(workers=workers)
            self.assertEqual(chunker.next_chunk_size(), expected)

    def test_converges_to_the_save_period_for_constant_cost(self):
        chunker, clock = self.make(save_period=1.0)
        sizes = simulate(chunker, clock, 20000, lambda i: 0.001)
        self.assertEqual(sizes[0], 16)
        self.assertLessEqual(sizes[1], 4 * sizes[0])
        for size in sizes[-3:-1]:
            self.assertAlmostEqual(size, 1000, delta=50)

    def test_checkpoint_time_is_counted(self):
        chunker, clock = self.make(save_period=1.0)
        sizes = simulate(chunker, clock, 20000, lambda i: 0.001, checkpoint=0.5)
        # chunk time = size * 0.001 + 0.5 = 1 -> size = 500
        self.assertAlmostEqual(sizes[-2], 500, delta=40)

    def test_reacts_to_cost_change(self):
        chunker, clock = self.make(save_period=1.0)
        sizes = simulate(chunker, clock, 40000, lambda i: 0.001 if i < 20000 else 0.01)
        converged = [s for s in sizes if 900 <= s <= 1100]
        self.assertTrue(converged)
        self.assertLess(sizes[-2], 150)
        self.assertGreater(sizes[-2], 70)
        # Shrinking is not limited
        chunker, clock = self.make(save_period=1.0)
        simulate(chunker, clock, 5000, lambda i: 0.001)
        before = chunker.last_size
        clock.now += 0  # keep the same clock
        chunker.next_chunk_size()
        clock.now += 100.0
        chunker.chunk_done(1000)
        # The rate is smoothed (alpha 0.5): the first reaction is halfway, and shrinking is not limited
        first = chunker.next_chunk_size()
        self.assertLess(first, before * 0.6)
        clock.now += 100.0
        chunker.chunk_done(first)
        self.assertLess(chunker.next_chunk_size(), first * 0.6)

    def test_bounds(self):
        chunker, clock = self.make(save_period=1.0, workers=4)
        sizes = simulate(chunker, clock, 200, lambda i: 100.0)
        # The minimum is reached by growing at most 4 times per chunk, from the probe
        self.assertTrue(all(s >= chunker.min_chunk for s in sizes[3:-1]))
        self.assertEqual(chunker.min_chunk, enb.tables._chunks.CHUNK_ROUNDS * 4)
        chunker, clock = self.make(save_period=10 ** 9, workers=1)
        sizes = simulate(chunker, clock, 10 ** 7, lambda i: 1e-6)
        self.assertLessEqual(max(sizes), enb.tables._chunks.MAX_ADAPTIVE_CHUNK_SIZE)
        self.assertEqual(max(sizes), enb.tables._chunks.MAX_ADAPTIVE_CHUNK_SIZE)

    def test_growth_is_limited_to_four(self):
        chunker, clock = self.make(save_period=100.0)
        previous = chunker.next_chunk_size()
        clock.now += 1e-3  # a lucky, very fast chunk
        chunker.chunk_done(previous)
        for _ in range(5):
            size = chunker.next_chunk_size()
            self.assertLessEqual(size, 4 * previous)
            previous = size
            clock.now += 1e-3
            chunker.chunk_done(size)

    def test_rows_already_stored_take_no_time(self):
        chunker, _ = self.make(save_period=1.0)
        sizes = []
        for _ in range(12):
            size = chunker.next_chunk_size()
            sizes.append(size)
            chunker.chunk_done(size)  # the clock does not advance
        self.assertEqual(sizes[:4], [16, 64, 256, 1024])
        self.assertEqual(sizes[-1], enb.tables._chunks.MAX_ADAPTIVE_CHUNK_SIZE)

    def test_invalid_period(self):
        with self.assertRaises(ValueError):
            enb.tables._chunks.AdaptiveChunker(save_period=0, workers=2)


class TestContinuousChunks(unittest.TestCase):
    def test_by_default_chunks_are_long_and_have_many_rows_per_worker(self):
        chunks = enb.tables._chunks
        with mock.patch.object(chunks, "CHUNK_ROUNDS", 20), mock.patch.object(chunks, "CHUNK_SECONDS", 24 * 3600.0):
            clock = FakeClock()
            chunker = chunks.AdaptiveChunker(save_period=max(3600.0, chunks.CHUNK_SECONDS), workers=48,
                                             clock=clock)
            self.assertEqual(960, chunker.next_chunk_size())  # 20 rows per worker, whatever the save period
            clock.now += 8 * 3600  # rows of 23 minutes: 960 rows with 48 workers
            chunker.chunk_done(960)
            self.assertEqual(2880, chunker.next_chunk_size())  # a day of rows at that rate


    def test_by_default_a_table_is_a_single_chunk(self):
        with mock.patch.object(enb.tables._chunks, "CONTINUOUS_FIRST_ROWS", 2 ** 17), \
                mock.patch.object(enb.tables._chunks, "get_default_workers", lambda: 48):
            chunks = list(enb.tables._chunks.iter_chunks(list(range(12288)), None, True))
            self.assertEqual([12288], [len(chunk) for chunk in chunks])
            chunker = enb.tables._chunks.AdaptiveChunker(save_period=3600, workers=4, first_rows=100)
            self.assertEqual(100, chunker.next_chunk_size())


class TestIterChunks(unittest.TestCase):
    def test_fixed_adaptive_and_single(self):
        items = list(range(100))
        self.assertEqual([len(c) for c in enb.tables._chunks.iter_chunks(items, 30, False)], [30, 30, 30, 10])
        self.assertEqual([len(c) for c in enb.tables._chunks.iter_chunks(items, None, False)], [100])
        clock = FakeClock()
        chunker = enb.tables._chunks.AdaptiveChunker(save_period=1, workers=1, clock=clock)
        chunks = list(enb.tables._chunks.iter_chunks(items, None, True, chunker))
        self.assertEqual([x for c in chunks for x in c], items)
        self.assertEqual([len(c) for c in chunks], [16, 64, 20])
        self.assertEqual(list(enb.tables._chunks.iter_chunks([], None, True)), [])

    def test_resolve(self):
        old = options.chunk_size, enb.tables._chunks._chunk_size_deprecation_warned
        enb.tables._chunks._chunk_size_deprecation_warned = True
        try:
            options.chunk_size = None
            self.assertEqual(enb.tables._chunks.resolve_chunking(None), (None, True))
            self.assertEqual(enb.tables._chunks.resolve_chunking(-1), (None, False))
            self.assertEqual(enb.tables._chunks.resolve_chunking(5), (5, False))
            options.chunk_size = 7
            self.assertEqual(enb.tables._chunks.resolve_chunking(None), (7, False))
            self.assertEqual(enb.tables._chunks.resolve_chunking(5), (5, False))
            with self.assertRaises(SyntaxError):
                enb.tables._chunks.resolve_chunking(0)
        finally:
            options.chunk_size, enb.tables._chunks._chunk_size_deprecation_warned = old


class FailingTable(enb.Table):
    def column_value(self, index, row):
        if index % 4 == 0:
            raise ValueError(f"bad input {index}")
        return index


class SleepingTable(enb.Table):
    chunk_sizes = None

    def get_df_one_chunk(self, target_indices, *args, **kwargs):
        if self.chunk_sizes is not None:
            self.chunk_sizes.append(len(target_indices))
        return super().get_df_one_chunk(target_indices, *args, **kwargs)

    def column_square(self, index, row):
        time.sleep(0.005)
        return index * index


class SleepingExperiment(enb.Experiment):
    chunk_sizes = None

    def get_df_one_chunk(self, target_indices, *args, **kwargs):
        if self.chunk_sizes is not None:
            self.chunk_sizes.append(len(target_indices))
        return super().get_df_one_chunk(target_indices, *args, **kwargs)

    def column_double(self, index, row):
        time.sleep(0.005)
        return len(index[0]) * 2


class SavePeriodCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = os.path.realpath(self._tmp.name)
        self._old = (options.cpu_limit, options.save_period, options.chunk_size, options.base_tmp_dir,
                     options.persistence_dir, options.base_dataset_dir, enb.tables._chunks._chunk_size_deprecation_warned)
        enb.tables._chunks._chunk_size_deprecation_warned = False
        options.cpu_limit = 2
        options.save_period = 0.3
        options.chunk_size = None
        options.base_tmp_dir = self.tmp
        options.persistence_dir = os.path.join(self.tmp, "persistence")
        options.base_dataset_dir = self.tmp
        self.warnings = []
        self._old_warn = enb.logger.warn
        enb.logger.warn = lambda msg, *a, **k: self.warnings.append(str(msg))

    def tearDown(self):
        enb.logger.warn = self._old_warn
        (options.cpu_limit, options.save_period, options.chunk_size, options.base_tmp_dir,
         options.persistence_dir, options.base_dataset_dir, enb.tables._chunks._chunk_size_deprecation_warned) = self._old
        self._tmp.cleanup()
        enb.tables.forget_failed_rows()  # else the analyses of the tests that run afterwards are skipped

    def deprecation_messages(self):
        return [w for w in self.warnings if "chunk_size is deprecated" in w]

    @staticmethod
    def stable(df):
        return df[[c for c in df.columns if not c.startswith("row_") and "time" not in c]]

    @staticmethod
    def chunks_only(sizes, total):
        """Drop the final read of the whole table, which is made when there is more than one chunk."""
        return sizes[:-1] if len(sizes) > 1 and sizes[-1] == total else sizes


class SlowLastRowTable(enb.Table):
    """The last row takes long, and records how many rows are stored by the time it ends."""
    slow_index = 7

    def column_stored_meanwhile(self, index, row):
        if index != self.slow_index:
            return -1
        time.sleep(3.0)
        return enb.tables._storage.ParquetStore(self.persistence_folder, self.private_index_column).row_count


class TestFinishedRowsAreStoredWhileTheChunkRuns(SavePeriodCase):
    """A chunk may take much longer than expected: the rows that finish must not wait for it to be stored."""

    def run_table(self, ram_fraction, **kwargs):
        table = SlowLastRowTable(index="i", ram_fraction=ram_fraction, progress_report_period=0.1,
                                 csv_support_path=os.path.join(self.tmp, "slow.csv"))
        df = table.get_df(target_indices=list(range(8)), chunk_size=-1, **kwargs)  # a single chunk
        store = enb.tables._storage.ParquetStore(table.persistence_folder, table.private_index_column)
        return table, df, store

    def check(self, ram_fraction):
        _, df, store = self.run_table(ram_fraction)
        # while the slow row ran, the other seven were already stored
        self.assertEqual(7, list(df["stored_meanwhile"])[-1])
        self.assertEqual(8, len(df))
        self.assertEqual(8, store.row_count)  # each row stored once
        # computing them again replaces the stored rows (also those stored while the chunk ran)
        _, df, store = self.run_table(ram_fraction, overwrite=True)
        self.assertEqual(8, list(df["stored_meanwhile"])[-1])
        self.assertEqual(8, store.row_count)

    def test_with_the_ram_aware_dispatch(self):
        self.check(ram_fraction=0.9)

    def test_without_a_ram_limit(self):
        self.check(ram_fraction=0)

    def test_the_saver_stores_the_new_results_once_per_period(self):
        from unittest import mock
        clock = [0.0]
        stored = []
        saver = enb.tables._chunks._FinishedRowSaver(10, stored.append, clock=lambda: clock[0])
        first, second = object(), object()
        with mock.patch.object(enb.parallel, "get", lambda futures: [f"result {id(f)}" for f in futures]):
            saver.add([first])
            self.assertEqual([], stored)  # not yet
            clock[0] = 11
            saver.add([first, second])  # the first one is not taken twice
            self.assertEqual([[f"result {id(first)}", f"result {id(second)}"]], stored)
            clock[0] = 30
            saver.add([first, second])
            self.assertEqual(1, len(stored))  # nothing new
        error = ValueError("failed row")
        with mock.patch.object(enb.parallel, "get", lambda futures: [error]):
            clock[0] = 60
            saver.add([object()])
        self.assertEqual([], stored[-1])  # failed rows are not stored


class TestAdaptiveTable(SavePeriodCase):
    N = 600

    def table(self, name, record=True):
        table = SleepingTable(index="i", csv_support_path=os.path.join(self.tmp, f"{name}.csv"))
        table.chunk_sizes = [] if record else None
        return table

    def test_a_failed_row_is_logged_with_its_reason_as_soon_as_it_is_seen(self):
        table = FailingTable(index="i", csv_support_path=os.path.join(self.tmp, "failing.csv"))
        table.get_df(target_indices=list(range(1, 41)))  # 10 rows fail
        told = [w for w in self.warnings if "failed in" in w]
        self.assertTrue(told, self.warnings)
        self.assertIn("A row of FailingTable failed in", told[0])
        self.assertIn("bad input", told[0])
        # the first ones one by one, then when the failures of the machine reach 10
        self.assertEqual(4, len(told), told)
        self.assertIn("(10 failed there so far)", told[-1])

    def test_the_rows_that_finished_are_stored_when_the_computation_is_interrupted(self):
        # With a save period that never comes, stopping the run (Ctrl-C) still stores what finished
        table = self.table("interrupted", record=False)
        add = enb.tables._chunks._FinishedRowSaver.add

        def interrupting(saver, completed):
            add(saver, completed)
            if len(saver._seen) >= 30:
                raise KeyboardInterrupt

        options.save_period = 10 ** 6
        with mock.patch.object(enb.tables._chunks._FinishedRowSaver, "add", interrupting):
            with self.assertRaises(KeyboardInterrupt):
                table.get_df(target_indices=list(range(self.N)))
        stored = self.table("interrupted", record=False).load_saved_df(columns=["square"])
        self.assertGreaterEqual(len(stored), 30)

    def test_get_df_one_chunk_shows_loading_collecting_and_saving_activity(self):
        # get_df_one_chunk is expected to wrap its calls to _load_rows, parallel.get and _checkpoint in
        # progress_tracker.activity("loading")/("collecting")/("saving"), in that order, so the jobs bar
        # shows what it is doing instead of looking idle while there are no running jobs.
        import contextlib

        class RecordingTracker:
            def __init__(self):
                self.activities = []

            def update_chunk_stored_rows(self, n):
                pass

            def update_chunk_completed_rows(self, n):
                pass

            def update_running_jobs(self, n):
                pass

            @contextlib.contextmanager
            def activity(self, name, detail=None):
                self.activities.append(("enter", name))
                try:
                    yield
                finally:
                    self.activities.append(("exit", name))

        table = self.table("activity_check")
        target_columns = [c for c in table.column_to_properties.keys() if c not in table.ignored_columns]
        tracker = RecordingTracker()
        table.get_df_one_chunk(target_indices=list(range(5)), target_columns=target_columns,
                               fill_needed=True, overwrite=False, run_sanity_checks=False,
                               progress_tracker=tracker)
        self.assertEqual(tracker.activities, [("enter", "loading"), ("exit", "loading"),
                                              ("enter", "preparing"), ("exit", "preparing"),
                                              ("enter", "collecting"), ("exit", "collecting"),
                                              ("enter", "saving"), ("exit", "saving")])

        # A second call with everything already stored still shows "loading" (there is still a persistence
        # read), but no "collecting" or "saving" (nothing to compute or checkpoint).
        tracker2 = RecordingTracker()
        table.get_df_one_chunk(target_indices=list(range(5)), target_columns=target_columns,
                               fill_needed=True, overwrite=False, run_sanity_checks=False,
                               progress_tracker=tracker2)
        self.assertEqual(tracker2.activities, [("enter", "loading"), ("exit", "loading")])

    def test_chunk_sizes_adapt_and_results_equal_fixed_chunking(self):
        indices = list(range(self.N))
        adaptive = self.table("adaptive")
        start = time.time()
        df_adaptive = adaptive.get_df(target_indices=indices)
        total_time = time.time() - start
        sizes = self.chunks_only(adaptive.chunk_sizes, self.N)
        self.assertEqual(sum(sizes), self.N)
        self.assertEqual(sizes[0], max(4 * 2, 16))
        self.assertGreater(max(sizes), sizes[0])
        self.assertGreater(len(sizes), 1)
        # About one checkpoint per save_period (loose bounds for slow machines)
        self.assertLessEqual(len(sizes), 3 * total_time / options.save_period + 3)
        self.assertEqual(self.deprecation_messages(), [])

        fixed = self.table("fixed", record=False)
        df_fixed = fixed.get_df(target_indices=indices, chunk_size=7)
        pd.testing.assert_frame_equal(self.stable(df_adaptive), self.stable(df_fixed))
        self.assertEqual(list(df_adaptive.index), list(df_fixed.index))

    def test_chunk_size_overrides_save_period_and_warns_once(self):
        enb.tables._chunks._chunk_size_deprecation_warned = False
        table = self.table("fixed")
        table.get_df(target_indices=list(range(40)), chunk_size=10)
        self.assertEqual(self.chunks_only(table.chunk_sizes, 40), [10, 10, 10, 10])
        self.assertEqual(len(self.deprecation_messages()), 1)
        self.assertIn("save_period", self.deprecation_messages()[0])
        table = self.table("fixed2")
        table.get_df(target_indices=list(range(40)), chunk_size=20)
        self.assertEqual(len(self.deprecation_messages()), 1)

    def test_option_chunk_size_overrides_save_period(self):
        enb.tables._chunks._chunk_size_deprecation_warned = False
        options.chunk_size = 15
        table = self.table("opt")
        table.get_df(target_indices=list(range(45)))
        self.assertEqual(self.chunks_only(table.chunk_sizes, 45), [15, 15, 15])
        self.assertEqual(len(self.deprecation_messages()), 1)
        # An explicit argument wins over the option
        table = self.table("opt2")
        table.get_df(target_indices=list(range(40)), chunk_size=20)
        self.assertEqual(self.chunks_only(table.chunk_sizes, 40), [20, 20])

    def test_negative_chunk_size_is_a_single_chunk(self):
        enb.tables._chunks._chunk_size_deprecation_warned = False
        table = self.table("single")
        table.get_df(target_indices=list(range(100)), chunk_size=-1)
        self.assertEqual(table.chunk_sizes, [100])
        self.assertEqual(self.deprecation_messages(), [])

    def test_small_tables_are_one_chunk(self):
        table = self.table("small")
        table.get_df(target_indices=list(range(10)))
        self.assertEqual(table.chunk_sizes, [10])

    def test_stored_rows_do_not_need_computation(self):
        table = self.table("stored")
        table.get_df(target_indices=list(range(50)), chunk_size=25)
        table = self.table("stored")
        df = table.get_df(target_indices=list(range(50)))
        self.assertEqual(list(df["square"]), [i * i for i in range(50)])

    def test_save_period_option(self):
        options.save_period = "2.5"
        self.assertEqual(options.save_period, 2.5)
        with self.assertRaises(ValueError):
            options.save_period = 0


class TestAdaptiveExperiment(SavePeriodCase):
    def experiment(self, name, record=True):
        for i in range(30):
            with open(os.path.join(self.tmp, f"file{i:02d}.raw"), "wb") as f:
                f.write(b"x" * (i + 1))
        tasks = [enb.experiments.ExperimentTask(param_dict=dict(t=t)) for t in range(3)]
        exp = SleepingExperiment(
            tasks=tasks, dataset_paths=[os.path.join(self.tmp, f"file{i:02d}.raw") for i in range(30)],
            csv_experiment_path=os.path.join(self.tmp, f"{name}.csv"),
            csv_dataset_path=os.path.join(self.tmp, f"{name}_d.csv"))
        exp.chunk_sizes = [] if record else None
        return exp

    def test_the_progress_stays_open_while_the_results_are_loaded(self):
        events = []

        class Watcher(enb._console.reporting.Reporter):
            def on_change(self, progress):
                events.append(progress.status)

            def on_stop(self, progress):
                events.append("stop")

        exp = self.experiment("watched", record=False)
        exp.progress_reporters = lambda progress: [Watcher()]
        original = enb.Table.get_df

        def get_df(table, *args, **kwargs):
            if table is exp and kwargs.get("chunk_size") == 90:
                events.append("loading the results")
            return original(table, *args, **kwargs)

        from unittest import mock
        with mock.patch.object(enb.tables.table.Table, "get_df", get_df):
            df = exp.get_df()
        self.assertEqual(90, len(df))
        position = events.index("loading the results")
        self.assertEqual(enb._console.reporting.Status.LOADING, events[position - 1])
        self.assertGreater(events.index("stop"), position)

    def test_adaptive_experiment_equals_fixed_chunking(self):
        adaptive = self.experiment("adaptive")
        df_adaptive = adaptive.get_df()
        total = 90
        sizes = adaptive.chunk_sizes
        # Experiment calls Table.get_df per chunk (a single chunk each) and finally reads the whole table
        self.assertEqual(sum(sizes[:-1]) if len(sizes) > 1 else sum(sizes), total)
        self.assertEqual(sizes[0], 16)
        self.assertEqual(self.deprecation_messages(), [])
        df_fixed = self.experiment("fixed", record=False).get_df(chunk_size=7)
        self.assertEqual(len(df_fixed), total)
        self.assertEqual(list(df_adaptive.index), list(df_fixed.index))
        pd.testing.assert_frame_equal(self.stable(df_adaptive), self.stable(df_fixed))
        self.assertEqual(len(self.deprecation_messages()), 1)

    def test_experiment_chunk_size_overrides(self):
        enb.tables._chunks._chunk_size_deprecation_warned = False
        exp = self.experiment("fixed")
        exp.get_df(chunk_size=30)
        self.assertEqual(exp.chunk_sizes[:3], [30, 30, 30])
        self.assertEqual(len(self.deprecation_messages()), 1)


class TestProgressTrackerAdaptive(unittest.TestCase):
    def test_adaptive_and_fixed_trackers(self):
        table = SleepingTable(index="i")
        tracker = enb._console.reporting.TableProgress(table, 100, None)
        self.assertTrue(tracker.adaptive)
        self.assertIsNone(tracker.chunk_count)
        tracker.update_chunk_completed_rows(5)
        self.assertEqual(tracker.completed_rows, 5)
        tracker.complete_chunk(rows=16)
        tracker.update_chunk_completed_rows(10)
        self.assertEqual(tracker.completed_rows, 26)
        tracker.complete_chunk(rows=64)
        tracker.update_chunk_completed_rows(0)
        self.assertEqual(tracker.completed_rows, 80)
        box = enb._console.progress.ConsoleReporter(tracker)
        column = enb._console.progress._JobsProgressColumn(box)
        rendered = column.get_render_str()
        self.assertIn("Jobs", rich.text.Text.from_markup(rendered).plain)
        self.assertNotIn("Chunks", rendered)
        # The jobs bar shows the running/allowed jobs inside it, and the running fraction of the CPUs by color
        plain = lambda: rich.text.Text.from_markup(column.get_render_str()).plain
        tracker.max_jobs = 4
        narrow = box.jobs_bar_width()  # a line with room for the jobs bar only
        complete = "[" + box.style_bar_complete + "]"
        for running in (0, 1, 2, 4, 10):
            tracker.update_running_jobs(running)
            self.assertEqual(tracker.running_jobs, min(running, 4))
            label = f" Jobs:{min(running, 4)}/4 "  # the figure right after the name (see close_figure)
            self.assertIn(label, plain())
            jobs_markup = column.get_render_str(narrow)
            jobs_text = rich.text.Text.from_markup(jobs_markup).plain
            if running == 0:
                self.assertNotIn(complete, jobs_markup)  # only the outline
                self.assertNotIn("━", jobs_text)
            else:
                self.assertIn(complete, jobs_markup)
            if running >= 4:
                self.assertNotIn("─", jobs_text)  # the whole jobs bar is filled
        del box

        fixed = enb._console.reporting.TableProgress(table, 100, 25)
        self.assertFalse(fixed.adaptive)
        self.assertEqual(fixed.chunk_count, 4)
        fixed.complete_chunk()
        fixed.update_chunk_completed_rows(5)
        self.assertEqual(fixed.completed_rows, 30)
        del fixed
        table.get_df(target_indices=[1])


if __name__ == '__main__':
    unittest.main()
