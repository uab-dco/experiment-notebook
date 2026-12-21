#!/usr/bin/env python3
"""Tests for the live fields of the tables (enb.tables.report, Table.on_live and Table.on_row_done)."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import enb
import enb.tables._live as live
from enb.config import options


class TempFolderCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = os.path.realpath(self._tmp.name)
        patcher = mock.patch.dict(os.environ, {"ENB_LIVE_DIR": os.path.join(self.tmp, "live")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)


class TestReport(TempFolderCase):
    def test_outside_a_row_nothing_is_reported(self):
        live.report(crashes=1)
        self.assertEqual([], live.read_reports())

    def test_what_a_row_reports_is_read_and_forgotten_when_it_ends(self):
        live.row_started()
        try:
            live.report(crashes=1, speed=2.5)
            live.report(crashes=2, note="ok", flag=True, other=object().__class__)
            [reported] = live.read_reports()
            self.assertEqual(2, reported["crashes"])  # the latest value
            self.assertEqual(2.5, reported["speed"])  # the other fields are kept
            self.assertEqual((True, "ok"), (reported["flag"], reported["note"]))
            self.assertIsInstance(reported["other"], str)  # not a plain value: its text
        finally:
            live.row_finished()
        self.assertEqual([], live.read_reports())

    def test_the_file_of_a_worker_that_no_longer_exists_is_removed(self):
        os.makedirs(live.live_folder())
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        path = os.path.join(live.live_folder(), f"{process.pid}.json")
        with open(path, "w") as file:
            file.write('{"crashes": 3}')
        self.assertEqual([], live.read_reports())
        self.assertFalse(os.path.exists(path))

    def test_damaged_files_and_other_names_are_ignored(self):
        os.makedirs(live.live_folder())
        for name, text in ((f"{os.getpid()}.json", "{not json"), ("notes.json", "{}"), (f"{os.getpid()}.txt", "{}")):
            with open(os.path.join(live.live_folder(), name), "w") as file:
                file.write(text)
        self.assertEqual([], live.read_reports())


class TestShown(unittest.TestCase):
    def test_values(self):
        self.assertEqual("1,234", live.format_value(1234))
        self.assertEqual("1,200,000", live.format_value(1.2e6))
        self.assertEqual("0.3333", live.format_value(1 / 3))
        self.assertEqual("yes", live.format_value(True))
        self.assertEqual("abc", live.format_value("abc"))

    def test_the_default_is_the_sum_of_the_numeric_fields_of_the_rows_that_run(self):
        table = enb.Table.__new__(enb.Table)
        table.live = {"kept": 1}
        enb.Table.on_live(table, [dict(crashes=1, execs=10.0, note="a"), dict(crashes=2, flag=True)])
        self.assertEqual({"kept": 1, "crashes": 3, "execs": 10.0}, table.live)
        enb.Table.on_live(table, [])
        self.assertEqual({"kept": 1, "crashes": 3, "execs": 10.0}, table.live)  # nothing running: as it was

    def test_a_table_that_fails_in_on_live_does_not_stop_anything(self):
        class Broken:
            live = None

            def on_live(self, running):
                raise RuntimeError("boom")

        fields = live.LiveFields(Broken(), clock=lambda: 0.0)
        self.assertEqual([], fields.update())

    def test_the_fields_are_read_at_most_once_per_period(self):
        calls = []

        class Counting:
            live = None

            def on_live(self, running):
                calls.append(len(running))
                self.live = {"n": len(calls)}

        now = [0.0]
        fields = live.LiveFields(Counting(), remote=lambda: [dict(a=1)], clock=lambda: now[0])
        self.assertEqual([("n", "1")], fields.update())
        now[0] = 0.5
        fields.update()
        self.assertEqual(1, len(calls))
        now[0] = 1.5
        self.assertEqual([("n", "2")], fields.update())
        self.assertEqual([1, 1], calls)  # the rows of the other machines come with it


class TestInTheBox(unittest.TestCase):
    def test_the_live_fields_are_in_the_box_of_the_table_under_what_it_does(self):
        import io  # pylint: disable=import-outside-toplevel
        import types  # pylint: disable=import-outside-toplevel
        import rich.console  # pylint: disable=import-outside-toplevel
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        box = new_box(96, info=True)
        box.row_task = types.SimpleNamespace(completed=5, total=96, speed=1.5, finished=False, time_remaining=24.0, elapsed=4)
        box.embedded_width, box.embedded_description = 80, "Counts crashes"
        box.progress.live_lines = lambda: [("crashes", "3"), ("executions/s", "1,200")]
        console = rich.console.Console(width=100, force_terminal=False, file=io.StringIO(), record=True)
        box.console = console
        console.print(box.panel)
        lines = console.export_text().splitlines()
        [row] = [line for line in lines if "crashes 3" in line]
        self.assertIn("crashes 3  executions/s 1,200", row)
        self.assertLess([i for i, line in enumerate(lines) if "Counts crashes" in line][0], lines.index(row))

    def test_a_table_without_live_fields_has_no_extra_row(self):
        import io  # pylint: disable=import-outside-toplevel
        import types  # pylint: disable=import-outside-toplevel
        import rich.console  # pylint: disable=import-outside-toplevel
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        box = new_box(96, info=True)
        box.row_task = types.SimpleNamespace(completed=5, total=96, speed=1.5, finished=False, time_remaining=24.0, elapsed=4)
        box.progress.live_lines = lambda: []
        console = rich.console.Console(width=100, force_terminal=False, file=io.StringIO(), record=True)
        box.console = console
        console.print(box.panel)
        self.assertNotIn("crashes 3", console.export_text())


class TestNodes(TempFolderCase):
    def test_what_a_node_tells_the_head_has_the_reports_of_its_rows(self):
        import enb._console.reporting  # pylint: disable=import-outside-toplevel
        live.row_started()
        try:
            live.report(crashes=4)
            sample = enb._console.reporting.node_sample()
        finally:
            live.row_finished()
        self.assertEqual([dict(crashes=4)], sample["live"])
        self.assertEqual([], enb._console.reporting.node_sample()["live"])


class RunningTable(enb.Table):
    """Reports while its rows run."""
    description = "Counts crashes"

    def column_crashes(self, index, row):
        for count in range(1, 4):
            enb.tables.report(crashes=count)
            time.sleep(0.3)
        return index

    def on_row_done(self, row):
        self.live = dict(self.live or {}, finished=(self.live or {}).get("finished", 0) + 1)


class TestInTheRun(TempFolderCase):
    def setUp(self):
        super().setUp()
        self._old = (options.cpu_limit, options.base_tmp_dir, options.persistence_dir, options.base_dataset_dir)
        options.cpu_limit, options.base_tmp_dir = 2, self.tmp
        options.persistence_dir, options.base_dataset_dir = os.path.join(self.tmp, "persistence"), self.tmp

    def tearDown(self):
        (options.cpu_limit, options.base_tmp_dir, options.persistence_dir, options.base_dataset_dir) = self._old
        super().tearDown()

    def test_the_rows_report_while_they_run_and_the_table_hears_when_each_finishes(self):
        seen, stop = [], threading.Event()

        def watch():
            while not stop.is_set():
                seen.extend(report["crashes"] for report in live.read_reports() if "crashes" in report)
                time.sleep(0.05)

        thread = threading.Thread(target=watch, daemon=True)
        table = RunningTable(index="i", csv_support_path=os.path.join(self.tmp, "t.csv"))
        thread.start()
        try:
            table.get_df(target_indices=list(range(4)), chunk_size=-1)
        finally:
            stop.set()
            thread.join()
        self.assertTrue({1, 2, 3} <= set(seen), seen)  # the workers reported, from their own processes
        self.assertEqual(4, table.live["finished"])  # on_row_done, once per row
        self.assertEqual([], live.read_reports())  # nothing is left when the rows end


if __name__ == "__main__":
    unittest.main()
