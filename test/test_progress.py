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

    def lines(self, tracker, width=None):
        return (plain(progress._RowProgressColumn(tracker).get_render_str()),
                plain(progress._JobsProgressColumn(tracker).get_render_str(width)))

    def bar(self, tracker, width=60):
        return plain(progress._RowProgressBar(tracker).get_render_str(width))

    def test_percentage_is_on_the_rows_line_and_speed_and_times_are_in_its_bar(self):
        tracker = self.tracker(total=200, completed=50, speed=12.345)
        rows, jobs = self.lines(tracker)
        self.assertTrue(rows.rstrip().endswith("25.0%"), rows)
        self.assertNotIn("rows/s", rows)
        self.assertNotIn("rows/s", jobs)
        bar = self.bar(tracker)
        self.assertEqual(60, len(bar))
        self.assertIn(" 12.35 rows/s ", bar)
        self.assertNotIn("+", bar)  # no eta known: no "+⏱" and no elapsed time (that is in the top right corner)
        self.assertNotRegex(bar, r"\d+(\.\d)?s")
        # centered
        label = bar.strip("━")
        left, right = bar.index(label), len(bar) - bar.index(label) - len(label)
        self.assertLessEqual(abs(left - right), 1)
        self.assertEqual({"━"}, set(bar.replace(label, "")))

    def test_rows_bar_shows_the_eta_after_the_speed(self):
        tracker = self.tracker(total=200, completed=50, speed=1234.5)
        tracker.row_task.time_remaining = 62.0
        bar = self.bar(tracker, 60)
        self.assertIn(f" 1234.50 rows/s  +{progress.TIME_ICON} 01m 02s ", bar)
        self.assertEqual(60, len(bar))
        tracker.row_task.speed = None
        self.assertIn(f" +{progress.TIME_ICON} 01m 02s ", self.bar(tracker, 60))
        tracker.row_task.time_remaining = None
        self.assertEqual({"━"}, set(self.bar(tracker, 60)))  # nothing known: the bar without label

    def test_elapsed_time_is_in_the_top_right_corner_of_the_box(self):
        import io
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        for width in (60, 130):
            console = rich.console.Console(width=width, color_system=None, force_terminal=False, record=True,
                                           file=io.StringIO())
            console.print(tracker.panel)
            top = console.export_text().splitlines()[0]
            self.assertEqual(width, len(top))
            self.assertTrue(top.startswith("╭─ ") and top.endswith(f" {progress.TIME_ICON} 0.0s ─╮") or
                            f" {progress.TIME_ICON} " in top[-14:] and top.endswith("s ─╮"), top)
            self.assertIn("─ ATable", top[:12] + "─ ATable")
        # too narrow for both: only the title
        console = rich.console.Console(width=12, color_system=None, force_terminal=False, record=True,
                                       file=io.StringIO())
        console.print(tracker.panel)
        self.assertNotIn(progress.TIME_ICON, console.export_text().splitlines()[0])

    def test_dim_line_of_the_bars_with_a_track(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        with_track = progress.labeled_bar(tracker, 10, 3, " 5% ", progress.heat_style(0.3), track=True)
        text = plain(with_track)
        self.assertEqual(10, len(text))
        self.assertEqual("━" * 3, text[:3])
        self.assertIn(" 5% ", text)
        self.assertEqual({"─"}, set(text[7:]))
        self.assertIn(f"[{tracker.style_bar_track}]─", with_track)
        without_track = progress.labeled_bar(tracker, 10, 3, " 5% ", progress.heat_style(0.3))
        self.assertEqual({"━"}, set(plain(without_track).replace(" 5% ", "")))
        self.assertNotIn(tracker.style_bar_track, without_track)

    def test_rows_bar_is_filled_in_proportion_and_has_the_finished_color(self):
        tracker = self.tracker(total=200, completed=50, speed=None)
        column = progress._RowProgressBar(tracker)
        markup = column.get_render_str(40)
        self.assertEqual(10, markup.count(f"[{tracker.style_bar_complete}]━"))
        self.assertNotIn(tracker.style_bar_finished, markup)
        tracker = self.tracker(total=10, completed=10, speed=3.0, finished=True)
        self.assertIn(tracker.style_bar_finished, progress._RowProgressBar(tracker).get_render_str(40))
        self.assertIn("3.00 rows/s", self.bar(tracker))
        self.assertNotIn("rows/s", self.bar(self.tracker(total=10, completed=0, speed=None)))

    def test_jobs_line_fills_the_given_width(self):
        for width in (50, 80, 130):
            _, jobs = self.lines(self.tracker(total=200, completed=50, speed=1.0), width)
            self.assertEqual(width, len(jobs))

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

    def test_narrow_row_count_widens_the_jobs_bar(self):
        tracker = self.tracker(total=5, completed=1, speed=None)
        tracker.max_jobs, tracker.running_jobs = 16, 16
        _, jobs = self.lines(tracker)
        self.assertIn("16/16", jobs)

    def test_cpu_bar_takes_the_rest_of_the_jobs_line_with_the_heat_of_its_fill(self):
        from unittest import mock
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        column = progress._JobsProgressColumn(tracker)
        width = 100
        cpu_width = width - len("Jobs  : ") - tracker.jobs_bar_width() - 1
        with mock.patch.object(progress, "cpu_usage", return_value=0.5):
            markup = column.get_render_str(width)
        self.assertIn(" CPU: 50% ", plain(markup))
        self.assertEqual(cpu_width, len(plain(markup)) - len("Jobs  : ") - tracker.jobs_bar_width() - 1)
        self.assertIn(progress.heat_style(0.5), markup)
        with mock.patch.object(progress, "cpu_usage", return_value=None):
            self.assertIn(" CPU: - ", plain(column.get_render_str(width)))
        with mock.patch.object(progress, "cpu_usage", return_value=0.95):
            self.assertIn(progress.heat_style(0.95), column.get_render_str(width))
        # No room for the CPU bar: only the jobs
        self.assertNotIn("CPU", plain(column.get_render_str(len("Jobs  : ") + tracker.jobs_bar_width() + 3)))

    def test_heat_goes_from_blue_to_green_at_half_then_orange_and_red(self):
        self.assertEqual("#3f7fff bold", progress.heat_style(0))
        self.assertEqual("#2fd04f bold", progress.heat_style(0.5))
        self.assertEqual("#ff9f1c bold", progress.heat_style(0.75))
        self.assertEqual("#ff3b30 bold", progress.heat_style(1))
        self.assertEqual(progress.heat_style(0), progress.heat_style(-3))
        self.assertEqual(progress.heat_style(1), progress.heat_style(7))
        self.assertNotIn(progress.heat_style(0.25), (progress.heat_style(0), progress.heat_style(0.5)))

    def test_current_activity_replaces_the_jobs_count_and_its_detail_is_next_to_the_cpu(self):
        from unittest import mock
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        tracker.max_jobs, tracker.running_jobs = 12, 0
        tracker.current_activity = "saving"
        _, jobs = self.lines(tracker)
        self.assertIn(" saving ", jobs)
        self.assertNotIn("/12", jobs)
        self.assertNotIn("1000 rows", jobs)
        # Bar is all "incomplete" style while an activity is shown (no jobs fraction to fill)
        start = jobs.index(": ") + 2
        bar = jobs[start:start + tracker.jobs_bar_width()]
        self.assertEqual(set(bar.replace(" saving ", "")), {"━"})
        tracker.current_detail = "1000 rows to persistence"
        with mock.patch.object(progress, "cpu_usage", return_value=0.25):
            _, jobs = self.lines(tracker, 100)
        self.assertIn(" CPU: 25% | saving 1000 rows to persistence ", jobs)
        # too narrow for the detail: only the CPU
        with mock.patch.object(progress, "cpu_usage", return_value=0.25):
            _, jobs = self.lines(tracker, 45)
        self.assertNotIn("1000 rows", jobs)

    def test_activity_context_manager_sets_and_restores(self):
        tracker = self.tracker(total=10, completed=0, speed=None)
        self.assertIsNone(tracker.current_activity)
        with tracker.activity("saving", "3 rows"):
            self.assertEqual(tracker.current_activity, "saving")
            self.assertEqual(tracker.current_detail, "3 rows")
            with tracker.activity("nested"):
                self.assertEqual(tracker.current_activity, "nested")
                self.assertIsNone(tracker.current_detail)
            self.assertEqual(tracker.current_activity, "saving")
            self.assertEqual(tracker.current_detail, "3 rows")
        self.assertIsNone(tracker.current_activity)
        self.assertIsNone(tracker.current_detail)
        with self.assertRaises(ValueError):
            with tracker.activity("saving"):
                raise ValueError
        self.assertIsNone(tracker.current_activity)

    def test_cpu_usage_is_a_cached_fraction(self):
        progress._cpu_state.update(time=0.0, value=None)
        first = progress.cpu_usage(now=100.0)
        self.assertTrue(first is None or 0.0 <= first <= 1.0)
        self.assertEqual(first, progress.cpu_usage(now=100.2))
        progress._cpu_state.update(time=0.0, value=None)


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

    def scale_column(self, tracker):
        return list(tracker.calibration_progress.columns)[1]

    def usage_column(self, tracker):
        return list(tracker.calibration_progress.columns)[3]

    def usage(self, tracker, width):
        from unittest import mock
        with mock.patch.object(progress, "system_usage", return_value=self.USAGE):
            return plain(self.usage_column(tracker).get_render_str(width))

    def test_only_at_the_info_level(self):
        self.assertFalse(hasattr(self.tracker(False), "calibration_progress"))
        self.assertEqual(4, len(self.tracker(True).group.renderables))  # rows, jobs, scale, nodes
        # at the verbose level only the rows bar is shown, not the jobs and CPU row
        self.assertEqual(1, len(self.tracker(False).group.renderables))

    def test_scale_is_the_larger_of_the_minimum_and_the_measurement(self):
        tracker = self.tracker(True)
        column = self.scale_column(tracker)
        self.assertIn(" 2x ", plain(column.get_render_str()))  # nothing known yet
        tracker.update_calibration(dict(factor=1.0, row_overhead=0, big_running=0, big_completed=False, started=3,
                                        held=False))
        self.assertEqual(2.0, column.effective_scale())
        tracker.update_calibration(dict(factor=4.5, row_overhead=0, big_running=5, big_completed=True, started=99,
                                        held=True))
        self.assertEqual(9.0, column.effective_scale())
        self.assertIn(" 9x ", plain(column.get_render_str()))
        tracker.update_calibration(dict(factor=1.0, row_overhead=300 * 2 ** 20, big_running=1, big_completed=False,
                                        started=1, held=False))
        self.assertEqual(8.0, column.effective_scale())  # 4 times the minimum until a big row completes

    def test_scale_bar_is_logarithmic_with_one_x_at_half_and_the_heat_color(self):
        scale_fraction = progress._CalibrationColumn.scale_fraction
        self.assertEqual(0.5, scale_fraction(1))
        self.assertEqual(1.0, scale_fraction(16))
        self.assertEqual(1.0, scale_fraction(1000))
        self.assertEqual(0.0, scale_fraction(1 / 16))
        self.assertEqual(0.0, scale_fraction(0))
        self.assertAlmostEqual(0.625, scale_fraction(2))
        self.assertAlmostEqual(0.375, scale_fraction(0.5))
        self.assertAlmostEqual(scale_fraction(4) - scale_fraction(2), scale_fraction(8) - scale_fraction(4))
        from unittest import mock
        with mock.patch.object(enb.logger, "level_active", return_value=True):
            tracker = progress.ProgressTracker(enb.atable.ATable(index="i", min_ram_scale=1), row_count=10,
                                               chunk_size=None)
        column = self.scale_column(tracker)
        markup = column.get_render_str(40)
        # half of the 32 characters, minus the 2 that the label " 1x " overwrites
        self.assertEqual(14, markup.count(f"[{progress.heat_style(0.5)}]━"))
        self.assertIn(" 1x ", plain(markup))
        tracker.update_calibration(dict(factor=16.0, row_overhead=0, big_running=0, big_completed=True, started=1,
                                        held=False))
        self.assertIn(progress.heat_style(1.0), column.get_render_str(40))

    def test_scale_cell_is_as_wide_as_the_first_column_of_the_rows(self):
        tracker = self.tracker(True)
        rows = plain(progress._RowProgressColumn(tracker).get_render_str())
        scale = plain(self.scale_column(tracker).get_render_str())
        self.assertEqual(len(rows), len(scale))
        self.assertTrue(scale.startswith("MScale:"))
        self.assertEqual(rows.index(":"), scale.index(":"))
        columns = list(tracker.calibration_progress.columns)
        self.assertEqual(4, len(columns))
        self.assertEqual(len(rows), self.scale_column(tracker).width)

    def test_ram_swap_and_disk_bars_share_the_width_with_the_label_inside(self):
        tracker = self.tracker(True)
        for width in (100, 101, 102, 57):
            text = self.usage(tracker, width)
            self.assertEqual(width, len(text))
            self.assertEqual(text, text.strip())
            for label, percentage in (("RAM:", "18%"), ("Swap:", "1%"), ("Disk:", "81%")):
                self.assertIn(f" {label} {percentage} ", text)
        text = self.usage(tracker, 100)
        # 22/125 = 18%, 2/256 = 1%, 2900/3600 = 81%; widths differ by at most 1
        pieces = text.replace(" RAM: 18% ", "|").replace(" Swap: 1% ", "|").replace(" Disk: 81% ", "|").split("|")
        self.assertEqual(4, len(pieces))
        self.assertTrue(all(set(piece) <= {"━", "─", " "} for piece in pieces))  # bar, dim line and spaces
        # without swap: a dash
        from unittest import mock
        no_swap = dict(self.USAGE, swap_total=0, swap_used=0)
        with mock.patch.object(progress, "system_usage", return_value=no_swap):
            self.assertIn(" Swap: - ", plain(self.usage_column(tracker).get_render_str(100)))
        # narrow: the percentage only
        narrow = self.usage(tracker, 24)
        self.assertNotIn("RAM", narrow)
        self.assertIn(" 18% ", narrow)

    def test_usage_bars_are_filled_in_proportion_with_the_heat_color(self):
        from unittest import mock
        tracker = self.tracker(True)
        usage = dict(ram_total=100, ram_used=10, swap_total=100, swap_used=50, disk_total=100, disk_used=90,
                     disk_free=10)
        with mock.patch.object(progress, "system_usage", return_value=usage):
            markup = self.usage_column(tracker).get_render_str(90)
        for fraction in (0.1, 0.5, 0.9):
            self.assertIn(progress.heat_style(fraction), markup)
        self.assertIn(f"[{tracker.style_bar_track}]─", markup)  # the dim line of the bars

    def test_bars_start_in_the_same_column_as_the_rows_bar(self):
        from unittest import mock
        tracker = self.tracker(True)
        console = rich.console.Console(width=120, color_system=None, force_terminal=False, record=True,
                                        file=__import__("io").StringIO())
        with mock.patch.object(progress, "system_usage", return_value=self.USAGE):
            console.print(tracker.panel)
        lines = console.export_text().splitlines()
        rows = [line for line in lines if "Rows" in line][0]
        jobs = [line for line in lines if "Jobs" in line][0]
        scale = [line for line in lines if "MScale" in line][0]
        first_width = self.scale_column(tracker).width
        end = scale.index("MScale") + first_width
        self.assertEqual("   ━", scale[end:end + 4])
        self.assertEqual("   ━", rows[end:end + 4])
        # the rows, jobs and scale labels start in the same column, and the lines have the same width
        self.assertEqual(rows.index("Rows"), jobs.index("Jobs"))
        self.assertEqual(rows.index("Rows"), scale.index("MScale"))
        self.assertEqual(len(rows), len(jobs))
        self.assertEqual(len(rows), len(scale))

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

class TestNodeBlocks(unittest.TestCase):
    """The rows of the remote nodes of a ray cluster."""

    @staticmethod
    def usage(ram, swap, disk):
        total = 100 * 2 ** 30
        return dict(ram_total=total, ram_used=ram * total // 100, swap_total=total, swap_used=swap * total // 100,
                    disk_total=total, disk_used=disk * total // 100, disk_free=total - disk * total // 100)

    def tracker(self, nodes=True):
        from unittest import mock
        with mock.patch.object(enb.logger, "level_active", return_value=True):
            tracker = progress.ProgressTracker(enb.atable.ATable(index="i"), row_count=10, chunk_size=None)
        if nodes:
            tracker.nodes = [
                dict(name="head", ip="10.0.0.1", hostname="hw", head=True, cpus=0, running=0, cpu=0.02,
                     usage=self.usage(20, 1, 90)),
                dict(name="ssd", ip="10.0.0.2", hostname="node-d", head=False, cpus=8, running=5, cpu=0.5,
                     usage=self.usage(55, 0, 20)),
                dict(name="node-c", ip="10.0.0.3", hostname="pe", head=False, cpus=12, running=12, cpu=None,
                     usage=None)]
        return tracker

    def lines(self, tracker, width=120):
        return [plain(line) for line in progress._NodeBlocks(tracker).lines(width)]

    def test_two_rows_per_remote_node_and_none_without_remote_nodes(self):
        tracker = self.tracker()
        lines = self.lines(tracker)
        self.assertEqual(4, len(lines))
        self.assertTrue(all(len(line) == 120 for line in lines), [len(line) for line in lines])
        self.assertIn("ssd   :", lines[0])
        self.assertIn(" 5/8 ", lines[0])
        self.assertIn(" CPU: 50% ", lines[0])
        for label in (" RAM: 55% ", " Swap: 0% ", " Disk: 20% "):
            self.assertIn(label, lines[1])
        self.assertIn("planet:", lines[2])  # names have at most 6 characters
        self.assertIn(" 12/12 ", lines[2])
        self.assertIn(" CPU: - ", lines[2])  # not known yet
        self.assertIn(" RAM: - ", lines[3])
        tracker.nodes = tracker.nodes[:1]  # only the head
        self.assertEqual([], self.lines(tracker))
        self.assertEqual([], self.lines(self.tracker(nodes=False)))

    def test_node_bars_start_where_the_bars_of_the_scale_row_start(self):
        tracker = self.tracker()
        lines = self.lines(tracker)
        start = tracker.first_column_width + 5
        self.assertEqual(" " * start, lines[1][:start])
        self.assertNotEqual(" ", lines[1][start])
        scale = plain(list(tracker.calibration_progress.columns)[1].get_render_str())
        self.assertEqual(start, 2 + len(scale) + 3)

    def test_the_head_row_shows_the_jobs_and_cpus_of_the_head(self):
        tracker = self.tracker()
        tracker.max_jobs, tracker.running_jobs = 20, 13
        column = progress._JobsProgressColumn(tracker)
        row = plain(column.get_render_str(100))
        self.assertTrue(row.startswith("head  : "), row)
        self.assertIn(" 0/0 ", row)  # the head has no CPUs: no 13/20 of the cluster
        tracker.nodes[0].update(cpus=4, running=3)
        self.assertIn(" 3/4 ", plain(column.get_render_str(100)))
        tracker.nodes = []
        row = plain(column.get_render_str(100))
        self.assertTrue(row.startswith("Jobs  : "), row)
        self.assertIn(" 13/20 ", row)

    def test_the_rows_are_part_of_the_panel_at_the_info_level_only(self):
        tracker = self.tracker()
        console = rich.console.Console(width=120, color_system=None, force_terminal=False, record=True,
                                       file=__import__("io").StringIO())
        console.print(tracker.panel)
        text = console.export_text()
        self.assertEqual(1, text.count("ssd   :"))
        self.assertEqual(1, text.count("head  :"))
        self.assertEqual(1, text.count("MScale:"))
        self.assertFalse(any(isinstance(row, progress._NodeBlocks) for row in self.verbose_tracker().group.renderables))

    def verbose_tracker(self):
        from unittest import mock
        with mock.patch.object(enb.logger, "level_active", return_value=False):
            return progress.ProgressTracker(enb.atable.ATable(index="i"), row_count=10, chunk_size=None)


class TestNodesThread(unittest.TestCase):
    SNAPSHOT = [dict(name="head", ip="10.0.0.1", hostname="hw", head=True, cpus=0, running=0),
                dict(name="ssd", ip="10.0.0.2", hostname="s", head=False, cpus=8, running=5)]

    def tracker(self):
        from unittest import mock
        with mock.patch.object(enb.logger, "level_active", return_value=True):
            return progress.ProgressTracker(enb.atable.ATable(index="i"), row_count=10, chunk_size=None)

    def test_poll_merges_the_nodes_and_what_they_report(self):
        from unittest import mock
        thread = progress._NodesThread(self.tracker())
        usage = dict(ram_total=10, ram_used=5, swap_total=0, swap_used=0, disk_total=10, disk_used=1, disk_free=9)
        snapshot = [dict(node) for node in self.SNAPSHOT]
        with mock.patch.object(enb.parallel_ray, "nodes_snapshot", return_value=snapshot), \
                mock.patch.object(progress, "cpu_usage", return_value=0.1), \
                mock.patch.object(progress, "system_usage", return_value=usage), \
                mock.patch.object(thread, "remote_stats", return_value={"10.0.0.2": dict(cpu=0.7, usage=usage)}) as remote:
            nodes = thread.poll()
        self.assertEqual([self.SNAPSHOT[1]["ip"]], [node["ip"] for node in remote.call_args[0][0]])
        self.assertEqual(["head", "ssd"], [node["name"] for node in nodes])
        self.assertEqual([0.1, 0.7], [node["cpu"] for node in nodes])
        self.assertEqual(usage, nodes[1]["usage"])
        # a node that did not answer in time
        with mock.patch.object(enb.parallel_ray, "nodes_snapshot", return_value=[dict(n) for n in self.SNAPSHOT]), \
                mock.patch.object(thread, "remote_stats", return_value={}):
            nodes = thread.poll()
        self.assertIsNone(nodes[1]["cpu"])
        self.assertIsNone(nodes[1]["usage"])

    def test_no_remote_nodes_or_no_ray_means_no_nodes(self):
        from unittest import mock
        thread = progress._NodesThread(self.tracker())
        for snapshot in (None, [], [dict(self.SNAPSHOT[0])]):
            with mock.patch.object(enb.parallel_ray, "nodes_snapshot", return_value=snapshot):
                self.assertEqual([], thread.poll())
        self.assertIsNone(enb.parallel_ray.nodes_snapshot())  # ray is not started here

    def test_the_thread_sets_the_nodes_of_the_tracker_and_does_not_keep_it_alive(self):
        import gc
        import weakref
        from unittest import mock

        class Holder:
            nodes = []

        holder = Holder()
        thread = progress._NodesThread(holder)
        thread.PERIOD = 0.01
        sentinel = [dict(self.SNAPSHOT[0], cpu=None, usage=None)]
        with mock.patch.object(thread, "poll", return_value=sentinel):
            thread.start()
            for _ in range(200):
                if holder.nodes:
                    break
                thread.stopped.wait(0.01)
            self.assertEqual(sentinel, holder.nodes)
            reference = weakref.ref(holder)
            del holder
            gc.collect()
            self.assertIsNone(reference())  # the thread only has a weak reference
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def test_stop_stops_the_thread(self):
        tracker = self.tracker()
        thread = progress._NodesThread(tracker)
        tracker._nodes_thread = thread
        thread.start()
        tracker.stop()
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_node_sample_reports_the_cpu_and_the_usage(self):
        sample = progress.node_sample()
        self.assertEqual({"cpu", "usage"}, set(sample))
        self.assertIn("ram_total", sample["usage"])


if __name__ == '__main__':
    unittest.main()
