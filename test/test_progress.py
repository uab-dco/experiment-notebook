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

if __name__ == '__main__':
    unittest.main()
