#!/usr/bin/env python3
"""Tests for the layout of the progress panel (enb/progress.py).
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/09"

import types
import unittest

import rich.console
import rich.text

import enb
import enb.atable
import enb.parallel
import enb.progress as progress


def plain(markup):
    return rich.text.Text.from_markup(markup).plain


class TestPanelColumns(unittest.TestCase):
    def tracker(self, total, completed, speed, finished=False):
        tracker = progress.ProgressTracker(enb.atable.ATable(index="i"), row_count=total, chunk_size=None)
        tracker.row_task = types.SimpleNamespace(
            completed=completed, total=total, speed=speed, finished=finished, time_remaining=None, elapsed=1)
        return tracker

    def lines(self, tracker):
        return (plain(progress._RowProgressColumn(tracker).get_render_str()),
                plain(progress._JobsProgressColumn(tracker).get_render_str()))

    def test_percentage_on_rows_line_and_speed_on_jobs_line(self):
        rows, jobs = self.lines(self.tracker(total=200, completed=50, speed=12.345))
        self.assertTrue(rows.rstrip().endswith("25.0%"), rows)
        self.assertNotIn("rows/s", rows)
        self.assertTrue(jobs.rstrip().endswith("+12.35 rows/s"), jobs)
        self.assertNotIn("%", jobs)

    def test_lines_have_the_same_width(self):
        for total, completed, speed, finished in ((200, 50, 12.3, False), (5, 5, 1234.5, True),
                                                  (99999, 3, None, False), (10, 0, 99999.99, False)):
            rows, jobs = self.lines(self.tracker(total, completed, speed, finished))
            self.assertEqual(len(rows), len(jobs), (rows, jobs))

    def test_jobs_label_is_centered_in_the_bar(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        tracker.max_jobs, tracker.running_jobs = 12, 7
        _, jobs = self.lines(tracker)
        start = jobs.index(": ") + 2
        bar = jobs[start:start + tracker.jobs_bar_width()]
        self.assertIn(" 7/12 ", bar)
        self.assertEqual(len(bar), tracker.jobs_bar_width())
        left, right = bar.index(" 7/12 "), len(bar) - bar.index(" 7/12 ") - len(" 7/12 ")
        self.assertLessEqual(abs(left - right), 1)
        self.assertEqual(set(bar.replace(" 7/12 ", "")), {"━"})

    def test_narrow_row_count_widens_the_bar_in_both_lines(self):
        tracker = self.tracker(total=5, completed=1, speed=None)
        tracker.max_jobs, tracker.running_jobs = 16, 16
        rows, jobs = self.lines(tracker)
        self.assertIn("16/16", jobs)
        self.assertEqual(len(rows), len(jobs))

    def test_finished_speed_has_no_plus_and_missing_speed_is_blank(self):
        _, jobs = self.lines(self.tracker(total=10, completed=10, speed=3.0, finished=True))
        self.assertTrue(jobs.rstrip().endswith("3.00 rows/s") and "+" not in jobs, jobs)
        _, jobs = self.lines(self.tracker(total=10, completed=0, speed=None))
        self.assertNotIn("rows/s", jobs)

    def test_current_activity_replaces_the_jobs_count(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        tracker.max_jobs, tracker.running_jobs = 12, 0
        tracker.current_activity = "saving"
        _, jobs = self.lines(tracker)
        self.assertIn(" saving ", jobs)
        self.assertNotIn("/12", jobs)
        # Bar is all "incomplete" style while an activity is shown (no jobs fraction to fill)
        start = jobs.index(": ") + 2
        bar = jobs[start:start + tracker.jobs_bar_width()]
        self.assertEqual(set(bar.replace(" saving ", "")), {"━"})

    def test_activity_context_manager_sets_and_restores(self):
        tracker = self.tracker(total=10, completed=0, speed=None)
        self.assertIsNone(tracker.current_activity)
        with tracker.activity("saving"):
            self.assertEqual(tracker.current_activity, "saving")
            with tracker.activity("nested"):
                self.assertEqual(tracker.current_activity, "nested")
            self.assertEqual(tracker.current_activity, "saving")
        self.assertIsNone(tracker.current_activity)
        with self.assertRaises(ValueError):
            with tracker.activity("saving"):
                raise ValueError
        self.assertIsNone(tracker.current_activity)


class TestLiveConsole(unittest.TestCase):
    def test_class_console_is_the_console_of_the_newest_tracker(self):
        tracker = progress.ProgressTracker(enb.atable.ATable(index="i"), row_count=3, chunk_size=None)
        console = progress.ProgressTracker.console
        self.assertIsInstance(console, rich.console.Console)  # a value, not a bound method (Python 3.13)
        self.assertIs(console, tracker.console)


class TestNoBanner(unittest.TestCase):
    def test_importing_enb_prints_no_banner(self):
        import subprocess, sys, os
        env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        result = subprocess.run([sys.executable, "-c", "import enb"], env=env, cwd="/tmp",
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("Powered by", result.stdout)



class TestJobsBarWithRay(unittest.TestCase):
    def test_max_jobs_are_the_cpus_of_the_cluster(self):
        from unittest import mock
        tracker = progress.ProgressTracker(enb.atable.ATable(index="i"), row_count=100, chunk_size=None)
        local_cpus = tracker.max_jobs
        with mock.patch.object(enb.parallel_ray, "cluster_cpu_count", return_value=local_cpus + 12):
            tracker._max_jobs_checked_at = 0
            tracker.update_running_jobs(10 ** 6)
            self.assertEqual(local_cpus + 12, tracker.max_jobs)
            self.assertEqual(local_cpus + 12, tracker.running_jobs)
        with mock.patch.object(enb.parallel_ray, "cluster_cpu_count", return_value=None):
            tracker.update_running_jobs(3)
            self.assertEqual(3, tracker.running_jobs)


class TestCalibrationRow(unittest.TestCase):
    """The row of the info level with the calibration of the RAM dispatcher and the use of RAM, swap and disk."""

    USAGE = dict(ram_total=125 * 2 ** 30, ram_used=22 * 2 ** 30, swap_total=256 * 2 ** 30, swap_used=2 * 2 ** 30,
                 disk_total=3600 * 2 ** 30, disk_used=2900 * 2 ** 30, disk_free=700 * 2 ** 30)

    def tracker(self, info_level):
        from unittest import mock
        with mock.patch.object(enb.logger, "level_active", return_value=info_level):
            return progress.ProgressTracker(enb.atable.ATable(index="i", min_ram_scale=2), row_count=10,
                                            chunk_size=None)

    def text(self, tracker, width):
        from unittest import mock
        column = list(tracker.calibration_progress.columns)[1]
        with mock.patch.object(type(tracker), "console", new_callable=mock.PropertyMock) as console, \
                mock.patch.object(progress, "system_usage", return_value=self.USAGE):
            console.return_value.width = width
            return plain(column.get_render_str())

    def test_only_at_the_info_level(self):
        self.assertFalse(hasattr(self.tracker(False), "calibration_progress"))
        self.assertEqual(3, len(self.tracker(True).group.renderables))
        self.assertEqual(2, len(self.tracker(False).group.renderables))

    def test_scale_is_the_larger_of_the_minimum_and_the_measurement(self):
        tracker = self.tracker(True)
        self.assertIn("Scale : x2 (min)", self.text(tracker, 200))  # nothing known yet
        tracker.update_calibration(dict(factor=1.0, row_overhead=0, big_running=0, big_completed=False, started=3,
                                        held=False))
        self.assertIn("Scale : x2.0 = max(min 2, measured -)", self.text(tracker, 200))
        tracker.update_calibration(dict(factor=4.5, row_overhead=0, big_running=5, big_completed=True, started=99,
                                        held=True))
        text = self.text(tracker, 200)
        self.assertIn("Scale : x9.0 = max(min 2, measured 9.0)", text)
        self.assertIn("5 big rows", text)
        self.assertIn("99 started", text)
        self.assertIn("holding", text)
        tracker.update_calibration(dict(factor=1.0, row_overhead=300 * 2 ** 20, big_running=1, big_completed=False,
                                        started=1, held=False))
        text = self.text(tracker, 200)
        self.assertIn("assumed 8.0", text)  # 4 times the minimum until a big row completes
        self.assertIn("+300M/row", text)

    def test_ram_swap_and_disk_are_equal_bars_with_the_percentage_inside(self):
        tracker = self.tracker(True)
        text = self.text(tracker, 300)
        # 22/125 = 18% of the RAM, 2/256 = 1% of the swap, 2900/3600 = 81% of the disk
        for label, percentage in (("RAM:", "18%"), ("Swap:", "1%"), ("Disk:", "81%")):
            self.assertIn(label, text)
            self.assertIn(f" {percentage} ", text)
        column = list(tracker.calibration_progress.columns)[1]
        width = tracker.jobs_bar_width()
        bars = [part.split(" ", 1)[1] for part in plain(column.bars_text(self.USAGE, True)).split(" | ")]
        self.assertEqual([width] * 3, [len(bar) for bar in bars])
        self.assertEqual(width, len(plain(progress.labeled_bar(tracker, width, 3, " 5/9 "))))
        # without swap: a dash
        no_swap = dict(self.USAGE, swap_total=0, swap_used=0)
        self.assertIn("Swap: -", plain(column.bars_text(no_swap, False)))

    def test_scale_is_aligned_with_the_first_column_of_the_rows(self):
        tracker = self.tracker(True)
        columns = list(tracker.calibration_progress.columns)
        self.assertIsInstance(columns[0], progress._SeparatorColumn)
        self.assertEqual(list(tracker.lower_progress.columns)[0].width, columns[0].width)
        rows = plain(progress._RowProgressColumn(tracker).get_render_str())
        self.assertEqual(rows.index(":"), self.text(tracker, 300).index(":"))

    def test_narrow_terminals_shorten_the_scale_then_the_bars_become_numbers(self):
        tracker = self.tracker(True)
        tracker.update_calibration(dict(factor=4.5, row_overhead=0, big_running=5, big_completed=True, started=99,
                                        held=True))
        column = list(tracker.calibration_progress.columns)[1]
        candidates = [plain(c) for c in column.candidates(self.USAGE)]
        self.assertEqual(4, len(candidates))
        self.assertIn("max(", candidates[0])
        self.assertIn("━", candidates[0])
        self.assertNotIn("max(", candidates[1])  # the scale text is shortened first
        self.assertIn("━", candidates[1])
        self.assertNotIn("━", candidates[2])     # then the bars become numbers
        self.assertIn("RAM: 18%", candidates[2])
        self.assertTrue(candidates[3].startswith("Scale") and "RAM" not in candidates[3])
        # each width picks the fullest candidate that fits (the panel and its border take 6 columns)
        for candidate in candidates[:3]:
            self.assertEqual(candidate, self.text(tracker, len(candidate) + 6))
        self.assertEqual(candidates[3], self.text(tracker, 20))
        self.assertTrue(all(len(c) > len(d) for c, d in zip(candidates, candidates[1:])))

    def test_segmented_bar_two_consecutive_segments(self):
        bar = progress.segmented_bar(10, [0.3, 0.2], ["a", "b", "c"])
        self.assertEqual("[a]━[/a]" * 3 + "[b]━[/b]" * 2 + "[c]─[/c]" * 5, bar)
        self.assertEqual("[a]━[/a]" + "[b]━[/b]" + "[c]─[/c]" * 8, progress.segmented_bar(10, [0.001, 0.001], ["a", "b", "c"]))
        self.assertEqual("[c]─[/c]" * 4, progress.segmented_bar(4, [0, 0], ["a", "b", "c"]))

    def test_format_bytes(self):
        self.assertEqual(["512B", "1.5K", "22G", "3.5T"], [progress.format_bytes(n) for n in (
            512, 1536, 22 * 2 ** 30, 3.5 * 2 ** 40)])

    def test_readings_are_cached(self):
        from unittest import mock
        progress._usage_cache.update(time=0.0, value=None)
        with mock.patch("psutil.virtual_memory", return_value=mock.Mock(total=10, available=4)) as memory, \
                mock.patch("psutil.swap_memory", return_value=mock.Mock(total=20, used=1)):
            first = progress.system_usage(now=100.0)
            self.assertEqual((10, 6, 20, 1), (first["ram_total"], first["ram_used"], first["swap_total"],
                                              first["swap_used"]))
            progress.system_usage(now=100.5)
            self.assertEqual(1, memory.call_count)
            progress.system_usage(now=101.5)
            self.assertEqual(2, memory.call_count)
        progress._usage_cache.update(time=0.0, value=None)

    def test_the_dispatcher_reports_its_calibration_a_few_times_not_per_row(self):
        from unittest import mock
        import enb.ram_budget as ram_budget

        class Future:
            def poll(self):
                return True

        class Probe:
            def children_rss(self):
                return [100 * 2 ** 20] * 4

            def available(self):
                return 10 ** 15

            def total(self):
                return 10 ** 15

        reports = []
        rows = 20000
        with mock.patch.object(enb.parallel, "get_completed_pending_ids", lambda ids, timeout=0: (list(ids), [])):
            ram_budget.dispatch_within_budget([Future] * rows, [3000] * rows, 10 ** 12, probe=Probe(),
                                              on_calibration=reports.append)
        self.assertLess(len(reports), 50)
        for report in reports:
            self.assertEqual({"factor", "row_overhead", "big_running", "big_completed", "started", "held"},
                             set(report))

if __name__ == '__main__':
    unittest.main()
