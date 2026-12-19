#!/usr/bin/env python3
"""Tests for the contract between the tables, the logger and what reports them (enb/_console/reporting.py).
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/25"

import contextlib
import dataclasses
import json
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

import dill

import enb
from enb.config import options


class Recorder(enb._console.reporting.Reporter):
    """Records what it is told. It holds a lock, so it cannot be serialized, as an interface might not."""

    def __init__(self, log_level=None):
        self.log_level = log_level
        self.lock = threading.Lock()
        self.events, self.snapshots, self.messages = [], [], []

    def on_start(self, progress):
        self.events.append("start")

    def on_change(self, progress):
        self.snapshots.append((progress.status, progress.completed_rows, progress.running_jobs))

    def on_stop(self, progress):
        self.events.append("stop")
        self.last = progress.snapshot()

    def on_log(self, message):
        self.messages.append(message)


class SquareTable(enb.Table):
    recorder = None

    def column_square(self, index, row):
        return index * index

    def progress_reporters(self, progress):
        return super().progress_reporters(progress) + ([self.recorder] if self.recorder else [])


class ReportingCase(unittest.TestCase):
    def setUp(self):
        factories, log = list(enb._console.reporting.Reporters.progress_factories), list(enb._console.reporting.Reporters.log)

        def restore():
            enb._console.reporting.Reporters.progress_factories[:] = factories
            enb._console.reporting.Reporters.log[:] = log

        self.addCleanup(restore)


class TestTableReporters(ReportingCase):
    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        enb._console.reporting.Reporters.progress_factories.clear()  # no console box

    def compute(self, table_class=SquareTable, **kwargs):
        table = table_class(index="i", csv_support_path=os.path.join(self._tmp.name, "t.csv"), **kwargs)
        return table, table.get_df(target_indices=list(range(6)), overwrite=True)

    def check_recorder(self, recorder, ram_fraction):
        self.assertEqual(["start", "stop"], recorder.events)
        statuses = [status for status, _, _ in recorder.snapshots]
        self.assertIn(enb._console.reporting.Status.PREPARING, statuses)
        self.assertIn(enb._console.reporting.Status.LOADING, statuses)
        self.assertIn(enb._console.reporting.Status.SAVING, statuses)
        # With the local pool the dispatcher starts the rows also with a ram_fraction of 0, so that the limits that the user
        # sets while the stage runs apply: rows are not all handed at once (only with ray)
        self.assertNotIn(enb._console.reporting.Status.SUBMITTING, statuses)
        self.assertEqual(6, recorder.last.completed_rows)
        self.assertTrue(recorder.last.finished)
        self.assertIsNone(recorder.last.status)

    def test_a_reporter_of_a_table_is_told_what_happens(self):
        for ram_fraction in (0.9, 0):
            table_class = type("T", (SquareTable,), {"recorder": Recorder()})
            _, df = self.compute(table_class, ram_fraction=ram_fraction)
            self.assertEqual([i * i for i in range(6)], list(df["square"]))
            self.check_recorder(table_class.recorder, ram_fraction)

    def test_reporters_for_all_the_tables_need_not_be_serializable(self):
        recorder = Recorder(log_level="debug")
        enb._console.reporting.Reporters.progress_factories.append(lambda progress: recorder)
        enb._console.reporting.Reporters.log.append(recorder)
        enb._console.reporting.cpu_usage()  # keeps process objects, which cannot be serialized either
        for module in (enb._console.reporting, enb.logger, enb._console.progress):
            dill.dumps(module)  # dill may copy whole modules into what the workers get
        _, df = self.compute()
        self.assertEqual(6, len(df))
        self.assertEqual(["start", "stop"], recorder.events)
        self.assertTrue(recorder.messages)

    def test_stored_rows_count_at_once_while_the_rest_of_the_chunk_is_computed(self):
        """After a restart, a chunk may be mostly stored: those rows must not wait for the chunk to end."""

        class Counting(Recorder):
            def on_change(self, progress):
                self.snapshots.append((progress.status, progress.completed_rows))

        self.compute()  # rows 0 to 5 are stored
        for ram_fraction in (0.9, 0):
            recorder = Counting()
            table_class = type("T", (SquareTable,), {"recorder": recorder})
            table = table_class(index="i", csv_support_path=os.path.join(self._tmp.name, f"{ram_fraction}.csv"),
                                ram_fraction=ram_fraction)
            table.get_df(target_indices=[0, 2, 4, 6, 8, 10], chunk_size=-1)  # scattered among those computed next
            recorder.snapshots.clear()
            table.get_df(target_indices=list(range(12)), chunk_size=-1)
            counts = [completed for status, completed in recorder.snapshots if status != enb._console.reporting.Status.LOADING]
            first = next(count for count in counts if count)
            self.assertEqual(6, first, counts)  # the stored ones, before any of the others is computed
            self.assertEqual(sorted(counts[counts.index(6):]), counts[counts.index(6):])  # never back
            self.assertEqual(12, recorder.last.completed_rows)

    def test_the_progress_stays_open_while_the_complete_table_is_loaded(self):
        class Watcher(Recorder):
            def on_change(self, progress):
                self.events.append((progress.status, progress.completed_rows))

            def on_log(self, message):
                if "loaded df with 6 rows" in message.text:
                    self.events.append("complete table loaded")

        # computed in two chunks, and then all stored
        for chunk_size in (3, -1):
            watcher = Watcher(log_level="debug")
            enb._console.reporting.Reporters.log.append(watcher)
            table_class = type("T", (SquareTable,), {"recorder": watcher})
            table = table_class(index="i", csv_support_path=os.path.join(self._tmp.name, "loaded.csv"))
            df = table.get_df(target_indices=list(range(6)), chunk_size=chunk_size)
            enb._console.reporting.Reporters.log.remove(watcher)
            self.assertEqual(6, len(df))
            events = watcher.events[:watcher.events.index("stop")]
            self.assertIn("complete table loaded", events, watcher.events)
            before = events[:len(events) - events[::-1].index("complete table loaded") - 1]
            self.assertEqual((enb._console.reporting.Status.LOADING, 6), [e for e in before if isinstance(e, tuple)][-1])
            self.assertEqual(1, watcher.events.count("complete table loaded"))  # loaded once, inside the box

    def test_each_load_of_the_stored_table_logs_a_single_debug_message(self):
        table, _ = self.compute()
        recorder = Recorder(log_level="debug")
        enb._console.reporting.Reporters.log.append(recorder)

        def loading_messages():
            return [m for m in recorder.messages if "df" in m.text.split() or "persistence at" in m.text
                    or "serialized objects" in m.text]

        table.load_saved_df(run_sanity_checks=False)
        messages = loading_messages()
        self.assertEqual(1, len(messages), [m.text for m in messages])
        self.assertEqual("debug", messages[0].level)
        self.assertRegex(messages[0].text, r"^SquareTable loaded df with 6 rows from '.*' \(took \d+\.\d\ds\)\.$")
        recorder.messages.clear()
        missing = SquareTable(index="i", csv_support_path=os.path.join(self._tmp.name, "none.csv"))
        recorder.messages.clear()
        missing.load_saved_df()
        messages = loading_messages()
        self.assertEqual(["debug"], [m.level for m in messages], [m.text for m in messages])

    def test_without_reporters_nothing_is_reported(self):
        self.assertIsNone(enb._console.reporting.create_progress(SquareTable(index="i"), 3, None))
        _, df = self.compute()
        self.assertEqual(6, len(df))

    def test_a_reporter_that_fails_is_dropped_and_the_table_is_computed(self):
        class Broken(enb._console.reporting.Reporter):
            def on_change(self, progress):
                raise RuntimeError("broken interface")

        enb._console.reporting.Reporters.progress_factories.append(lambda progress: Broken())
        recorder = Recorder()  # not a mock of the logger: the workers get a copy of what the table refers to
        enb._console.reporting.Reporters.log.append(recorder)
        _, df = self.compute()
        self.assertEqual(6, len(df))
        warnings = [m.text for m in recorder.messages if "broken interface" in m.text]
        self.assertEqual(1, len(warnings), warnings)

    def test_the_console_is_the_default_reporter(self):
        enb._console.reporting.Reporters.progress_factories.append(enb._console.progress.console_reporter)
        for verbose, disabled, expected in ((1, False, 1), (2, False, 1), (0, False, 0), (1, True, 0)):
            with mock.patch.object(enb._console.progress, "options", mock.Mock(verbose=verbose, disable_progress_bar=disabled)):
                progress = enb._console.reporting.create_progress(SquareTable(index="i"), 3, None)
            self.assertEqual(expected, 0 if progress is None else len(progress.reporters))


class Watching(Recorder):
    """A reporter that keeps the summary, as the console does with the info level."""

    def on_start(self, progress):
        super().on_start(progress)
        progress.watch_summary()


class OddFails(SquareTable):
    def column_square(self, index, row):
        if index % 2:
            raise ValueError("odd")
        return index * index


class TestRowsOfEachHost(ReportingCase):
    """Which rows of a get_df each host computed (all of them in this machine without a cluster)."""

    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        enb._console.reporting.Reporters.progress_factories.clear()  # no console box

    def get(self, indices, base=SquareTable, name="rows", **kwargs):
        recorder = Watching()
        table = type("T", (base,), {"recorder": recorder})(
            index="i", csv_support_path=os.path.join(self._tmp.name, f"{name}.csv"), **kwargs.pop("table", {}))
        table.get_df(target_indices=list(indices), **kwargs)
        return recorder

    def check(self, recorder, rows, failed=0):
        hosts = recorder.last.node_rows
        self.assertEqual([(socket.gethostname(), True, rows, failed)],
                         [(h["name"], h["head"], h["rows"], h["failed_rows"]) for h in hosts])
        if rows:
            self.assertGreater(hosts[0]["row_seconds"], 0)
        self.assertEqual((rows, failed), (recorder.last.summary[0]["rows"], recorder.last.summary[0]["failed_rows"]))

    def test_only_the_rows_computed_by_this_call_are_counted(self):
        for ram_fraction in (0.9, 0):
            options = dict(table=dict(ram_fraction=ram_fraction), name=str(ram_fraction))
            # several chunks, each with periodic saving of its finished rows
            self.check(self.get(range(10), chunk_size=3, **options), 10)
            options = dict(table=dict(ram_fraction=ram_fraction), name=str(ram_fraction))
            self.check(self.get(range(15), **options), 5)
            recorder = self.get(range(15), **dict(table={}, name=str(ram_fraction)))
            self.assertEqual([], recorder.last.node_rows)  # all stored
            self.assertEqual(0, recorder.last.summary[0]["rows"])

    def test_rows_saved_while_the_others_are_computed_count_once(self):
        self.addCleanup(setattr, options, "save_period", options.save_period)
        options.save_period = 1e-9
        self.check(self.get(range(12), chunk_size=-1), 12)

    def test_failed_rows_are_counted_apart(self):
        self.addCleanup(setattr, options, "verbose", options.verbose)
        options.verbose = -1  # the errors of the rows are not printed
        self.addCleanup(enb.tables.forget_failed_rows)
        for ram_fraction in (0.9, 0):
            recorder = Watching()
            table = type("T", (OddFails,), {"recorder": recorder})(
                index="i", csv_support_path=os.path.join(self._tmp.name, f"f{ram_fraction}.csv"),
                ram_fraction=ram_fraction)
            self.assertEqual(3, len(table.get_df(target_indices=list(range(6)), chunk_size=-1)))
            self.check(recorder, 3, failed=3)

    def test_nothing_is_counted_if_no_reporter_keeps_the_summary(self):
        recorder = Recorder()
        table = type("T", (SquareTable,), {"recorder": recorder})(
            index="i", csv_support_path=os.path.join(self._tmp.name, "unwatched.csv"))
        table.get_df(target_indices=list(range(4)))
        self.assertEqual(([], []), (recorder.last.node_rows, recorder.last.summary))


class TestModel(ReportingCase):
    def model(self, rows=100):
        return enb._console.reporting.TableProgress(SquareTable(index="i"), rows, None)

    def test_the_snapshot_has_plain_values_only(self):
        model = self.model()
        model.update_chunk_completed_rows(10)
        with model.activity("saving", "3 rows"):
            snapshot = model.snapshot()
        self.assertEqual(("SquareTable", 100, 10, "saving", "3 rows"),
                         (snapshot.table_name, snapshot.row_count, snapshot.completed_rows, snapshot.status,
                          snapshot.status_detail))
        json.dumps(dataclasses.asdict(snapshot))

    def test_activities_nest_and_only_known_statuses_are_accepted(self):
        model = self.model()
        model.update_calibration(dict(hold=enb._console.reporting.Status.RAM_FULL))
        model.running_jobs = 1
        self.assertEqual(enb._console.reporting.Status.RAM_FULL, model.status)
        with model.activity(enb._console.reporting.Status.SUBMITTING, "0/9"):
            model.update_status_detail("5/9")
            self.assertEqual(("submitting", "5/9"), (model.status, model.status_detail))
            with model.activity("saving"):
                self.assertEqual(("saving", None), (model.status, model.status_detail))
            self.assertEqual("5/9", model.status_detail)
        self.assertEqual(enb._console.reporting.Status.RAM_FULL, model.status)  # what the dispatcher said
        model.update_running_jobs(0)
        self.assertIsNone(model.status)
        with self.assertRaises(ValueError):
            with model.activity("dancing"):
                pass
        with self.assertRaises(KeyError):
            with model.activity("saving"):
                raise KeyError
        self.assertIsNone(model.status)

    def test_stored_rows_are_not_part_of_the_speed(self):
        clock = [100.0]
        with mock.patch.object(enb._console.reporting.time, "monotonic", lambda: clock[0]):
            model = self.model(rows=1000)
            model.update_chunk_stored_rows(500)  # chunk of 600 rows, 500 of them stored
            self.assertEqual(500, model.completed_rows)
            self.assertIsNone(model.speed)
            for computed in (10, 20, 30):
                clock[0] += 5
                model.update_chunk_completed_rows(computed)
            self.assertEqual(530, model.completed_rows)
            self.assertAlmostEqual(2.0, model.speed)
            model.update_chunk_completed_rows(100)
            model.complete_chunk(rows=600)
            speed = model.speed
            model.update_chunk_stored_rows(400)  # the next chunk is all stored
            model.update_chunk_completed_rows(0)
            self.assertEqual(1000, model.completed_rows)
            self.assertEqual(speed, model.speed)

    def test_the_rows_loaded_from_persistence_are_counted(self):
        model = self.model(rows=1000)
        self.assertEqual(0, model.stored_rows)
        model.update_chunk_stored_rows(300)
        self.assertEqual(300, model.stored_rows)
        model.complete_chunk(rows=400)
        self.assertEqual(300, model.stored_rows)  # kept after the chunk
        model.update_chunk_stored_rows(50)
        self.assertEqual(350, model.stored_rows)
        self.assertEqual(350, model.snapshot().stored_rows)

    def test_each_host_has_its_own_speed_and_plot_over_the_period_of_the_whole_computation(self):
        clock = [100.0]
        with mock.patch.object(enb._console.reporting.time, "monotonic", lambda: clock[0]):
            model = self.model(rows=1000)
            self.assertIsNone(model.host_speed("nobody"))
            self.assertEqual([], model.host_speed_history("nobody", 4))
            for _ in range(40):  # the local host computes 1 row each second, the node 3 every second after 20 s
                clock[0] += 1
                model.add_computed_row(None, 1.0)
                model.update_chunk_completed_rows(model.completed_rows + 1)
                if clock[0] > 120:
                    model._host_rows.setdefault("node", enb._console.reporting._HostRows("node", False, 100.0))
                    for _ in range(3):
                        model._host_rows["node"].add(1.0, False)
                    model.update_chunk_completed_rows(model.completed_rows + 3)
            local = model.host_speed(model._host_rows[None].name)
            self.assertAlmostEqual(1.0, local, delta=0.1)
            self.assertGreater(model.host_speed("node"), 1.2 * local)  # it was faster, for a shorter time
            self.assertAlmostEqual(3.0, model.speed, delta=0.5)
            total = model.speed_history(4)
            node = model.host_speed_history("node", 4)
            host = model.host_speed_history(model._host_rows[None].name, 4)
            self.assertEqual(4, len(total))
            self.assertEqual(4, len(node))
            for a, b, c in zip(total, node, host):
                self.assertAlmostEqual(a, b + c, delta=0.2)  # the plots of the hosts add up to the total
            self.assertEqual(0, node[0])  # the node started later

    def test_speed_and_time_remaining(self):
        clock = [100.0]
        with mock.patch.object(enb._console.reporting.time, "monotonic", lambda: clock[0]):
            model = self.model()
            self.assertIsNone(model.speed)
            self.assertIsNone(model.time_remaining)
            for completed in (10, 20, 30):
                model.update_chunk_completed_rows(completed)
                clock[0] += 5
            self.assertAlmostEqual(2.0, model.speed)  # 20 rows in the 10 s after the first sample
            self.assertEqual(35, model.time_remaining)
            self.assertAlmostEqual(15, model.elapsed)
            model.complete_chunk(rows=30)
            model.update_chunk_completed_rows(70)
            self.assertTrue(model.finished)
            self.assertEqual(0, model.time_remaining)

    def test_no_estimate_of_the_time_that_remains_from_the_first_rows_that_end(self):
        clock = [100.0]
        with mock.patch.object(enb._console.reporting.time, "monotonic", lambda: clock[0]):
            model = self.model(rows=1000)
            model.max_jobs = 8
            for completed in (1, 2, 3, 4):
                clock[0] += 300
                model.update_chunk_completed_rows(completed)
            self.assertIsNotNone(model.speed)
            self.assertIsNone(model.time_remaining)  # 4 rows computed by 8 workers that started together: it says nothing
            for completed in range(5, 12):
                clock[0] += 30
                model.update_chunk_completed_rows(completed)
            self.assertIsNotNone(model.time_remaining)

    @contextlib.contextmanager
    def clocked_model(self, rows):
        clock = [1000.0]
        with mock.patch.object(enb._console.reporting.time, "monotonic", lambda: clock[0]):
            model = self.model(rows=rows)
            model.max_jobs = 1  # one worker: a row is a wave
            yield model, clock

    def test_eta_of_rows_slower_than_the_speed_period(self):
        with self.clocked_model(rows=100) as (model, clock):
            clock[0] += 20
            self.assertIsNone(model.time_remaining)  # nothing is known yet
            for completed in range(1, 6):
                clock[0] = 1000 + 120 * completed
                model.update_chunk_completed_rows(completed)
                self.assertAlmostEqual(1 / 120, model.speed, delta=1 / 600)
            self.assertAlmostEqual(95 * 120, model.time_remaining, delta=95 * 10)

    def test_eta_degrades_smoothly_when_rows_stop_completing(self):
        with self.clocked_model(rows=10000) as (model, clock):
            for second in range(1, 121):
                clock[0] += 1
                model.update_chunk_completed_rows(10 * second)
            last = clock[0]
            fast = model.speed
            self.assertAlmostEqual(10, fast, delta=0.5)
            clock[0] = last + 29
            self.assertEqual(fast, model.speed)  # a short wait changes nothing
            speeds = []
            for quiet in range(30, 1200):
                clock[0] = last + quiet
                speeds.append(model.speed)
                self.assertIsNotNone(model.time_remaining)
            self.assertTrue(all(speed > 0 for speed in speeds))
            self.assertTrue(all(b <= a * (1 + 1e-9) for a, b in zip(speeds, speeds[1:])))
            self.assertTrue(all(b > a / 2 for a, b in zip(speeds, speeds[1:])))  # no jumps
            self.assertLess(speeds[-1], fast / 5)

    def test_rows_that_end_together_after_a_long_wait(self):
        with self.clocked_model(rows=2400) as (model, clock):
            completed = 0
            for burst in range(1, 6):
                for row in range(24):
                    clock[0] = 1000 + 120 * burst + row / 24
                    completed += 1
                    model.update_chunk_completed_rows(completed)
                if burst > 1:
                    self.assertLess(model.speed, 0.5)  # 24 rows every 2 minutes, not 24 rows per second


class TestLogReporters(ReportingCase):
    def setUp(self):
        super().setUp()
        previous = enb.logger.selected_log_level
        self.addCleanup(lambda: setattr(enb.logger, "selected_log_level", previous))
        enb.logger.selected_log_level = enb.logger.level_message

    def test_a_reporter_gets_the_messages_of_the_levels_it_asks_for(self):
        enb._console.reporting.Reporters.log.clear()  # no console output
        as_console, everything = Recorder(), Recorder(log_level="debug")
        enb._console.reporting.Reporters.log.extend([as_console, everything])
        enb.logger.warn("a warning")
        enb.logger.debug("a detail", end="")
        enb.logger.print_to_log("printed", 5)  # what print is replaced with
        self.assertEqual(["a warning", "printed 5"], [m.text for m in as_console.messages])
        self.assertEqual(["a warning", "a detail", "printed 5"], [m.text for m in everything.messages])
        warning, detail, _ = everything.messages
        self.assertEqual(("warn", "\n", "debug", ""), (warning.level, warning.end, detail.level, detail.end))
        self.assertLess(warning.priority, detail.priority)
        self.assertGreater(warning.time, 0)

    def test_the_console_is_one_of_them_and_can_be_removed(self):
        self.assertIn(enb._console.reporting.Reporters.console_log, enb._console.reporting.Reporters.log)
        with mock.patch.object(enb._console.log.rich.console.Console, "print") as console_print:
            enb.logger.message("shown")
            self.assertEqual(1, console_print.call_count)
            enb._console.reporting.Reporters.log.remove(enb._console.reporting.Reporters.console_log)
            enb.logger.message("not shown")
            self.assertEqual(1, console_print.call_count)

    def test_blocks_are_worded_the_same_without_the_console(self):
        enb._console.reporting.Reporters.log.clear()
        recorder = Recorder()
        enb._console.reporting.Reporters.log.append(recorder)
        with enb.logger.message_context("Working", show_duration=False):
            pass
        self.assertEqual("Working... done.", "".join(m.text + m.end for m in recorder.messages).strip())

    def test_what_a_reporter_logs_is_not_given_back_to_it_and_one_that_fails_is_dropped(self):
        enb._console.reporting.Reporters.log.clear()

        class Chatty(Recorder):
            def on_log(self, message):
                super().on_log(message)
                enb.logger.print_to_log("echo " + message.text)

        class Broken(enb._console.reporting.Reporter):
            def on_log(self, message):
                raise RuntimeError("broken")

        chatty, other = Chatty(), Recorder()
        enb._console.reporting.Reporters.log.extend([chatty, Broken(), other])
        enb.logger.message("hello")
        # it got the message, not what it printed itself (nor what came from that: here, the failure of the other one)
        self.assertEqual(["hello"], [m.text for m in chatty.messages])
        texts = [m.text for m in other.messages]
        self.assertIn("echo hello", texts)
        self.assertEqual(1, sum(t.startswith("The log reporter Broken failed") for t in texts), texts)
        self.assertEqual([chatty, other], enb._console.reporting.Reporters.log)


if __name__ == '__main__':
    unittest.main()
