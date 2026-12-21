#!/usr/bin/env python3
"""Tests for the layout of the progress box of the console (enb/_console/progress.py), and for the readings it shows.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/09"

import collections
import os
import re
import time
import types
import unittest
import unittest.mock
from unittest import mock

import rich.console
import rich.text

import enb
import enb.parallel


def plain(markup):
    return rich.text.Text.from_markup(markup).plain


def new_box(rows=10, info=None):
    """The console box of a new TableProgress, optionally with the info level active or not."""
    def make():
        model = enb._console.reporting.TableProgress(enb.tables.Table(index="i"), row_count=rows, chunk_size=None)
        return enb._console.progress.ConsoleReporter(model)

    if info is None:
        return make()
    from unittest import mock
    with mock.patch.object(enb.logger, "level_active", return_value=info):
        return make()


def setUpModule():
    # These tests are about what the full set of characters draws; the plain Windows console would get the basic one
    patcher = mock.patch.dict(os.environ, {"ENB_GLYPHS": "full"})
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class TestBarsAreAligned(unittest.TestCase):
    """The bar of the rows is in the row of the table in the checklist (see `progress_cell`), so the box of the table has no
    bar in its upper line, and the first bars of the lines of the hosts start in the same column."""

    @staticmethod
    def starts(line):
        return [j for j in range(1, len(line)) if line[j] in "━─" and line[j - 1] not in "━─"]

    def render(self, node_count, width=112, counted=False, names=None):
        import io
        box = new_box(96, info=True)
        usage = dict(ram_total=100, ram_used=48, swap_total=100, swap_used=3, disk_total=100, disk_used=41)
        box.row_task = types.SimpleNamespace(completed=50, total=96, speed=1.5, finished=False, time_remaining=24.0,
                                             elapsed=4)
        names = names or [f"node{i}" for i in range(node_count)]
        box.progress.nodes = [dict(name=names[i], ip=f"192.0.2.{i}", hostname=names[i], head=i == 0, cpus=4,
                                   running=4, cpu=0.5, usage=usage) for i in range(node_count)] \
            if node_count > 1 else []
        box.progress.counts_rows = counted
        box.progress.host_usage = lambda: dict(usage, cpu=0.62)
        console = rich.console.Console(width=width, force_terminal=False, file=io.StringIO(), record=True)
        box.console = console
        console.print(box.panel)
        return console.export_text().splitlines()

    @staticmethod
    def host_lines(lines):
        """The lines of the hosts, wherever they are (they come right under the other contents of the box)."""
        return [line for line in lines if "4/4" in line]

    def test_several_hosts(self):
        lines = self.render(3)
        self.assertEqual([], self.starts(lines[1]), "\n".join(lines))  # the bar of the rows is not here
        hosts = self.host_lines(lines)
        self.assertEqual(3, len(hosts), "\n".join(lines))
        first_start = self.starts(hosts[0])[0]
        for line in hosts:
            self.assertEqual(first_start, self.starts(line)[0], "\n".join(lines))

    def test_long_names_and_narrow_boxes(self):
        names = ["a-very-long-head-name.example.org", "192.0.2.10", "another-long-node-name"]
        for width in (130, 112, 80, 60, 50):
            for counted in (False, True):
                with self.subTest(width=width, counted=counted):
                    lines = self.render(3, width=width, counted=counted, names=names)
                    text = "\n".join(lines)
                    self.assertEqual([width] * len(lines), [len(line) for line in lines], text)
                    # (a narrow box may have no room for the bar of the line of the rows)
                    hosts = self.host_lines(lines)
                    self.assertEqual(3, len(hosts), text)
                    rows_start = (self.starts(lines[1]) or self.starts(hosts[0]))[0]
                    for line in hosts:
                        self.assertEqual(rows_start, self.starts(line)[0], text)
                        self.assertIn("4/4", line)
        # names are cut to HOST_NAME_WIDTH, and more if the box is narrow
        self.assertIn("a-very-long-head ", self.host_lines(self.render(3, names=names))[0])
        tracker = new_box(96)
        tracker.progress.counts_rows = True
        tracker.progress.nodes = [dict(name=name, rows=0) for name in names]
        self.assertEqual(enb._console.progress.HOST_NAME_WIDTH, tracker.host_columns(100).name_width)
        self.assertEqual(enb._console.progress.SHORT_HOST_NAME_WIDTH, tracker.host_columns(24).name_width)

    def test_one_host(self):
        for width in (112, 80):  # the upper line has no bars (the rows bar is in the checklist), with or without the speed
            lines = self.render(1, width=width)
            self.assertEqual([], self.starts(lines[1]), "\n".join(lines))
            self.assertEqual(1, sum("Jobs" in line for line in lines), "\n".join(lines))

    def test_the_speed_columns_are_aligned_in_all_the_lines(self):
        for node_count, width in ((1, 112), (1, 140), (3, 112), (3, 140)):
            with self.subTest(nodes=node_count, width=width):
                lines = self.render(node_count, width=width)
                columns = {line.index("rows/s") for line in lines if "rows/s" in line}
                self.assertEqual(1, len(columns), "\n".join(lines))
                # several hosts: a line each and none with their total; a single one: only the line of the speed
                self.assertEqual(node_count, sum("rows/s" in line for line in lines))
                self.assertEqual(1, len({self.starts(line)[0] for line in lines if "Jobs" in line}),
                                 "\n".join(lines))
        self.assertNotIn("rows/s", "\n".join(self.render(3, width=80)))


class TestPanelColumns(unittest.TestCase):
    def tracker(self, total, completed, speed, finished=False):
        tracker = new_box(total)
        tracker.row_task = types.SimpleNamespace(
            completed=completed, total=total, speed=speed, finished=finished, time_remaining=None, elapsed=1)
        return tracker

    def lines(self, tracker, width=None):
        return (plain(enb._console.progress._RowProgressColumn(tracker).get_render_str()),
                plain(enb._console.progress._JobsProgressColumn(tracker).get_render_str(width)))

    def bar(self, tracker, width=60):
        return plain(enb._console.progress._RowProgressBar(tracker).get_render_str(width))

    def test_the_count_is_in_the_rows_bar_and_nothing_else_is_in_the_rows_text(self):
        tracker = self.tracker(total=200, completed=50, speed=12.345)
        rows, jobs = self.lines(tracker)
        self.assertEqual("", rows.rstrip())  # no text: the rows are in the bar
        # at least as wide as the first bar of the lines below, so that the rows bar starts where the CPU bar does
        self.assertEqual(tracker.jobs_bar_width(), len(rows))
        self.assertNotIn("rows/s", jobs)  # a narrow box has no speed
        bar = self.bar(tracker)
        self.assertEqual(60, len(bar))
        self.assertIn(" Progress: 050/200 rows (25%) ", bar)
        self.assertNotIn("rows/s", bar)  # the speed is in its own column
        self.assertNotIn("+", bar)  # no eta known: no "+⏱" and no elapsed time (that is in the top right corner)
        self.assertNotRegex(bar, r"\d+(\.\d)?s ")
        # centered
        label = bar.strip("━─")
        left, right = bar.index(label), len(bar) - bar.index(label) - len(label)
        self.assertLessEqual(abs(left - right), 1)
        self.assertEqual({"━", "─"}, set(bar.replace(label, "")))
        # with many rows the count is wider than the jobs bar
        rows, _ = self.lines(self.tracker(total=10 ** 9, completed=5, speed=None))
        self.assertEqual(" " * len("Rows: 0000000005/1000000000"), rows)  # as wide as the count was, without it

    def test_the_speed_has_its_text_and_a_line_plot_in_a_column_before_the_bars(self):
        import io
        tracker = self.tracker(total=200, completed=50, speed=12.345)
        tracker.progress.speed_history = lambda points, resolution=None: [1, 2, 3, 4, 5, 6, 7, 8] * 2
        from unittest import mock
        patch = mock.patch.object(type(tracker.progress), "speed", new_callable=mock.PropertyMock, return_value=12.345)
        patch.start()
        self.addCleanup(patch.stop)
        for width, plot in ((140, True), (110, False)):
            tracker.console = rich.console.Console(width=width, file=io.StringIO(), force_terminal=False)
            rows, jobs = self.lines(tracker, width - 6)
            # a single machine: one line with the speed, its plot in all the width before the text, and not again after
            self.assertEqual("", rows.rstrip())
            self.assertNotIn("rows/s", jobs)
            self.assertIn("Jobs:", jobs)
            line = plain(tracker.speed_markup(fill_width=width - 6))
            self.assertEqual(width - 6, len(line))
            self.assertTrue(line.endswith("12.35 rows/s"), line)
            self.assertTrue(any(c in enb._console.progress.PLOT_LEVELS for c in line), line)
        tracker.console = rich.console.Console(width=90, file=io.StringIO(), force_terminal=False)
        self.assertNotIn("Speed", self.lines(tracker, 84)[1])  # too narrow
        self.assertEqual(0, tracker.speed_width())

    def test_speed_plots_are_lines_on_the_same_scale(self):
        plot = enb._console.progress.speed_plot
        self.assertEqual(" " * 14, plot([], 5))
        self.assertEqual(" " * 14, plot([1, 2], 0))
        self.assertEqual(" ▁▂▃▄▅▆▇", plot([0, 1, 2, 3, 4, 5, 6, 7], 8, 8))  # seven heights, blocks; zero has none
        self.assertEqual(" ▁▂", plot([0, 1, 2], 8, 3))
        self.assertEqual("  ▁▄", plot([0.5, 4], 8, 4))  # what is not known yet is blank
        # the same values are lower, as a whole, on a larger scale
        self.assertEqual("▇▇▇▇", plot([7] * 4, 7, 4))  # the highest is not a full block
        self.assertEqual("▂▂▂▂", plot([7] * 4, 28, 4))
        # at most the last `width` values
        self.assertEqual(plot([1, 2, 3, 4], 4, 4), plot([9, 9, 1, 2, 3, 4], 4, 4))

    def test_all_the_plots_share_the_scale_of_the_whole_computation(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        progress = tracker.progress
        progress.speed_history = lambda points, resolution=None: [2.0, 8.0, 4.0]
        progress.host_speed = lambda name: 3.0
        progress.host_speed_history = lambda name, points, resolution=None: [1.0, 2.0, 1.0]
        import io
        tracker.console = rich.console.Console(width=140, file=io.StringIO(), force_terminal=False)
        total, node = plain(tracker.speed_markup()), plain(tracker.speed_markup("node"))
        expected = enb._console.progress.speed_plot([1.0, 2.0, 1.0], 8.0)
        self.assertIn(expected, node)
        self.assertIn(enb._console.progress.speed_plot([2.0, 8.0, 4.0], 8.0), total)
        self.assertEqual(len(total), len(node))

    def test_with_several_machines_each_one_plots_in_all_the_width_after_its_speed_and_there_is_no_total(self):
        import io  # pylint: disable=import-outside-toplevel
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        progress = tracker.progress
        progress.speed_history = lambda points, resolution=None: [2.0, 8.0, 4.0]
        progress.host_speed = lambda name: 3.0
        progress.host_speed_history = lambda name, points, resolution=None: [1.0, 2.0, 1.0]
        tracker.console = rich.console.Console(width=140, file=io.StringIO(), force_terminal=False)
        tracker.shows_host_names = lambda: True
        with unittest.mock.patch.object(type(tracker), "split_bars", new_callable=unittest.mock.PropertyMock,
                                        return_value=True):
            total, node = tracker.speed_markup(), plain(tracker.speed_markup("node", 100))
        self.assertIsNone(total)  # the sum of the speeds of the machines has no line
        self.assertTrue(node.lstrip().startswith("3.00 rows/s"), node)  # the text, then the plot
        self.assertEqual(100 - tracker.host_columns(100).width - 1, len(node))
        self.assertIn(enb._console.progress.speed_plot([1.0, 2.0, 1.0], 8.0, 10).strip(), node)

    def test_the_plots_have_a_fixed_scale_that_starts_with_a_character_and_grows_to_the_left(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        progress = tracker.progress
        progress._stopped_at = 1000.0
        progress.completed_rows = progress.row_count  # finished
        for seconds, expected in ((5, 1), (25, 3), (100, 10), (400, 14)):  # 10 s each character, at most 14
            progress._history = collections.deque([(1000.0 - seconds, 0), (1000.0, 10 * seconds)])
            speeds = progress.speed_history(14, 10.0)
            self.assertEqual(expected, len(speeds), seconds)
            self.assertTrue(all(abs(speed - 10.0) < 1e-6 for speed in speeds), speeds)
        line = enb._console.progress.speed_plot(speeds[:3], 10.0, 14)
        self.assertEqual(" " * 11, line[:11])  # what is before the computation is blank, the data is at the right
        import io  # pylint: disable=import-outside-toplevel
        tracker.console = rich.console.Console(width=140, file=io.StringIO(), force_terminal=False)
        text = plain(tracker.speed_markup(first=True))
        self.assertNotIn("↔", text)  # the time that the plot spans is in the bottom line of the screen (F7), not after it
        self.assertEqual(enb._console.progress.SPEED_TEXT_WIDTH + 1 + enb._console.progress.SPEED_PLOT_WIDTH, len(text))  # the plot has all its width
        self.assertEqual(0, enb._console.progress.SPEED_SCALE_SLOT)
        from enb._console import controls  # pylint: disable=import-outside-toplevel
        self.assertIn(f"{controls.SCALE_ICON} all", dict(controls.shortcuts())["F7"])  # the (round) time it spans

    def test_the_plot_has_no_label_with_the_time_that_it_spans_and_fills_its_width(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        style = tracker.style_bar_complete
        markup = enb._console.progress.speed_cell(tracker, 2.0, [1.0, 2.0, 1.0], 8.0, 40, scale="10m00s")
        self.assertNotIn("10m00s", markup)  # that time is in the shortcut of the bottom line
        self.assertNotIn("↔", markup)
        self.assertEqual(40, len(plain(markup)))
        self.assertTrue(markup.startswith(f"[{style} underline]" + " " * 20), markup)  # the plot starts at the left, all the width

    def test_the_part_loaded_from_persistence_is_a_dotted_line(self):
        tracker = self.tracker(total=200, completed=100, speed=None)
        tracker.progress.completed_rows = 100
        tracker.progress._chunk_stored_rows = 40  # of the 100 rows completed
        bar = self.bar(tracker, 80)
        stored = enb._console.progress.STORED_CHAR
        self.assertEqual(16, bar.count(stored), bar)
        self.assertTrue(bar.startswith(stored * 16 + "━"), bar)
        tracker.progress._chunk_stored_rows = 0
        self.assertNotIn(stored, self.bar(tracker, 80))

    def test_the_labels_of_the_bars_are_aligned_whatever_the_digits(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        lines = []
        for jobs, cpu, ram, swap in ((1, 0.05, 5, 0), (12, 0.5, 100, 45), (3, 1.0, 20, 7)):
            usage = dict(ram_total=100, ram_used=ram, swap_total=100, swap_used=swap, disk_total=100, disk_used=9,
                         disk_free=91, cpu=cpu, jobs=(jobs, 12))
            lines.append(plain(enb._console.progress.usage_bars(tracker, usage, 140)))
        # the figure is next to its name, with one blank at each end and no other
        for label in ("Jobs:", "CPU:", "RAM:", "Swap:", "Disk:"):
            for line in lines:
                at = line.index(label)
                self.assertEqual(" ", line[at - 1], (label, line))
                self.assertNotEqual(" ", line[at - 2], (label, line))
                if label not in ("CPU:", "Swap:", "Disk:"):  # the `%` of these does not move: the number has the blanks
                    self.assertNotEqual(" ", line[at + len(label)], (label, line))

    def test_texts_of_the_speed(self):
        text = enb._console.progress.speed_text
        self.assertEqual("", text(None))
        self.assertEqual("3m10s/row", text(1 / 190))
        self.assertEqual("1.50 rows/s", text(1.5))
        self.assertEqual("1234 rows/s", text(1234.4))
        self.assertEqual("44030 rows/s", text(44029.73))

    def test_the_eta_is_next_to_the_elapsed_time(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        icon = enb._console.progress.TIME_ICON
        tracker.row_task.time_remaining = 62
        self.assertIn(f"0.0s {icon}+ 01m 02s", tracker.panel.timed_title(100).plain)
        self.assertNotIn(icon, self.bar(tracker))  # the bar has no times: they are after it
        width = tracker._times_width
        start = tracker.panel.timed_title(100).plain.index("0.0s")
        # the width of the times does not shrink when the expected time goes, and they do not move
        tracker.row_task.time_remaining = None
        title = tracker.panel.timed_title(100)
        self.assertEqual(width, tracker._times_width)
        self.assertEqual(start, title.plain.index("0.0s"))
        self.assertTrue(title.plain.rstrip().endswith(f"0.0s {icon}"))
        # it grows with longer times, and stays there
        tracker.row_task.time_remaining = 3 * 3600 + 62
        tracker.panel.timed_title(100)
        self.assertGreater(tracker._times_width, width)
        longest = tracker._times_width
        tracker.row_task.time_remaining = 9
        tracker.panel.timed_title(100)
        self.assertEqual(longest, tracker._times_width)
        # the row of the checklist has the bar; its times are in the columns at the right end of the list
        self.assertIn("Progress", tracker.progress_cell(80).plain)
        self.assertNotIn(icon, tracker.progress_cell(80).plain)

    def test_the_history_of_the_speed(self):
        from unittest import mock
        clock = [1000.0]
        with mock.patch.object(enb._console.reporting.time, "monotonic", lambda: clock[0]):
            progress = enb._console.reporting.TableProgress(None, row_count=1000, chunk_size=1000)
            self.assertEqual([], progress.speed_history(4))
            completed = 0
            for second in range(1, 81):
                clock[0] += 1
                completed += 1 if second <= 40 else 4
                progress.update_chunk_completed_rows(completed)
            history = progress.speed_history(4)
            for expected, found in zip([1, 1, 4, 4], history):
                self.assertAlmostEqual(expected, found, delta=0.3)
            clock[0] += 25  # a short wait does not show
            self.assertEqual(history, progress.speed_history(4))
            clock[0] += 200
            self.assertLess(progress.speed_history(4)[-1], 1)

    def test_elapsed_time_is_in_the_top_right_corner_of_the_box(self):
        import io
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        for width in (60, 130):
            console = rich.console.Console(width=width, color_system=None, force_terminal=False, record=True,
                                           file=io.StringIO())
            console.print(tracker.panel)
            top = console.export_text().splitlines()[0]
            self.assertEqual(width, len(top))
            self.assertTrue(top.startswith("╭─ ") and top.endswith(f"s {enb._console.progress.TIME_ICON} ─╮"), top)
            self.assertIn("─ Table", top[:12] + "─ Table")
        # too narrow for both: only the title
        console = rich.console.Console(width=12, color_system=None, force_terminal=False, record=True,
                                       file=io.StringIO())
        console.print(tracker.panel)
        self.assertNotIn(enb._console.progress.TIME_ICON, console.export_text().splitlines()[0])

    def test_bars_have_a_dim_outline_and_a_color_that_grows_in_it(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        markup = enb._console.progress.labeled_bar(tracker, 10, 3, " 5% ", enb._console.progress.heat_style(0.3))
        text = plain(markup)
        self.assertEqual(10, len(text))
        self.assertEqual("━" * 3, text[:3])
        self.assertEqual(" 5% ", text[3:7])  # centered, over the fill and then the outline
        self.assertEqual({"─"}, set(text[7:]))
        self.assertIn(f"[{tracker.style_bar_track}]─", markup)
        self.assertIn(f"[{enb._console.progress.heat_style(0.3)}]━", markup)
        # an empty bar is only the outline
        self.assertEqual("─" * 10, plain(enb._console.progress.labeled_bar(tracker, 10, 0, "")))

    def test_the_letters_of_a_bar_follow_its_color(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        fill = enb._console.progress.heat_style(0.9)
        markup = enb._console.progress.labeled_bar(tracker, 10, 5, " 90% ", fill)  # the label spans the end of the fill
        # " 90% " is at columns 2-6 and the fill covers 5 columns: " 90" over the fill, "% " over the outline
        self.assertIn(f"[{fill}]9[/{fill}]", markup)
        self.assertIn(f"[{fill}]0[/{fill}]", markup)
        self.assertIn(f"[{tracker.style_text_label}]%[/{tracker.style_text_label}]", markup)
        # the rows bar too: progress bar with the outline and the color of the fill
        rows = enb._console.progress._RowProgressBar(tracker).get_render_str(80)  # wide enough for the label to be out of the fill
        self.assertEqual(20, rows.count(f"[{tracker.style_bar_complete}]━"))
        self.assertIn(f"[{tracker.style_bar_track}]─", rows)

    def test_rows_bar_is_filled_in_proportion_and_has_the_finished_color(self):
        tracker = self.tracker(total=200, completed=50, speed=None)
        column = enb._console.progress._RowProgressBar(tracker)
        markup = column.get_render_str(80)
        self.assertEqual(20, markup.count(f"[{tracker.style_bar_complete}]━"))
        self.assertNotIn(tracker.style_bar_finished, markup)
        tracker = self.tracker(total=10, completed=10, speed=3.0, finished=True)
        self.assertIn(tracker.style_bar_finished, enb._console.progress._RowProgressBar(tracker).get_render_str(40))
        self.assertIn(" Progress: 10/10 rows (100%) ", self.bar(tracker))

    @staticmethod
    def jobs_bar(tracker, line):
        """The jobs bar of the line of the only host: the first one."""
        return line[:tracker.jobs_bar_width()]

    def test_jobs_line_fills_the_given_width(self):
        for width in (50, 80, 130):
            _, jobs = self.lines(self.tracker(total=200, completed=50, speed=1.0), width)
            self.assertEqual(width, len(jobs))

    def test_the_jobs_label_is_inside_its_bar_which_comes_first_and_fits_999_jobs(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        tracker.progress.max_jobs, tracker.progress.running_jobs = 12, 7
        self.assertEqual(len(" Jobs: 999/999 ") + 2, tracker.jobs_bar_width())
        _, jobs = self.lines(tracker, 130)
        bar = self.jobs_bar(tracker, jobs)
        label = " Jobs:7/12 "
        self.assertIn(label, bar)
        left, right = bar.index(label), len(bar) - bar.index(label) - len(label)
        self.assertLessEqual(abs(left - right), 1)
        self.assertEqual(set(bar.replace(label, "")), {"━", "─"})
        self.assertEqual(1, jobs.count("Jobs"))  # no label outside the bar
        tracker.progress.max_jobs, tracker.progress.running_jobs = 1024, 1024
        _, jobs = self.lines(tracker, 130)
        self.assertIn(" Jobs:1024/1024 ", self.jobs_bar(tracker, jobs))

    def test_swap_and_disk_fit_their_labels_and_cpu_and_ram_take_the_rest(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        usage = dict(ram_total=100, ram_used=20, swap_total=100, swap_used=1, disk_total=100, disk_used=10,
                     disk_free=90, cpu=0.1, jobs=(1, 2))
        for width in (100, 180):
            line = plain(enb._console.progress.usage_bars(tracker, usage, width))
            self.assertEqual(width, len(line))
            fitted = [tracker.jobs_bar_width(), len(" Swap: 100% ") + 4, len(" Disk: 100% ") + 4]
            shared = width - 4 - sum(fitted)
            sizes = [fitted[0], shared - shared // 2, shared // 2, fitted[1], fitted[2]]
            position = 0
            for label, size in zip(("Jobs", "CPU", "RAM", "Swap", "Disk"), sizes):
                self.assertIn(label, line[position:position + size])
                position += size + 1

    USAGE = dict(ram_total=100, ram_used=20, swap_total=100, swap_used=1, disk_total=100, disk_used=79, cpu=0.1,
                 jobs=(1, 2))

    def test_swap_and_disk_keep_their_width_and_the_rest_goes_to_the_ram_and_the_cpu(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        lines = {width: plain(enb._console.progress.usage_bars(tracker, self.USAGE, width)) for width in range(130, 136)}
        spans = set()
        for width, line in lines.items():
            self.assertEqual(width, len(line))
            spans.add(line.index("Disk:") - line.index("Swap:"))
        self.assertEqual(1, len(spans), spans)  # three lines at each side of the labels: they do not grow
        # the RAM bar is the one that gets the character that is left over when it is not shared in halves
        first, second = (line.index("Swap:") - line.index("RAM:") for line in (lines[130], lines[131]))
        self.assertGreaterEqual(abs(second - first), 0)

    def test_in_narrow_lines_the_swap_and_disk_have_less_padding_then_short_names_and_then_bars_are_dropped(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        seen = []
        for width in range(120, 40, -1):
            line = plain(enb._console.progress.usage_bars(tracker, self.USAGE, width))
            self.assertEqual(width, len(line))
            stage = "full" if "Swap:" in line else "short" if "Swp:" in line else "dropped"
            if not seen or seen[-1] != stage:
                seen.append(stage)
            self.assertNotIn("Disk:" if stage != "full" else "Dsk:", line)
            if stage == "full":
                self.assertTrue(all(label in line for label in ("CPU:", "RAM:", "Disk:")), line)
        self.assertEqual(["full", "short", "dropped"], seen)

    def test_swap_and_disk_bars_have_the_same_width_and_columns_whatever_their_figures(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        lines = []
        for swap, disk, swap_total in ((1, 79, 100), (0, 100, 100), (45, 7, 100), (0, 5, 0)):
            usage = dict(ram_total=100, ram_used=20, swap_total=swap_total, swap_used=swap, disk_total=100,
                         disk_used=disk, disk_free=100 - disk, cpu=0.1, jobs=(1, 2))
            line = plain(enb._console.progress.usage_bars(tracker, usage, 140))
            self.assertEqual(140, len(line))
            lines.append(line)
            figure = "-" if not swap_total else f"{swap}%"
            self.assertIn(f" Swap:{figure.rjust(4)} ", line)
            self.assertIn(f" Disk:{str(disk) + chr(37):>4} ", line)
        # Every host has its bars in the same columns: the labels end in the same one (the blanks that the figure does not
        # use are before the name, so the names move by up to the blanks of the figure)
        for label in ("Jobs", "CPU", "RAM", "Swap", "Disk"):
            positions = [line.index(label) for line in lines]
            self.assertLessEqual(max(positions) - min(positions), 3, label)

    def test_the_ram_bar_shows_the_ram_scale(self):
        from unittest import mock
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        tracker.progress.table.min_ram_scale = 2
        self.assertEqual(2, tracker.progress.ram_scale)  # nothing measured
        tracker.progress.update_calibration(dict(scale=9.0))
        self.assertEqual(9, tracker.progress.ram_scale)  # expected RAM over input size, larger than the minimum
        tracker.progress.update_calibration(dict(scale=1.0))
        self.assertEqual(2, tracker.progress.ram_scale)  # never below min_ram_scale
        tracker.progress.update_calibration(dict(scale=4.4))
        usage = dict(ram_total=100, ram_used=60, swap_total=100, swap_used=1, disk_total=100, disk_used=10,
                     disk_free=90)
        with mock.patch.object(enb._console.reporting, "cpu_usage", return_value=0.5), \
                mock.patch.object(enb._console.reporting, "system_usage", return_value=usage):
            _, line = self.lines(tracker, 130)
            self.assertIn(" RAM (x4.4):60% ", line)
            self.assertNotIn("MScale", line)
            _, narrow = self.lines(tracker, 44)  # no room for the scale
            self.assertIn(" RAM:60% ", narrow)

    def test_the_ram_that_may_not_be_used_is_tinted_at_the_right_with_a_mark(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        markup = enb._console.progress.labeled_bar(tracker, 40, 10, " RAM: 25% ", enb._console.progress.heat_style(0.25), reserved=4)
        text = plain(markup)
        self.assertEqual(40, len(text))
        self.assertEqual("|┈┈┈", text[36:])  # the last 4 characters, marked where they begin
        self.assertEqual(3, markup.count(f"[{tracker.style_bar_reserved}]┈"))
        self.assertIn(f"[{tracker.style_bar_reserved_mark}]|", markup)
        self.assertNotIn("|", plain(enb._console.progress.labeled_bar(tracker, 40, 10, " RAM: 25% ", reserved=0)))
        # the mark is at its exact position, but never over the label (at columns 15-24): next to it, on the nearer side
        labeled = lambda reserved: plain(enb._console.progress.labeled_bar(tracker, 40, 10, " RAM: 25% ", reserved=reserved))
        for reserved in range(5, 31):
            text = labeled(reserved)
            self.assertIn(" RAM: 25% ", text, (reserved, text))
            self.assertEqual(1, text.count("|"), (reserved, text))
            self.assertEqual(40, len(text))
            limit = 40 - reserved
            expected = limit if not 15 <= limit < 25 else (14 if limit - 15 < 5 else 25)
            self.assertEqual("|", text[expected], (reserved, text))
        # a use above the limit keeps the color of the fill
        markup = enb._console.progress.labeled_bar(tracker, 40, 39, " RAM: 97% ", enb._console.progress.heat_style(0.97), reserved=4)
        self.assertEqual(2, markup[markup.index("|"):].count(f"[{enb._console.progress.heat_style(0.97)}]━"))

    def test_only_the_ram_bar_of_this_machine_has_the_reserved_part(self):
        from unittest import mock
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        usage = dict(ram_total=100, ram_used=20, swap_total=100, swap_used=1, disk_total=100, disk_used=10,
                     disk_free=90, cpu=0.1, jobs=(1, 2))
        line = enb._console.progress.usage_bars(tracker, usage, 150, reserved={"ram": 0.1})
        parts = plain(line)
        self.assertEqual(1, parts.count("|"))
        self.assertGreater(parts.index("|"), parts.index("RAM"))
        self.assertLess(parts.index("|"), parts.index("Swap"))

    def test_the_reserved_part_goes_on_into_the_swap(self):
        from unittest import mock
        meter = mock.Mock(host_total=100, cgroup_limit=None, cgroup_swap_limit=None)
        meter.target = lambda fraction: fraction * 100

        def reserved(ram_fraction):
            found = enb._console.reporting.reserved_fractions(mock.Mock(ram_fraction=ram_fraction))
            return {key: round(value, 3) for key, value in found.items()}

        with mock.patch.object(enb.tables._ram_budget, "MemoryMeter", return_value=meter), \
                mock.patch.object(enb.tables._ram_budget, "host_swap_total", return_value=50) as swap_total:
            self.assertEqual({"ram": 0.1, "swap": 1.0}, reserved(0.9))
            self.assertEqual({"swap": 1.0}, reserved(1))
            self.assertEqual({"swap": 0.6}, reserved(1.2))  # 20 of the 50 of swap may be used
            self.assertEqual({}, reserved(1.5))
            self.assertEqual({}, reserved(0))  # no limit
            meter.cgroup_limit = 95  # in a container with a limit, even if the rows have none
            self.assertEqual({"ram": 0.05, "swap": 1.0}, reserved(0))
            meter.cgroup_swap_limit = 10  # the limit is in the RAM: the swap is all beyond it, whatever its own limit
            self.assertEqual({"ram": 0.05, "swap": 1.0}, reserved(0))
            swap_total.return_value = 0  # a machine without swap
            self.assertEqual({"ram": 0.05}, reserved(0))

    def test_the_remote_nodes_have_their_own_reserved_part(self):
        from unittest import mock
        snapshot = [dict(head=True, ip="a", name="head", node_id="1"),
                    dict(head=False, ip="b", name="own", node_id="2"),
                    dict(head=False, ip="c", name="default", node_id="3"),
                    dict(head=False, ip="d", name="free", node_id="4")]
        with mock.patch.object(enb.tables._ram_gate, "machine_floors", return_value={"b": 0.25, "d": 0.0}), \
                mock.patch.object(enb.tables._ram_gate, "floor_fraction", return_value=0.1):
            nodes = enb._console.reporting.merge_nodes(snapshot, [])
        self.assertEqual({"head": {"ram": 0.1, "swap": 1.0}, "own": {"ram": 0.25, "swap": 1.0},
                          "default": {"ram": 0.1, "swap": 1.0}, "free": {}},
                         {node["name"]: node["reserved"] for node in nodes})

    def test_the_mark_of_the_limit_blinks_in_the_live_box_showing_the_character_of_the_bar_in_its_place(self):
        from unittest import mock
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        bar = lambda **kwargs: plain(enb._console.progress.labeled_bar(tracker, 40, 10, " RAM: 25% ", reserved=4, **kwargs))
        with mock.patch.object(enb._console.progress, "limit_mark_visible", return_value=False):
            self.assertEqual("|", bar()[36])  # a box that is not live does not blink
            self.assertEqual("┈", bar(blink=True)[36])  # the character of the bar, not a blank
            self.assertEqual(bar().replace("|", "┈"), bar(blink=True))
        with mock.patch.object(enb._console.progress, "limit_mark_visible", return_value=True):
            self.assertEqual("|", bar(blink=True)[36])
        with mock.patch("time.time", return_value=100.2):
            self.assertTrue(enb._console.progress.limit_mark_visible())
        with mock.patch("time.time", return_value=100.7):
            self.assertFalse(enb._console.progress.limit_mark_visible())

    def test_a_single_bar_has_the_mark_of_the_limit(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        usage = dict(ram_total=100, ram_used=20, swap_total=100, swap_used=1, disk_total=100, disk_used=10,
                     disk_free=90, cpu=0.1, jobs=(1, 2))
        mark = tracker.style_bar_reserved_mark
        for reserved, marks in (({"ram": 0.2, "swap": 1.0}, 1), ({"swap": 0.1}, 1), ({"swap": 1.0}, 0), ({}, 0)):
            markup = enb._console.progress.usage_bars(tracker, usage, 150, reserved=reserved)
            self.assertEqual(marks, markup.count(f"[{mark}]|"), reserved)

    def test_the_separator_can_be_in_the_swap_bar(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        usage = dict(ram_total=100, ram_used=20, swap_total=100, swap_used=1, disk_total=100, disk_used=10,
                     disk_free=90, cpu=0.1, jobs=(1, 2))
        markup = enb._console.progress.usage_bars(tracker, usage, 150, reserved={"swap": 0.4})
        parts = plain(markup)
        self.assertEqual(1, parts.count("|"))
        self.assertGreater(parts.index("|"), parts.index("Swap"))
        self.assertLess(parts.index("|"), parts.index("Disk"))

    def test_the_rows_of_a_host_are_bold(self):
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        bold, plain_style = tracker.style_text_completed, tracker.style_text_total
        columns = enb._console.progress.HostColumns(6, 4, {"node-a": "  42"})
        self.assertIn(f"   [{bold}]42[/{bold}]", enb._console.progress.host_prefix(tracker, columns, "node-a"))
        columns = enb._console.progress.HostColumns(6, 9, {"node-a": " 42 (21%)"})
        self.assertIn(f"  [{bold}]42[/{bold}][{plain_style}] (21%)[/{plain_style}]",
                      enb._console.progress.host_prefix(tracker, columns, "node-a"))

    def test_all_the_bars_of_a_host_are_on_its_line_with_the_heat_of_their_fills(self):
        from unittest import mock
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        tracker.progress.max_jobs, tracker.progress.running_jobs = 12, 7
        column = enb._console.progress._JobsProgressColumn(tracker)
        width = 130
        usage = dict(ram_total=100, ram_used=50, swap_total=100, swap_used=95, disk_total=100, disk_used=10,
                     disk_free=90)
        with mock.patch.object(enb._console.reporting, "cpu_usage", return_value=0.5), \
                mock.patch.object(enb._console.reporting, "system_usage", return_value=usage):
            markup = column.get_render_str(width)
        text = plain(markup)
        self.assertEqual(width, len(text))
        for label in (" Jobs:7/12 ", " CPU: 50% ", " RAM (x1):50% ", " Swap: 95% ", " Disk: 10% "):
            self.assertIn(label, text)
        self.assertIn(enb._console.progress.heat_style(0.5), markup)
        self.assertIn(enb._console.progress.heat_style(0.95), markup)
        self.assertIn(f"[{tracker.style_bar_complete}]━", markup)  # the jobs bar has the color of the rows bar
        with mock.patch.object(enb._console.reporting, "cpu_usage", return_value=None), \
                mock.patch.object(enb._console.reporting, "system_usage", return_value=usage):
            self.assertIn(" CPU:   - ", plain(column.get_render_str(width)))
        # narrow lines drop the last bars (disk, then swap, RAM and CPU), never the jobs
        jobs_width = tracker.jobs_bar_width()
        with mock.patch.object(enb._console.reporting, "cpu_usage", return_value=0.5), \
                mock.patch.object(enb._console.reporting, "system_usage", return_value=usage):
            narrower = plain(column.get_render_str(jobs_width + 2 * (enb._console.progress.MIN_BAR_WIDTH + 1) + 2))
            self.assertIn("RAM", narrower)
            self.assertNotIn("Swap", narrower)
            self.assertNotIn("Disk", narrower)
            narrowest = plain(column.get_render_str(jobs_width + 3))
            self.assertIn("7/12", narrowest)
            self.assertNotIn("CPU", narrowest)

    def test_heat_goes_from_blue_to_green_at_half_then_orange_and_red(self):
        self.assertEqual("#3f7fff bold", enb._console.progress.heat_style(0))
        self.assertEqual("#2fd04f bold", enb._console.progress.heat_style(0.5))
        self.assertEqual("#ff9f1c bold", enb._console.progress.heat_style(0.75))
        self.assertEqual("#ff3b30 bold", enb._console.progress.heat_style(1))
        self.assertEqual(enb._console.progress.heat_style(0), enb._console.progress.heat_style(-3))
        self.assertEqual(enb._console.progress.heat_style(1), enb._console.progress.heat_style(7))
        self.assertNotIn(enb._console.progress.heat_style(0.25), (enb._console.progress.heat_style(0), enb._console.progress.heat_style(0.5)))

    def batch_bar(self, tracker, width=60):
        return plain(enb._console.progress._BatchBarColumn(tracker).get_render_str(width))

    def test_the_status_is_in_the_batch_bar_and_the_jobs_bar_only_has_jobs(self):
        from unittest import mock
        tracker = self.tracker(total=200, completed=50, speed=1.0)
        model = tracker.progress
        model.max_jobs, model.running_jobs = 12, 6
        model.start_chunk(100)
        model.completed_rows = 50
        with model.activity(enb._console.reporting.Status.PREPARING):
            self.assertIn(" Preparing ", self.batch_bar(tracker))
            _, line = self.lines(tracker, 130)
            self.assertIn(" Jobs:6/12 ", self.jobs_bar(tracker, line))
            self.assertNotIn("preparing", line)
        with model.activity(enb._console.reporting.Status.SAVING, "1000 rows to persistence"):
            self.assertIn(" Saving ", self.batch_bar(tracker, enb._console.progress.BATCH_BAR_WIDTH))
            self.assertNotIn("1000 rows", self.batch_bar(tracker, enb._console.progress.BATCH_BAR_WIDTH))
            self.assertIn(enb._console.progress.ConsoleReporter.style_bar_status,
                          enb._console.progress._BatchBarColumn(tracker).get_render_str(80))
            with mock.patch.object(enb._console.reporting, "cpu_usage", return_value=0.25):
                _, line = self.lines(tracker, 300)
            self.assertNotIn("saving", line)
            self.assertIn(" CPU: 25% ", line)
        # while the first rows of a kind or size are measured, and with no RAM for more rows
        for status in (enb._console.reporting.Status.MEASURING, enb._console.reporting.Status.RAM_FULL,
                       enb._console.reporting.Status.RAM_LOW):
            model.update_calibration(dict(scale=None, hold=status))
            self.assertIn(f" {status.value[:1].upper()}{status.value[1:]} ", self.batch_bar(tracker))
            _, line = self.lines(tracker, 130)
            self.assertIn(" Jobs:6/12 ", self.jobs_bar(tracker, line))
        model.update_calibration(dict(scale=None, hold=None))
        self.assertNotIn("RAM", self.batch_bar(tracker))

    def test_the_batch_bar_shows_the_batch_and_when_the_results_are_stored_next(self):
        from unittest import mock
        tracker = self.tracker(total=1000, completed=0, speed=2.0)
        model = tracker.progress
        clock = [100.0]
        with mock.patch.object(enb._console.reporting.time, "monotonic", lambda: clock[0]):
            model.save_period, model.last_saved_at = 300, 100.0
            self.assertEqual(" - ", enb._console.progress.batch_label(model))  # no batch yet
            model.start_chunk(400)
            self.assertEqual(0, model.batch_done)
            self.assertEqual(" Save in 5m00s ", enb._console.progress.batch_label(model))
            clock[0] = 220.0
            model.completed_rows = 100
            self.assertEqual(100, model.batch_done)
            self.assertEqual(180.0, model.next_save_seconds)
            snapshot = model.snapshot()
            self.assertEqual((400, 100, 180.0), (snapshot.batch_rows, snapshot.batch_done, snapshot.next_save_seconds))
            # the filled part is the time that has passed since the last store: 120 s of 300 s are 40% of 80 characters
            style = enb._console.progress.ConsoleReporter.style_bar_batch
            bar = enb._console.progress._BatchBarColumn(tracker).get_render_str(80)
            self.assertEqual(32, bar.count(f"[{style}]━"))
            self.assertIn(" Save in 3m00s ", plain(bar))
            clock[0] = 100.0
            self.assertEqual(0, enb._console.progress._BatchBarColumn(tracker).get_render_str(80).count(f"[{style}]━"))
            clock[0] = 400.0  # overdue: all of it
            self.assertEqual(80 - len(enb._console.progress.batch_label(model)),
                             enb._console.progress._BatchBarColumn(tracker).get_render_str(80).count(f"[{style}]━"))
            clock[0] = 220.0
            # the store resets the time, and the end of the batch the batch
            with model.activity("saving"):
                clock[0] = 230.0
            self.assertEqual(230.0, model.last_saved_at)
            model.complete_chunk(rows=400)
            self.assertIsNone(model.batch_rows)
            model.save_period = 0
            self.assertIsNone(model.next_save_seconds)
            model.start_chunk(10)
            self.assertEqual(" ", enb._console.progress.batch_label(model))

    def test_the_batch_label_always_has_a_line_at_each_side(self):
        tracker = self.tracker(total=1000, completed=0, speed=2.0)
        model = tracker.progress
        model.save_period, model.last_saved_at = 300, 0.0
        model.start_chunk(400)
        model.next_save_seconds  # noqa
        for width in (16, 12, 9):
            text = plain(enb._console.progress._BatchBarColumn(tracker).get_render_str(width))
            self.assertEqual(width, len(text), text)
            self.assertNotIn(text[0], " ")  # a line of the bar, not the padding of the label
            self.assertNotIn(text[-1], " ")
        with mock.patch.object(type(model), "status", new_callable=mock.PropertyMock, return_value="saving the rows"):
            text = plain(enb._console.progress._BatchBarColumn(tracker).get_render_str(16))
            self.assertEqual(16, len(text))
            self.assertTrue(text[0] in "─━" and text[-1] in "─━", text)

    def test_the_save_bar_is_next_to_the_title_of_the_current_stage_and_not_in_the_row_of_the_table(self):
        import io  # pylint: disable=import-outside-toplevel

        def cells(width, room, ready=True, status=None):
            tracker = new_box(96, info=True)
            tracker.row_task = types.SimpleNamespace(completed=50, total=96, speed=1.5, finished=False,
                                                     time_remaining=24.0, elapsed=4)
            tracker.console = rich.console.Console(width=width, file=io.StringIO(), force_terminal=False)
            if ready:
                tracker.progress.save_period, tracker.progress.last_saved_at = 300, time.monotonic()
                tracker.progress.start_chunk(40)
            with mock.patch.object(type(tracker.progress), "status", new_callable=mock.PropertyMock, return_value=status):
                save = tracker.save_cell(20)
                return tracker.progress_cell(room).plain, None if save is None else save.plain
        row, save = cells(130, 100)
        self.assertEqual(100, len(row), row)
        self.assertIn("Progress: 50/96 rows (52%)", row)
        self.assertNotIn(enb._console.progress.TIME_ICON, row)  # the times are at the right end of the list
        self.assertNotIn("Save in", row)  # and the save bar is not in the row
        self.assertEqual(20, len(save))
        self.assertIn("Save in", save)
        self.assertIsNone(cells(60, 100)[1])  # a narrow box has no room for it
        self.assertIsNone(cells(130, 100, ready=False)[1])  # no batch or no time to the next store known
        self.assertIsNone(cells(130, 100, status="saving")[1])  # the table does something else

    def test_the_status_is_in_the_bar_of_the_row_before_its_label_with_the_style_of_the_label(self):
        import io  # pylint: disable=import-outside-toplevel
        tracker = new_box(96, info=True)
        tracker.row_task = types.SimpleNamespace(completed=50, total=96, speed=1.5, finished=False, time_remaining=24.0,
                                                 elapsed=4)
        tracker.console = rich.console.Console(width=130, file=io.StringIO(), force_terminal=False)
        with mock.patch.object(type(tracker.progress), "status", new_callable=mock.PropertyMock, return_value="measuring"):
            cell = tracker.progress_cell(100)
            markup = enb._console.progress._RowProgressBar(tracker).get_render_str(
                100, side=" Measuring ")
        self.assertEqual(100, len(cell.plain))
        self.assertLess(cell.plain.index(" Measuring "), cell.plain.index(" Progress: "))
        self.assertNotIn(tracker.style_bar_status, markup)  # no color of its own
        self.assertNotIn("measuring", cell.plain)  # the first letter is a capital
        # too narrow for both: only the label of the progress
        narrow = enb._console.progress._RowProgressBar(tracker).get_render_str(40, side=" Measuring ")
        self.assertNotIn("Measuring", plain(narrow))

    def test_cpu_usage_is_a_cached_fraction(self):
        enb._console.reporting._Readings.cpu.update(time=0.0, value=None)
        first = enb._console.reporting.cpu_usage(now=100.0)
        self.assertTrue(first is None or 0.0 <= first <= 1.0)
        self.assertEqual(first, enb._console.reporting.cpu_usage(now=100.2))
        enb._console.reporting._Readings.cpu.update(time=0.0, value=None)

    def test_cpu_usage_is_that_of_the_whole_machine_not_only_of_the_workers(self):
        import psutil  # pylint: disable=import-outside-toplevel
        enb._console.reporting._Readings.cpu.update(time=0.0, value=None)
        with mock.patch.object(psutil, "cpu_percent", return_value=37.5) as meter:
            self.assertEqual(0.375, enb._console.reporting.cpu_usage(now=500.0))
            self.assertEqual(0.375, enb._console.reporting.cpu_usage(now=500.1, on_ray_node=True))  # cached
        meter.assert_called_once_with(None)
        enb._console.reporting._Readings.cpu.update(time=0.0, value=None)


class TestWorkerBlocks(unittest.TestCase):
    #: The color of each state of a CPU: running, waiting for memory, allowed and left out by the limit
    STATES = {"bold #3fb950": "R", "#e6c15c": "W", "#3fb950": "A", "#5c5c5c": "L"}

    def blocks(self, running, allowed, total, per_char=1, waiting=0):
        """One letter per block: the state that its color tells (all the blocks have the same glyph)."""
        markup = enb._console.progress.worker_blocks(new_box(3), running, allowed, total, per_char, waiting)
        glyphs = re.findall(r"\[((?:bold )?#[0-9a-f]{6})\]([^\[]+)\[/", markup)
        self.assertEqual({"■", "□"}, {glyph for _, glyph in glyphs} - {"█", "▇", "▆", "▅", "▄", "▃", "▂", "▁"}
                         | ({"■", "□"} - {glyph for _, glyph in glyphs}))
        # the glyph depends on the state alone: a fill for the running and waiting ones, an outline for the others
        for color, glyph in glyphs:
            self.assertEqual("■" if color == "bold #3fb950" or color == "#e6c15c" else "□", glyph)
        return "".join(self.STATES[color] for color, _ in glyphs)

    def test_the_state_of_each_cpu_is_the_color_of_the_same_glyph(self):
        self.assertEqual("RRAALLLL", self.blocks(2, 4, 8))
        self.assertEqual("RRRWAL", self.blocks(3, 5, 6, waiting=1))
        self.assertEqual("RRRR", self.blocks(4, 4, 4))
        self.assertEqual("LLLL", self.blocks(0, 0, 4))

    def test_the_running_are_bold_green_the_allowed_green_and_the_limited_out_dark_gray(self):
        markup = enb._console.progress.worker_blocks(new_box(3), 1, 2, 3)
        self.assertEqual("[bold #3fb950]■[/bold #3fb950][#3fb950]□[/#3fb950][#5c5c5c]□[/#5c5c5c]", markup)

    def test_when_not_all_the_cpus_fit_the_last_displayable_ones_are_dots(self):
        plain_blocks = lambda *args, **kwargs: re.sub(r"\[/?[^\]]*\]", "", enb._console.progress.worker_blocks(
            new_box(3), *args, **kwargs))
        self.assertEqual("■■■■■■■···", plain_blocks(8, 20, 32, limit=10))
        self.assertEqual("■■■■□□□□□□", plain_blocks(4, 10, 10, limit=10))  # they fit: nothing is cut
        self.assertEqual("···", plain_blocks(8, 20, 32, limit=3))

    def test_with_groups_of_cpus_a_character_is_as_high_as_the_share_running(self):
        markup = enb._console.progress.worker_blocks(new_box(3), 6, 8, 12, 4, 0)
        self.assertEqual("█▄▁", re.sub(r"\[/?[^\]]*\]", "", markup)[:3])


class TestFigureNextToName(unittest.TestCase):
    def test_the_figure_is_next_to_the_name_with_one_blank_at_each_end(self):
        close = enb._console.progress.close_figure
        self.assertEqual(" CPU:5% ", close(" CPU:  5% "))
        self.assertEqual(" CPU:50% ", close(" CPU: 50% "))
        self.assertEqual(" RAM (x4.4):5% ", close("  RAM (x4.4):  5% "))
        self.assertEqual(" Jobs:7/12 ", close(" Jobs:  7/12 "))
        self.assertEqual(" 5% ", close(" 5% "))


class TestStageProgress(unittest.TestCase):
    def test_the_stage_that_runs_has_the_mean_of_the_progress_of_its_tables(self):
        stages = [dict(label="0", state="done", fraction=1.0), dict(label="1", state="current", fraction=0.1),
                  dict(label="2", state="scheduled", fraction=None)]
        steps = [dict(kind="table", fraction=1.0), dict(kind="table", fraction=0.5), dict(kind="table", fraction=None),
                 dict(kind="plot", fraction=None)]
        found = enb._console.progress._with_stage_progress(stages, steps)
        self.assertEqual([1.0, 0.75, None], [stage["fraction"] for stage in found])
        self.assertEqual(0.1, stages[1]["fraction"])  # the plan is not changed
        self.assertEqual(0.1, enb._console.progress._with_stage_progress(stages, [])[1]["fraction"])


class TestLiveConsole(unittest.TestCase):
    def test_class_console_is_the_console_of_the_newest_tracker(self):
        tracker = new_box(3)
        console = enb._console.progress.ConsoleReporter.console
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
        model = new_box(100).progress
        local_cpus = model.max_jobs
        with mock.patch.object(enb.parallel._ray, "cluster_cpu_count", return_value=local_cpus + 12):
            model._max_jobs_checked_at = 0
            model.update_running_jobs(10 ** 6)
            self.assertEqual(local_cpus + 12, model.max_jobs)
            self.assertEqual(local_cpus + 12, model.running_jobs)
        with mock.patch.object(enb.parallel._ray, "cluster_cpu_count", return_value=None):
            model.update_running_jobs(3)
            self.assertEqual(3, model.running_jobs)


class TestSystemReadings(unittest.TestCase):
    """The readings of the memory and the disk, and what the dispatcher reports."""

    def test_segmented_bar_two_consecutive_segments(self):
        bar = enb._console.progress.segmented_bar(10, [0.3, 0.2], ["a", "b", "c"])
        self.assertEqual("[a]━[/a]" * 3 + "[b]━[/b]" * 2 + "[c]─[/c]" * 5, bar)
        self.assertEqual("[a]━[/a]" + "[b]━[/b]" + "[c]─[/c]" * 8, enb._console.progress.segmented_bar(10, [0.001, 0.001], ["a", "b", "c"]))
        self.assertEqual("[c]─[/c]" * 4, enb._console.progress.segmented_bar(4, [0, 0], ["a", "b", "c"]))

    def test_format_bytes(self):
        self.assertEqual(["512B", "1.5K", "22G", "3.5T"], [enb._console.progress.format_bytes(n) for n in (
            512, 1536, 22 * 2 ** 30, 3.5 * 2 ** 40)])

    def test_readings_are_cached(self):
        from unittest import mock
        enb._console.reporting._Readings.usage.update(time=0.0, value=None)
        with mock.patch("psutil.virtual_memory", return_value=mock.Mock(total=10, available=4)) as memory, \
                mock.patch("psutil.swap_memory", return_value=mock.Mock(total=20, used=1)):
            first = enb._console.reporting.system_usage(now=100.0)
            self.assertEqual((10, 6, 20, 1), (first["ram_total"], first["ram_used"], first["swap_total"],
                                              first["swap_used"]))
            enb._console.reporting.system_usage(now=100.5)
            self.assertEqual(1, memory.call_count)
            enb._console.reporting.system_usage(now=101.5)
            self.assertEqual(2, memory.call_count)
        enb._console.reporting._Readings.usage.update(time=0.0, value=None)


class TestNodeBlocks(unittest.TestCase):
    """The rows of the remote nodes of a ray cluster."""

    @staticmethod
    def usage(ram, swap, disk):
        total = 100 * 2 ** 30
        return dict(ram_total=total, ram_used=ram * total // 100, swap_total=total, swap_used=swap * total // 100,
                    disk_total=total, disk_used=disk * total // 100, disk_free=total - disk * total // 100)

    def tracker(self, nodes=True):
        tracker = new_box(10, info=True)
        if nodes:
            tracker.progress.nodes = [
                dict(name="host-a", ip="10.0.0.1", hostname="host-a", head=True, cpus=0, running=0, cpu=0.02,
                     usage=self.usage(20, 1, 90)),
                dict(name="node-c", ip="10.0.0.2", hostname="host-c", head=False, cpus=8, running=5, cpu=0.5,
                     usage=self.usage(55, 0, 20)),
                dict(name="host-b", ip="10.0.0.3", hostname="host-b", head=False, cpus=12, running=12, cpu=None,
                     usage=None)]
        return tracker

    def lines(self, tracker, width=120):
        return [plain(line) for line in enb._console.progress._NodeBlocks(tracker).lines(width)]

    def test_one_line_per_remote_node_with_all_its_bars_and_none_without_remote_nodes(self):
        tracker = self.tracker()
        lines = self.lines(tracker)
        self.assertEqual(2, len(lines))
        self.assertTrue(all(len(line) == 120 for line in lines), [len(line) for line in lines])
        for label in (" Jobs:5/8 ", " CPU: 50% ", " RAM:55% ", " Swap:  0% ", " Disk: 20% "):
            self.assertIn(label, lines[0])
        # the name of the host comes first, then the jobs bar
        name_width = tracker.host_columns(118).name_width
        self.assertLess(name_width, enb._console.progress.HOST_NAME_WIDTH)
        start = 2 + name_width + 1
        self.assertEqual("  " + "node-c".rjust(name_width) + " ", lines[0][:start])
        self.assertIn(" Jobs:5/8 ", lines[0][start:start + tracker.jobs_bar_width()])
        self.assertIn("host-b", lines[1])
        self.assertIn("12/12", lines[1])
        self.assertIn(" CPU:   - ", lines[1])  # not known yet
        self.assertIn(" RAM:- ", lines[1])
        tracker.progress.nodes = tracker.progress.nodes[:1]  # only the head
        self.assertEqual([], self.lines(tracker))
        self.assertEqual([], self.lines(self.tracker(nodes=False)))

    def test_the_head_row_shows_the_jobs_and_cpus_of_the_head(self):
        tracker = self.tracker()
        model = tracker.progress
        model.max_jobs, model.running_jobs = 20, 13
        column = enb._console.progress._JobsProgressColumn(tracker)
        row = plain(column.get_render_str(120))
        self.assertTrue(row.startswith("host-a".rjust(tracker.host_columns(120).name_width) + " "), row)
        self.assertNotIn("RAM (x", row)  # the RAM scale is only shown without a cluster
        self.assertIn(" Jobs:0/0 ", row)  # the head has no CPUs: no 13/20 of the cluster
        model.nodes[0].update(cpus=4, running=3)
        self.assertIn(" Jobs:3/4 ", plain(column.get_render_str(120)))
        model.nodes = []
        row = plain(column.get_render_str(120))
        self.assertIn("RAM (x1):", row)
        self.assertNotIn("host-a", row)
        self.assertIn(" Jobs:13/20 ", row)

    def test_the_rows_are_part_of_the_panel_at_the_info_level(self):
        tracker = self.tracker()
        console = rich.console.Console(width=120, color_system=None, force_terminal=False, record=True,
                                       file=__import__("io").StringIO())
        console.print(tracker.panel)
        text = console.export_text()
        self.assertEqual(1, text.count("node-c "))
        self.assertEqual(1, text.count("host-a "))
        self.assertNotIn("head ", text)
        self.assertEqual(0, text.count("MScale"))

    def test_with_several_hosts_their_lines_are_shown_from_the_verbose_level(self):
        def text_of(tracker):
            console = rich.console.Console(width=120, color_system=None, force_terminal=False, record=True,
                                           file=__import__("io").StringIO())
            console.print(tracker.panel)
            return console.export_text()

        tracker = new_box(10, info=False)
        self.assertNotIn(" Jobs: ", text_of(tracker))
        tracker.progress.nodes = self.tracker().progress.nodes
        text = text_of(tracker)
        for name in ("host-a ", "node-c ", "host-b "):
            self.assertEqual(1, text.count(name), text)


class TestSummary(unittest.TestCase):
    """The use of each host over the whole computation, shown when the box is done."""

    @staticmethod
    def usage(ram, swap):
        return dict(ram_total=100, ram_used=ram, swap_total=200, swap_used=swap, disk_total=10, disk_used=1,
                    disk_free=9)

    def run_box(self, steps, nodes=None):
        """Run a box through `steps` (seconds, running jobs, cpu, ram, swap); return it and its final lines."""
        from unittest import mock
        clock = [1000.0]
        reading = dict(cpu=None, usage=self.usage(0, 0))
        with mock.patch.object(enb._console.reporting.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(enb._console.reporting, "cpu_usage", side_effect=lambda *a, **k: reading["cpu"]), \
                mock.patch.object(enb._console.reporting, "system_usage", side_effect=lambda *a, **k: reading["usage"]), \
                mock.patch.object(enb._console.reporting.socket, "gethostname", return_value="host-a"):
            tracker = new_box(100, info=True)
            model = tracker.progress
            model.max_jobs = 24
            model.reporters = []
            model.watch_summary()
            for seconds, jobs, cpu, ram, swap in steps:
                model.update_running_jobs(jobs)
                clock[0] += seconds
                reading.update(cpu=cpu, usage=self.usage(ram, swap))
                if nodes:
                    model.nodes = nodes(jobs, cpu, self.usage(ram, swap))
                model.sample_summary()
            model.update_running_jobs(0)
            model.__exit__(None, None, None)
            summary = model.summary
            self.assertEqual(summary, model.snapshot().summary)
            lines = [plain(enb._console.progress._JobsProgressColumn(tracker).get_render_str(130))] \
                + [plain(line) for line in enb._console.progress._NodeBlocks(tracker).lines(130)]
            self.assertEqual(summary, model.summary)  # nothing is added once stopped
        return summary, lines

    def test_the_done_box_has_average_jobs_and_cpu_and_peak_ram(self):
        summary, lines = self.run_box([(10, 24, 1.0, 40, 0), (30, 20, 0.5, 94, 12), (10, 4, 0.25, 20, 2)])
        self.assertEqual(1, len(summary))
        entry = summary[0]
        self.assertEqual("host-a", entry["name"])
        self.assertAlmostEqual((10 * 24 + 30 * 20 + 10 * 4) / 50, entry["jobs"])
        self.assertAlmostEqual((10 * 1.0 + 30 * 0.5 + 10 * 0.25) / 50, entry["cpu"])
        self.assertEqual((94, 100, 12, 200),
                         (entry["ram_peak"], entry["ram_total"], entry["swap_peak"], entry["swap_total"]))
        self.assertEqual(1, len(lines))
        for text in (" Avg. Jobs:18/24 ", " Avg. CPU: 55% ", " Peak RAM:94% "):
            self.assertIn(text, lines[0])
        self.assertNotIn("Disk", lines[0])
        self.assertNotIn("Swap", lines[0])
        self.assertNotIn("swap", lines[0])
        self.assertNotIn("host-a", lines[0])  # the only host
        self.assertEqual(130, len(lines[0]))

    def test_each_host_of_a_cluster_has_its_line_starting_with_its_name(self):
        def nodes(jobs, cpu, usage):
            return [dict(name="host-a", head=True, cpus=24, running=jobs, cpu=cpu, usage=usage),
                    dict(name="node-c", head=False, cpus=12, running=jobs // 2, cpu=cpu / 2, usage=self.usage(50, 20))]

        summary, lines = self.run_box([(10, 24, 1.0, 40, 0), (10, 12, 0.5, 80, 4)], nodes=nodes)
        self.assertEqual(["host-a", "node-c"], [entry["name"] for entry in summary])
        self.assertAlmostEqual(18, summary[0]["jobs"])
        self.assertAlmostEqual(9, summary[1]["jobs"])
        self.assertEqual(12, summary[1]["cpus"])
        self.assertEqual((50, 20), (summary[1]["ram_peak"], summary[1]["swap_peak"]))
        self.assertEqual(2, len(lines))
        self.assertTrue(lines[0].lstrip().startswith("host-a "), lines[0])
        self.assertTrue(lines[1].lstrip().startswith("node-c "), lines[1])
        self.assertIn(" Avg. Jobs:18/24 ", lines[0])
        self.assertIn(" Avg. Jobs:9/12 ", lines[1])
        self.assertNotIn("swap", lines[1])

    def test_a_box_done_at_once_has_no_cpu_figure(self):
        summary, lines = self.run_box([(0.1, 0, 0.0, 30, 0)])
        self.assertIsNone(summary[0]["cpu"])
        self.assertEqual(30, summary[0]["ram_peak"])
        self.assertIn(" Avg. CPU:   - ", lines[0])

    def test_there_is_no_summary_unless_watched(self):
        model = enb._console.reporting.TableProgress(enb.tables.Table(index="i"), row_count=3, chunk_size=None)
        model.update_running_jobs(2)
        model.__exit__(None, None, None)
        self.assertEqual([], model.summary)


class TestRowsByNode(unittest.TestCase):
    """The rows that each node of a cluster computed, with stand-in node data (no ray)."""

    NODES = {"id-a": (True, "host-a"), "id-b": (False, "node-b"), "id-c": (False, "node-c")}

    def box(self, nodes_read=("host-a", "node-b", "node-c"), rows=400):
        from unittest import mock
        patches = [
            mock.patch.object(enb.parallel._ray, "is_ray_enabled", return_value=True),
            mock.patch.object(enb.parallel._ray, "identify_node", side_effect=lambda i, ip, h: self.NODES[i]),
            mock.patch.object(enb.parallel._ray, "cluster_cpu_count", return_value=12),
            mock.patch.object(enb._console.reporting.socket, "gethostname", return_value="host-a")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        tracker = new_box(rows, info=True)
        model = tracker.progress
        model.reporters = []
        model.watch_summary()
        model.start_counting_rows()
        model.nodes = [dict(name=name, node_id=node_id, ip="10.0.0.1", hostname=name, head=head, cpus=4, running=4,
                            cpu=0.5, usage=None)
                       for node_id, (head, name) in self.NODES.items() if name in nodes_read]
        for node_id, count, seconds in (("id-a", 100, 1.0), ("id-b", 250, 0.5), ("id-c", 50, 75.0)):
            for _ in range(count):
                model.add_computed_row((node_id, "10.0.0.1", "x"), seconds)
        model.add_computed_row(("id-c", "10.0.0.1", "x"), 0.001, failed=True)
        return tracker

    @staticmethod
    def lines(tracker, width):
        head = plain(enb._console.progress._JobsProgressColumn(tracker).get_render_str(width))
        return head.split("\n") + [plain(line) for line in enb._console.progress._NodeBlocks(tracker).lines(width)]

    @staticmethod
    def panel_lines(tracker, width):
        """The lines of the hosts as printed in the box, without its border, for a console `width` characters wide."""
        console = rich.console.Console(width=width, color_system=None, force_terminal=False, record=True,
                                       file=__import__("io").StringIO())
        tracker.console = console
        console.print(tracker.panel)
        return [line[2:-2] for line in console.export_text().splitlines()[1:-1] if "Jobs" in line]

    def test_the_live_line_of_each_node_has_its_count_next_to_its_name(self):
        tracker = self.box()
        for width in (140, 76, 56):
            with self.subTest(width=width):
                lines = self.panel_lines(tracker, width)
                self.assertEqual(3, len(lines), lines)
                for line, name, count in zip(lines, ("host-a", "node-b", "node-c"), ("100", "250", "50")):
                    self.assertRegex(line, rf"^ *{name} +{count} +( *\S+ rows/s +(\S+ +)?)?[━─]")
                    self.assertNotIn("Rows", line)
                    self.assertEqual(width - 4, len(line), line)
                # names, counts (aligned to the right) and bars are in columns
                self.assertEqual(1, len({line.index("Jobs") for line in lines}), lines)
                self.assertEqual(1, len({line.index(count) + len(count)
                                         for line, count in zip(lines, ("100 ", "250 ", "50 "))}), lines)
        self.assertIn("Disk", self.panel_lines(tracker, 140)[1])
        self.assertNotIn("Disk", self.panel_lines(tracker, 56)[1])

    def test_with_a_single_host_or_uncounted_rows_there_is_no_count(self):
        tracker = self.box()
        tracker.progress.counts_rows = False
        self.assertEqual(0, tracker.host_columns(120).figure_width)
        self.assertRegex(self.lines(tracker, 120)[1], r"^ *node-b [━─]")
        tracker = self.box(nodes_read=("host-a",))
        self.assertEqual([], tracker.host_rows_figures())

    def test_the_summary_has_the_rows_and_share_of_each_node_next_to_its_name(self):
        tracker = self.box()
        tracker.progress.__exit__(None, None, None)
        summary = tracker.progress.summary
        self.assertEqual([("host-a", 100, 0, 1.0), ("node-b", 250, 0, 0.5), ("node-c", 50, 1, 75.0)],
                         [(e["name"], e["rows"], e["failed_rows"], e["row_seconds"]) for e in summary])
        self.assertEqual(summary, tracker.progress.snapshot().summary)
        lines = self.panel_lines(tracker, 150)
        self.assertEqual(3, len(lines), lines)
        self.assertRegex(lines[0], r"^ *host-a 100 \(25%\) +( *\S+ rows/s +)?[━─]")
        self.assertRegex(lines[1], r"^ *node-b 250 \(62%\) +( *\S+ rows/s +)?[━─]")
        self.assertRegex(lines[2], r"^ +node-c +50 \(12%\) \| 1 failed ( *\S+ rows/s +)?[━─]")
        self.assertTrue(all("Avg. Jobs" in line and "Peak RAM" in line and "Rows" not in line for line in lines), lines)
        self.assertEqual(1, len({line.index("Avg. Jobs") for line in lines}), lines)
        # in a narrower box the share is left out, so that all the bars fit
        lines = self.panel_lines(tracker, 72)
        self.assertNotIn("%)", "".join(lines))
        for line in lines:
            self.assertRegex(line, r"Avg\. Jobs:.*50% .* - ")
        # narrower boxes keep one line per host, with its bars in columns
        lines = self.panel_lines(tracker, 54)
        self.assertEqual(3, len(lines), lines)
        self.assertRegex(lines[1], r"^ *node-b 250 ")
        self.assertIn("50 | 1 failed", lines[2])
        self.assertEqual(1, len({line.index("Avg. Jobs") for line in lines}), lines)

    def test_a_node_whose_use_was_never_read_still_has_its_line(self):
        tracker = self.box(nodes_read=())
        tracker.progress.__exit__(None, None, None)
        summary = tracker.progress.summary
        self.assertEqual(["host-a", "node-b", "node-c"], [e["name"] for e in summary])
        self.assertEqual([None] * 3, [e["jobs"] for e in summary])
        lines = self.lines(tracker, 150)
        self.assertIn(" Avg. Jobs:- ", lines[1])
        self.assertRegex(lines[1], r"node-b +250 \(62%\) ")

    def test_the_note_of_a_missing_node_starts_after_its_name_and_count(self):
        tracker = self.box()
        tracker.progress.nodes[1].update(state="down", cpus=0, since=None, error="No route to host")
        lines = self.lines(tracker, 120)
        self.assertRegex(lines[1], r"^ *node-b +250 down: No route to host$")
        self.assertEqual(lines[2].index("━"), lines[1].index("down"), lines)
        self.assertNotIn("rows", lines[1])

    def test_short_times(self):
        expected = {0.0004: "0.4ms", 0.0085: "8.5ms", 0.085: "85ms", 1.24: "1.2s", 45.2: "45s", 59.7: "1m00s",
                    185: "3m05s", 7800: "2h10m", 86399: "23h59m", 86400: "1d00h", 93600: "1d02h",
                    4 * 86400 + 3 * 3600 + 1800: "4d03h"}
        self.assertEqual(expected, {s: enb._console.progress.format_duration(s) for s in expected})


class TestJobsBarWhileRowsWait(unittest.TestCase):
    """The jobs bars count the rows that compute, not those that wait for memory, as rows start and finish."""

    def patch(self, *args, **kwargs):
        from unittest import mock
        patcher = mock.patch.object(*args, **kwargs)
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def setUp(self):
        self.patch(enb.parallel._ray, "is_ray_enabled", return_value=True)
        self.patch(enb.parallel._ray, "cluster_cpu_count", return_value=8)
        previous = enb.tables._ram_budget.tuning.ram_gate
        enb.tables._ram_budget.tuning.ram_gate = True
        self.addCleanup(setattr, enb.tables._ram_budget.tuning, "ram_gate", previous)
        self.tracker = new_box(100, info=True)
        self.model = self.tracker.progress
        self.model.reporters = []

    def head_line(self):
        return plain(enb._console.progress._JobsProgressColumn(self.tracker).get_render_str(130))

    def test_one_computer(self):
        waiting = self.patch(enb.tables._ram_gate, "waiting_count", return_value=0)
        # (rows not finished, waiting ones) -> jobs shown
        for pending, waiting_rows, jobs in ((100, 6, 2), (100, 3, 5), (99, 0, 8), (5, 2, 3), (2, 0, 2), (0, 0, 0)):
            waiting.return_value = waiting_rows
            self.model.update_running_jobs(pending)
            line = self.head_line()
            self.assertIn(f" Jobs:{jobs}/8 ", line)
            self.assertNotIn("waiting", line)
            self.assertIn(" CPU:", line)

    def test_cluster(self):
        def nodes(head, node):
            return [dict(name=name, node_id=name, ip="192.0.2.1", hostname=name, head=is_head, cpus=4, cpu=0.5,
                         usage=None, running=running, waiting=waiting)
                    for name, is_head, (running, waiting) in (("host-a", True, head), ("node-b", False, node))]

        # (running as ray sees it, waiting) of the head and of the node -> jobs shown
        for head, node, head_jobs, node_jobs in (((4, 3), (4, 0), 1, 4), ((4, 1), (4, 4), 3, 0),
                                                 ((3, 0), (2, 1), 3, 1), ((0, 0), (0, 0), 0, 0)):
            self.model.update_nodes(nodes(head, node))
            head_line = self.head_line()
            node_line, = [plain(line) for line in enb._console.progress._NodeBlocks(self.tracker).lines(130)]
            self.assertIn(f" Jobs:{head_jobs}/4 ", head_line)
            self.assertIn(f" Jobs:{node_jobs}/4 ", node_line)
            for line in (head_line, node_line):
                self.assertNotIn("waiting", line)
                self.assertIn(" CPU: 50% ", line)


class TestNodesThread(unittest.TestCase):
    SNAPSHOT = [dict(name="hw", ip="10.0.0.1", hostname="hw", head=True, cpus=0, running=0),
                dict(name="node-c", ip="10.0.0.2", hostname="s", head=False, cpus=8, running=5)]

    def tracker(self):
        return new_box(10, info=True).progress

    def test_poll_merges_the_nodes_and_what_they_report(self):
        from unittest import mock
        thread = enb._console.reporting._NodesThread(self.tracker())
        usage = dict(ram_total=10, ram_used=5, swap_total=0, swap_used=0, disk_total=10, disk_used=1, disk_free=9)
        snapshot = [dict(node) for node in self.SNAPSHOT]
        with mock.patch.object(enb.parallel._ray, "nodes_snapshot", return_value=snapshot), \
                mock.patch.object(enb._console.reporting, "cpu_usage", return_value=0.1), \
                mock.patch.object(enb._console.reporting, "system_usage", return_value=usage), \
                mock.patch.object(thread, "remote_stats", return_value={"10.0.0.2": dict(cpu=0.7, usage=usage)}) as remote:
            nodes = thread.poll()
        self.assertEqual([self.SNAPSHOT[1]["ip"]], [node["ip"] for node in remote.call_args[0][0]])
        self.assertEqual(["hw", "node-c"], [node["name"] for node in nodes])
        self.assertEqual([0.1, 0.7], [node["cpu"] for node in nodes])
        self.assertEqual(usage, nodes[1]["usage"])
        # a node that did not answer in time
        with mock.patch.object(enb.parallel._ray, "nodes_snapshot", return_value=[dict(n) for n in self.SNAPSHOT]), \
                mock.patch.object(thread, "remote_stats", return_value={}):
            nodes = thread.poll()
        self.assertIsNone(nodes[1]["cpu"])
        self.assertIsNone(nodes[1]["usage"])

    def test_no_remote_nodes_or_no_ray_means_no_nodes(self):
        from unittest import mock
        thread = enb._console.reporting._NodesThread(self.tracker())
        for snapshot in (None, [], [dict(self.SNAPSHOT[0])]):
            with mock.patch.object(enb.parallel._ray, "nodes_snapshot", return_value=snapshot):
                self.assertEqual([], thread.poll())
        self.assertIsNone(enb.parallel._ray.nodes_snapshot())  # ray is not started here

    def test_the_thread_sets_the_nodes_of_the_tracker_and_does_not_keep_it_alive(self):
        import gc
        import weakref
        from unittest import mock

        class Holder:
            nodes = []

            def update_nodes(self, nodes):
                self.nodes = nodes

        holder = Holder()
        thread = enb._console.reporting._NodesThread(holder)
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

    def test_the_thread_stops_with_the_computation(self):
        model = self.tracker()
        thread = enb._console.reporting._NodesThread(model)
        model._nodes_thread = thread
        thread.start()
        with model:
            pass
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_node_sample_reports_the_cpu_and_the_usage(self):
        sample = enb._console.reporting.node_sample()
        self.assertEqual({"cpu", "usage", "waiting", "live"}, set(sample))
        self.assertIn("ram_total", sample["usage"])


class TestActiveWorkerCount(unittest.TestCase):
    def test_the_count_of_running_workers_in_the_machine_row_is_bold(self):
        reporter = new_box(2)
        reporter.progress.max_jobs, reporter.progress.running_jobs = 4, 3
        markup = enb._console.progress.machine_nodes(reporter)[0]["bars"](100)
        self.assertRegex(markup, r"\[bold #3fb950\] ?3\[/\]/")


class TestRamPlusSwap(unittest.TestCase):
    def test_a_plus_joins_the_ram_and_the_swap_bars_of_a_machine_row(self):
        reporter = new_box(2)
        reporter.progress.max_jobs, reporter.progress.running_jobs = 4, 1
        line = plain(enb._console.progress.machine_nodes(reporter)[0]["bars"](110))
        self.assertRegex(line, r"[%|]+ *┈*[━─┈|]*\+")
        self.assertEqual(1, line.count("+"), line)
        self.assertNotIn("+", plain(enb._console.progress.machine_nodes(reporter)[0]["header"](110)))


class TestCohortsOfTheMachines(unittest.TestCase):
    NODES = [dict(name="head", ip="10.0.0.1", head=True, cpus=4, running=0, datasets=".*"),
             dict(name="node-b", ip="10.0.0.2", head=False, cpus=4, running=0, datasets="cohort:scenes|masks"),
             dict(name="node-c", ip="10.0.0.3", head=False, cpus=4, running=0, datasets="lowres=^raw/low"),
             dict(name="node-d", ip="10.0.0.4", head=False, cpus=4, running=0, datasets="^raw/(a|b)")]

    def test_the_lines_of_the_machines_have_what_each_one_runs_only_if_it_differs(self):
        tracker = new_box(10, info=True)
        tracker.progress.nodes = [dict(node) for node in self.NODES]
        columns = tracker.host_columns(100)
        self.assertEqual({"head": "all", "node-b": "scenes,masks", "node-c": "lowres", "node-d": "custom"}, columns.cohorts)
        self.assertEqual(len("scenes,masks"), columns.cohort_width)
        self.assertIn("scenes,masks", plain(enb._console.progress.host_prefix(tracker, columns, "node-b")))
        self.assertNotIn("^raw", plain(enb._console.progress.host_prefix(tracker, columns, "node-d")))  # never the expression
        narrow = tracker.host_columns(60)  # the room that the cohorts take is not left to the bars and the plot
        self.assertGreater(columns.width, columns.name_width + columns.cohort_width)
        self.assertLessEqual(narrow.name_width, columns.name_width)
        tracker.progress.nodes = [dict(node, datasets=".*") for node in self.NODES]
        self.assertEqual({}, tracker.host_cohorts())
        self.assertEqual(0, tracker.host_columns(100).cohort_width)

    def test_a_filter_can_have_a_name_that_is_all_that_is_shown(self):
        ray = enb.parallel._ray
        self.assertEqual("lowres", ray.filter_name("lowres=^raw/low"))
        self.assertIsNone(ray.filter_name("^raw/low"))
        self.assertEqual("^raw/low", ray.filter_regex("lowres=^raw/low"))
        self.assertEqual("lowres", ray.filter_label("lowres=^raw/low"))
        self.assertEqual("custom", ray.filter_label("^raw/low"))
        self.assertEqual("scenes,masks", ray.filter_label("cohort:scenes|masks"))
        self.assertEqual("all", ray.filter_label(""))
        self.assertTrue(ray.path_matches("raw/low/1.raw", "lowres=^raw/low"))
        self.assertFalse(ray.path_matches("raw/high/1.raw", "lowres=^raw/low"))
        with self.assertRaises(ValueError):
            ray.normalized_pattern("lowres=([")


class TestCohortNamesAsBars(unittest.TestCase):
    """The names of the cohorts of a machine are a bar of the fraction of the rows of those cohorts that is done."""
    NODES = [dict(name="head", ip="10.0.0.1", head=True, cpus=4, running=0, datasets=".*"),
             dict(name="node-b", ip="10.0.0.2", head=False, cpus=4, running=0, datasets="lowres=^raw/low"),
             dict(name="node-c", ip="10.0.0.3", head=False, cpus=4, running=0, datasets="highres=^raw/high")]
    LOW, HIGH = "/data/raw/low/", "/data/raw/high/"

    def progress(self):
        tracker = new_box(10, info=True)
        tracker.progress.nodes = [dict(node) for node in self.NODES]
        with unittest.mock.patch.object(enb.parallel._ray, "dataset_relative_path", lambda path: path[len("/data/"):]):
            tracker.progress.set_cohort_rows([self.LOW + f"{i}.raw" for i in range(4)] + [self.HIGH + "a.raw"])
            tracker.progress.add_cohort_done([self.LOW + "0.raw", self.LOW + "1.raw", self.HIGH + "a.raw"])
            self.fractions = {node["name"]: tracker.progress.cohort_fraction(node["datasets"]) for node in self.NODES}
        return tracker

    def test_the_fraction_is_that_of_the_rows_of_the_dataset_entries_that_the_machine_runs(self):
        self.progress()
        self.assertEqual({"head": 3 / 5, "node-b": 0.5, "node-c": 1.0}, self.fractions)

    def test_a_table_without_those_rows_or_a_filter_that_matches_none_has_no_fraction(self):
        tracker = new_box(10)
        self.assertIsNone(tracker.progress.cohort_fraction(".*"))
        tracker.progress.set_cohort_rows(["/data/raw/low/0.raw"])
        with unittest.mock.patch.object(enb.parallel._ray, "dataset_relative_path", lambda path: path[len("/data/"):]):
            self.assertIsNone(tracker.progress.cohort_fraction("^raw/none"))

    def test_the_part_of_the_name_that_is_done_has_the_style_of_the_cohorts_and_the_rest_a_dim_one(self):
        progress = enb._console.progress
        bar = progress.cohort_bar("lowres", 0.5, 8)
        self.assertEqual(f"[{progress.COHORT_STYLE}]low[/{progress.COHORT_STYLE}]"
                         f"[{progress.COHORT_PENDING_STYLE}]res[/{progress.COHORT_PENDING_STYLE}]  ", bar)
        self.assertEqual("lowres  ", plain(bar))
        self.assertEqual(f"[{progress.COHORT_STYLE}]lowres[/{progress.COHORT_STYLE}]  ", progress.cohort_bar("lowres", None, 8))
        self.assertEqual(f"[{progress.COHORT_STYLE}]lowres[/{progress.COHORT_STYLE}]", progress.cohort_bar("lowres", 1.0, 6))
        # not complete until it is: 99 % is not all the name
        self.assertEqual(f"[{progress.COHORT_STYLE}]lowre[/{progress.COHORT_STYLE}]"
                         f"[{progress.COHORT_PENDING_STYLE}]s[/{progress.COHORT_PENDING_STYLE}]", progress.cohort_bar("lowres", 0.99, 6))
        self.assertEqual(f"[{progress.COHORT_PENDING_STYLE}]lowres[/{progress.COHORT_PENDING_STYLE}]", progress.cohort_bar("lowres", 0.0, 6))

    def test_the_line_of_a_machine_shows_its_name_as_a_bar(self):
        tracker = self.progress()
        columns = tracker.host_columns(100)
        with unittest.mock.patch.object(enb.parallel._ray, "dataset_relative_path", lambda path: path[len("/data/"):]):
            columns = tracker.host_columns(100)
        self.assertEqual(0.5, columns.fractions["node-b"])
        markup = enb._console.progress.host_prefix(tracker, columns, "node-b")
        self.assertIn(f"[{enb._console.progress.COHORT_STYLE}]low[/", markup)
        self.assertIn(f"[{enb._console.progress.COHORT_PENDING_STYLE}]res[/", markup)

    def test_the_rows_that_finish_and_the_stored_ones_are_counted_by_their_dataset_entry(self):
        import pandas as pd  # pylint: disable=import-outside-toplevel
        from enb.tables._chunks import _NodeRowCounter  # pylint: disable=import-outside-toplevel
        progress = new_box(10).progress
        counter = _NodeRowCounter(progress, {"loc-a": "/data/raw/low/a.raw", "loc-b": "/data/raw/low/b.raw"}, "index")
        done = pd.Series({"index": "loc-a"})
        failed = ValueError("row")
        with unittest.mock.patch("enb.tables._failures.collect", lambda futures: [done, failed]):
            counter.add(["future-a", "future-b"])
        self.assertEqual({"/data/raw/low/a.raw": 1}, dict(progress.cohort_done))  # a row that raised is not done


class TestTableBox(unittest.TestCase):
    @staticmethod
    def table_with(dataset):
        model = enb._console.reporting.TableProgress(enb.tables.Table(index="i"), row_count=10, chunk_size=None)
        model.table.dataset = dataset
        return enb._console.progress.ConsoleReporter(model)

    def test_the_cohorts_are_under_the_description_after_a_blank_row_and_the_hosts_right_under_them(self):
        import io  # pylint: disable=import-outside-toplevel
        from unittest import mock
        tracker = self.table_with(object())
        tracker.embedded_width, tracker.embedded_description = 100, "Measure each codec"
        with mock.patch.object(enb._console.boxes, "table_cohort_totals", return_value={"scenes": (2, 3000)}):
            console = rich.console.Console(width=100, file=io.StringIO(), force_terminal=False)
            console.print(tracker.panel)
        lines = console.file.getvalue().splitlines()
        self.assertTrue(lines[1].startswith("│ Measure each codec"), lines)
        self.assertEqual("", lines[2].strip("│ "))  # a row of space between the description and the fields or the cohorts
        cohorts = next(position for position, line in enumerate(lines) if line.startswith("│ Dataset"))
        self.assertRegex(lines[cohorts], r"^│ Dataset [─━]+ scenes \(2 sampl · 3(\.0)? kB\) [─━]+ +│$")  # the bar of its only cohort
        self.assertEqual("", lines[cohorts - 1].strip("│ "))  # a row of space before them (after the custom fields, if any)
        self.assertNotEqual("", lines[cohorts + 1].strip("│ "))  # the speed and the hosts come right under them
        self.assertNotIn("Progress", "\n".join(lines))  # the rows bar is in the row of the checklist, not in the box
        self.assertIn("Progress: 00/10 rows (0%)", tracker.progress_cell(100).plain)

    def test_the_title_has_the_file_and_line_between_brackets_only_with_the_information_level(self):
        plain_title = new_box(10, info=False).panel.title
        self.assertNotIn("test_progress", plain_title)
        with_info = new_box(10, info=True).panel.title
        self.assertRegex(with_info, r"Table.*\\\[test_progress\.py:\d+\]")  # escaped: it is markup
        self.assertNotIn("<", with_info)
        self.assertNotIn("dataset", plain_title)


class TestColumnLabelsOverTheirFigures(unittest.TestCase):
    def test_each_label_is_centered_over_the_figure_of_its_bar_and_workers_over_the_count_and_blocks(self):
        import re  # pylint: disable=import-outside-toplevel
        reporter = new_box(10)
        for used in (5, 30, 100):
            reporter.progress.nodes = [dict(name="h", head=True, cpus=4, running=1, total_cpus=4, usage=dict(
                cpu=used / 100, ram_used=used, ram_total=100, swap_used=used, swap_total=100, disk_used=used,
                disk_total=100, io_busy=used / 100))]
            node = enb._console.progress.machine_nodes(reporter)[0]
            for width in (50, 51, 60, 61, 77):
                header, bars = plain(node["header"](width)), plain(node["bars"](width))
                center = lambda match: (match.start() + match.end()) / 2
                labels = [center(match) for match in re.finditer(r"CPU|RAM|Swap|IO|Space", header)]
                figures = [center(match) for match in re.finditer(r"\d+%", bars)]
                for label, figure in zip(labels[-len(figures):], figures):
                    self.assertLessEqual(abs(label - figure), 1.0, (used, width, header, bars))
                blocks = re.search(r"\d+/ *\d+/ *\d+ +■+", bars)
                workers = header.index("Workers") + len("Workers") / 2
                self.assertLessEqual(abs(workers - (blocks.start() + blocks.end()) / 2), 3.0, (header, bars))


class TestSpeedPlotAxis(unittest.TestCase):
    def test_the_bottom_line_of_the_plot_is_all_its_width_even_without_data(self):
        tracker = new_box(10)
        width = enb._console.progress.SPEED_TEXT_WIDTH + 1 + 30 + enb._console.progress.SPEED_SCALE_SLOT
        for history in ([], [1.0, 2.0, 3.0]):
            markup = enb._console.progress.speed_cell(tracker, 2.0, history, 3.0, width)
            underlined = re.search(r"\[[^\]]* underline\](.*?)\[/\]", markup).group(1)
            self.assertEqual(30, len(underlined), markup)  # all of the plot, data or not


class TestCohortBars(unittest.TestCase):
    def markup(self, totals, rows=None, width=100, done=None):
        tracker = TestTableBox.table_with(object())
        progress = tracker.progress
        progress.cohort_names = {f"/d/{name}/{i}": name for name in totals for i in range(3)}
        progress.cohort_rows = collections.Counter({entry: 1 for entry in progress.cohort_names})
        progress.cohort_done = collections.Counter(dict.fromkeys(
            [entry for entry, name in progress.cohort_names.items() if name in (done or ())], 1))
        with mock.patch.object(enb._console.boxes, "table_cohort_totals", return_value=totals):
            return tracker.cohort_markup(width)

    def test_each_cohort_is_a_bar_as_wide_as_its_samples_weigh_and_not_narrower_than_its_name(self):
        text = plain(self.markup({"scenes": (300, 3e9), "masks": (100, 1e8), "tiny": (1, 10)}, width=100))
        self.assertTrue(text.startswith("Datasets "), text)  # more than one cohort
        self.assertEqual(100, len(text))
        starts = [text.index(name) for name in ("scenes", "masks", "tiny")]
        self.assertEqual(sorted(starts), starts, text)
        widths = [starts[1] - starts[0], starts[2] - starts[1], 100 - starts[2]]
        self.assertGreater(widths[0], widths[1])  # the cohort with more samples is wider
        self.assertGreater(widths[1], widths[2])
        self.assertGreaterEqual(100 - starts[2], len("tiny") - 1)  # the least keeps at least its name

    def test_a_cohort_fills_when_its_rows_are_done(self):
        tracker_style = enb._console.progress.ConsoleReporter.style_bar_complete
        done = self.markup({"a": (3, 30), "b": (3, 30)}, done=("a",))
        pending = self.markup({"a": (3, 30), "b": (3, 30)})
        self.assertGreater(done.count(f"[{tracker_style}]"), pending.count(f"[{tracker_style}]"))

    def test_it_falls_back_to_the_names_when_nothing_fits(self):
        text = plain(self.markup({"alpha": (1, 1), "beta": (1, 1)}, width=14))
        self.assertEqual("Datasets alpha beta", text)


class TestIoBar(unittest.TestCase):
    def test_the_io_bar_comes_before_the_space_and_the_disk_column_is_called_space(self):
        reporter = new_box(10)
        reporter.progress.nodes = [dict(name="h", head=True, cpus=4, running=1, total_cpus=4, usage=dict(
            cpu=0.3, ram_used=5, ram_total=100, swap_used=0, swap_total=100, disk_used=62, disk_total=100,
            io_busy=0.87))]
        node = enb._console.progress.machine_nodes(reporter)[0]
        header, bars = plain(node["header"](120)), plain(node["bars"](120))
        self.assertLess(header.index("Swap"), header.index("IO"))
        self.assertLess(header.index("IO"), header.index("Space"))
        self.assertNotIn("Disk", header)
        self.assertIn("87%", bars)
        self.assertIn("62%", bars)
        self.assertLess(bars.index("87%"), bars.index("62%"))

    def test_the_io_bar_is_dropped_before_the_cpu_and_the_ram_in_narrow_lines(self):
        _, keys, _ = enb._console.progress.machine_columns(60, 6, 12)
        self.assertNotIn("disk", keys)
        self.assertIn("cpu", keys)
        self.assertIn("ram", keys)
        self.assertEqual(["cpu", "ram", "swap", "io", "disk"], enb._console.progress.machine_columns(200, 6, 12)[1])

    def test_the_busy_time_of_the_disks_is_the_fraction_of_the_time_that_the_busiest_had_io(self):
        counter = lambda busy: types.SimpleNamespace(busy_time=busy)
        readings = [{"sda": counter(1000), "loop0": counter(0)}, {"sda": counter(1600), "sdb": counter(0), "loop0": counter(999)}]
        saved = dict(enb._console.reporting._Readings.io)
        self.addCleanup(lambda: enb._console.reporting._Readings.io.update(saved))
        enb._console.reporting._Readings.io.update(time=None, busy={})
        with mock.patch("psutil.disk_io_counters", side_effect=lambda perdisk: readings.pop(0)):
            self.assertIsNone(enb._console.reporting.io_busy(now=100.0))  # nothing to compare with
            self.assertAlmostEqual(0.6, enb._console.reporting.io_busy(now=101.0))  # 600 ms in 1 s; loop ignored


class TestBlocksOfAllTheCpus(unittest.TestCase):
    def test_the_workers_are_the_cpus_of_ray_and_the_blocks_are_those_of_the_machine(self):
        reporter = new_box(10)
        reporter.progress.nodes = [dict(name="node-a", head=False, cpus=8, running=3, state="joined", cpu=0.2,
                                        usage=dict(cpu_count=32, ram_used=1, ram_total=10, swap_used=0, swap_total=0,
                                                   disk_used=1, disk_total=10))]
        node = enb._console.progress.machine_nodes(reporter)[0]
        self.assertEqual(32, node["total_cpus"])
        self.assertEqual(8, node["cpus"])
        self.assertRegex(plain(node["bars"](100)), r"^3/5/24 ■{3}□{5}\|□{24} ")  # 8 workers at most, 24 CPUs left out
        limits = enb.parallel._limits.Limits
        saved = (limits.cpu, limits.memory, dict(limits.nodes))
        self.addCleanup(lambda: (setattr(limits, "cpu", saved[0]), setattr(limits, "memory", saved[1]),
                                 limits.nodes.clear(), limits.nodes.update(saved[2])))
        limits.cpu, limits.memory = None, None
        limits.nodes.clear()
        enb.parallel._limits.set_limit("cpu", 4)
        node = enb._console.progress.machine_nodes(reporter)[0]
        self.assertRegex(plain(node["bars"](100)), r"^3/1/28 ")
        enb.parallel._limits.set_limit("cpu", 20)  # not over the CPUs that ray gave the workers of the machine
        self.assertEqual(8, enb._console.progress.machine_nodes(reporter)[0]["cpus"])


class TestRowsLineOverTheHosts(TestRowsByNode):
    def test_the_colon_is_in_the_last_column_of_the_names_and_the_total_is_over_the_cohorts(self):
        tracker = self.box()
        tracker.row_task = types.SimpleNamespace(completed=401, total=800, speed=1.0, finished=False,
                                                 time_remaining=None, elapsed=1)
        columns = tracker.host_columns(120)
        self.assertGreater(columns.figure_width, 0)
        self.assertGreaterEqual(columns.cohort_width, len("800"))  # a column for the total, over the cohorts
        top = plain(enb._console.progress._RowProgressColumn(tracker).get_render_str())
        self.assertNotIn("Rows", top)  # the rows are only in the bar
        self.assertNotIn("401", top)
        self.assertEqual(columns.width, len(top) - len(top.lstrip()) if "rows/s" in top else columns.width)  # the speed starts where the hosts' do
        hosts = plain(enb._console.progress.host_prefix(tracker, columns, "node-b"))
        self.assertEqual(columns.width, len(hosts))


if __name__ == '__main__':
    unittest.main()


class TestStatisticsLine(unittest.TestCase):
    """The line of the box with the model of the RAM of the rows that `-vv` shows."""

    @staticmethod
    def summary(a, b, rows=40, flat=False, ratio=0.62):
        return [dict(kind="Biome", rows=rows, flat=flat, a=a, b=b, ratio=ratio, largest=1.65e9),
                dict(kind="Other", rows=3, flat=True, a=1e9, b=0, ratio=None, largest=1e8)]

    def line(self, models, now):
        progress = types.SimpleNamespace(stopped=False)
        with mock.patch("enb.tables._ram_gate.model_summary", return_value=models):
            return enb._console.progress.statistics_line(progress, 200, now)

    def test_it_writes_the_equation_with_a_and_b(self):
        plain = re.sub(r"\[[^\]]*\]", "", self.line(self.summary(1.2e9, 7.41), 100.0))
        self.assertEqual("(≈  1.2GB+   7.41w)+1 ", plain)  # +1: there is another kind of row

    def test_without_a_model_yet_and_when_done(self):
        self.assertEqual("(≈     0B+   1.00w)   ", re.sub(r"\[[^\]]*\]", "", self.line([], 1.0)))  # the defaults
        self.assertIsNone(enb._console.progress.statistics_line(types.SimpleNamespace(stopped=True), 100))

    def test_a_flat_model_has_no_slope(self):
        plain = re.sub(r"\[[^\]]*\]", "", self.line([self.summary(1.2e9, 0, flat=True)[0]], 1.0))
        self.assertEqual("(≈  1.2GB+      0w)   ", plain)

    def test_the_model_is_in_the_title_of_the_ram_column_of_the_machines_from_v(self):
        self.addCleanup(setattr, enb.config.options, "verbose", enb.config.options.verbose)
        reporter = new_box(10)
        reporter.progress.nodes = [dict(name="h", head=True, cpus=4, running=1, total_cpus=4, usage=dict(
            cpu=0.3, ram_used=5, ram_total=100, swap_used=0, swap_total=100, disk_used=62, disk_total=100))]
        node = enb._console.progress.machine_nodes(reporter)[0]
        with mock.patch("enb.tables._ram_gate.model_summary", return_value=[]):
            enb.config.options.verbose = 0
            self.assertNotIn("(", plain(node["header"](100)))
            enb.config.options.verbose = 1
            header = plain(node["header"](100))
        self.assertIn("RAM (≈     0B+   1.00w)", header)  # compact: no blanks around the signs, no dot
        self.assertNotIn("footer", node)  # it has no line of its own
        self.assertIn("Swap", header)

    def test_the_box_of_the_table_tells_how_many_rows_failed_only_if_some_did(self):
        import io
        box = new_box(96, info=True)
        text = lambda: (rich.console.Console(width=100, force_terminal=False, file=(file := io.StringIO())).print(box.panel),
                        file.getvalue())[1]
        self.assertNotIn("failed", text())
        box.progress.failed_rows_seen = 3
        self.assertIn("3 rows failed", text())
