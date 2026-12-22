#!/usr/bin/env python3
"""Tests of the screen that `enb run` uses for the progress: the box at the top, the log with times at the bottom."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import io
import os
import re
import sys
import time
import unittest
from unittest import mock

import rich.console

from test_all import options  # pylint: disable=unused-import

from full_glyphs import setUpModule  # pylint: disable=unused-import
import enb
import enb._console.progress as progress
import enb._console.reporting as reporting
import enb._console.screen as screen
import enb._console.settings as settings


class TestTeeFileno(unittest.TestCase):
    def test_the_streams_of_the_screen_have_the_descriptor_of_the_real_ones(self):
        """ray's faulthandler.enable() asks sys.stderr for its descriptor."""
        buffer = screen.LogBuffer()
        self.assertEqual(sys.__stderr__.fileno(), screen._Tee(buffer, "error", sys.__stderr__).fileno())
        self.assertEqual(sys.__stdout__.fileno(), screen._Tee(buffer, "message").fileno())
        import faulthandler
        faulthandler.enable(file=screen._Tee(buffer, "error", sys.__stderr__), all_threads=False)


class TestLogBuffer(unittest.TestCase):
    def test_lines_have_the_time_since_the_start_and_partial_lines_are_joined(self):
        buffer = screen.LogBuffer(started=100.0)
        buffer.add("hello", "message", "\n", when=105.0)
        buffer.add("par", "message", "", when=110.0)
        buffer.add("tial", "message", "\n", when=111.0)
        buffer.add("a\nb", "warn", "\n", when=125.0)
        self.assertEqual([(5.0, "message", "hello"), (10.0, "message", "partial"), (25.0, "warn", "a"),
                          (25.0, "warn", "b")], [line[:3] for line in buffer.snapshot()])
        buffer.add("open", "message", "", when=130.0)
        self.assertEqual("open", buffer.snapshot()[-1][2])  # the line that is not finished is shown

    def test_the_time_is_formatted_from_the_start_of_the_experiment(self):
        self.assertEqual("+00:00:00", screen.format_elapsed(0.4))
        self.assertEqual("+00:12:34", screen.format_elapsed(754))
        self.assertEqual("+101:02:03", screen.format_elapsed(101 * 3600 + 123))

    def test_the_row_has_the_stage_that_wrote_it_and_a_column_for_the_criticality(self):
        row = screen.log_row((65.0, "warn", "careful", None), 80, "s3.4")
        self.assertEqual("+00:01:05 s3.4 W careful", row.plain)
        # every level has its letter in a column of one character, so that the messages align
        self.assertEqual("+00:01:05 s3.4 E failed", screen.log_row((65.0, "error", "failed", None), 80, "s3.4").plain)
        self.assertEqual("+00:01:05 s3.4 M fine", screen.log_row((65.0, "message", "fine", None), 80, "s3.4").plain)
        self.assertEqual("+00:01:05 I fine", screen.log_row((65.0, "info", "fine", None), 80).plain)
        self.assertEqual("+00:01:05 D fine", screen.log_row((65.0, "debug", "fine", None), 80).plain)
        self.assertEqual("", screen.LEVEL_STYLES.get("info", "") + screen.LEVEL_STYLES.get("core", ""))  # regular
        self.assertEqual("dim", screen.LEVEL_STYLES["debug"])
        info = screen.log_row((65.0, "info", "fine", None), 80)
        purple = [(span.start, span.end) for span in info.spans if str(span.style) == "#9b5ccb"]
        self.assertEqual("I", info.plain[purple[0][0]:purple[0][1]].strip())  # the letter only: the message is regular
        self.assertEqual(1, len(purple))
        with mock.patch.dict(os.environ, {"ENB_STAGE": "s3.4_performance.py"}):
            self.assertEqual("s3.4", screen.current_stage_name())  # the number, not the name
        with mock.patch.dict(os.environ, {"ENB_STAGE": "stage12_x.py"}):
            self.assertEqual("s12", screen.current_stage_name())

    def test_the_row_has_the_time_and_is_cut_to_the_width(self):
        row = screen.log_row((65.0, "message", "x" * 100, None), 40)
        self.assertEqual(40, len(row.plain))
        self.assertTrue(row.plain.startswith("+00:01:05 M x") and row.plain.endswith("x…"), row.plain)


class TestKeys(unittest.TestCase):
    def test_the_names_of_the_keys(self):
        names = screen.KeyReader.names
        self.assertEqual(["pageup", "pagedown", "home", "end"], names(b"\x1b[5~\x1b[6~\x1b[H\x1b[F"))
        self.assertEqual(["f7", "a", "tab"], names(b"\x1b[18~a\t"))
        self.assertEqual(["x"], names(b"\x1b[99~x"))  # a sequence that is not known is ignored


class TestLogArea(unittest.TestCase):
    def area(self, count=30):
        buffer = screen.LogBuffer(started=0.0)
        for number in range(count):
            buffer.add(f"message {number}", "message", "\n", when=float(number))
        return screen.LogArea(buffer)

    def test_the_horizontal_bar_is_the_last_row_only_if_a_message_is_wider_than_the_area(self):
        patcher = mock.patch.object(screen, "current_stage_name", return_value="")
        patcher.start()
        self.addCleanup(patcher.stop)
        area = self.area(count=3)
        rows = area.lines(60, 6)
        self.assertEqual(6, len(rows))
        self.assertNotIn(screen.HSCROLL_THUMB, "".join(row.plain for row in rows))  # all fits
        area.buffer.add("x" * 200, "message", "\n", when=50.0)
        rows = area.lines(60, 6)
        self.assertEqual(6, len(rows))
        self.assertEqual(4, area.shown_rows)  # the title and the bar take two of the rows
        self.assertIn(screen.HSCROLL_THUMB, rows[-1].plain)
        self.assertTrue(rows[-1].plain.startswith(" " * 8))  # under the messages, not under the time
        self.assertEqual(60, rows[-1].cell_len)
        first = rows[-1].plain.index(screen.HSCROLL_THUMB)
        area.scroll("end")
        area.lines(60, 6)
        last = area.lines(60, 6)[-1].plain
        self.assertTrue(last.endswith(screen.HSCROLL_THUMB))
        self.assertGreater(last.index(screen.HSCROLL_THUMB), first)

    def test_it_follows_the_end_and_scrolls_back_and_forward(self):
        patcher = mock.patch.object(screen, "current_stage_name", return_value="")
        patcher.start()
        self.addCleanup(patcher.stop)
        area = self.area()
        rows = area.lines(60, 6)
        self.assertEqual(6, len(rows))
        self.assertTrue(rows[0].plain.startswith("Log "))
        self.assertEqual("Log  CEW[message]VID", rows[0].plain.rstrip())  # no keys in the title: they are in the bottom line
        self.assertNotIn("PgUp", area.lines(100, 6)[0].plain)
        self.assertEqual("bold", str(rows[0].style))  # the title (not underlined); the keys are in a gray span
        self.assertEqual(None, area.scrollbar(40))  # it fits
        thumbs = area.scrollbar(5)
        self.assertEqual(5, len(thumbs))
        self.assertEqual(screen.SCROLL_THUMB, thumbs[-1])  # following the log: at the bottom
        area.scroll("ctrl-home")
        self.assertEqual(screen.SCROLL_THUMB, area.scrollbar(5)[0])
        area.scroll("ctrl-end")
        self.assertEqual(["message 25", "message 26", "message 27", "message 28", "message 29"],
                         [re.sub(r"^\+\d+:\d\d:\d\d\s+[A-Z] ", "", row.plain) for row in rows[1:]])
        area.scroll("pageup")
        rows = area.lines(60, 6)
        self.assertEqual("message 24", re.sub(r"^\+\d+:\d\d:\d\d\s+[A-Z] ", "", rows[-1].plain))
        self.assertIn("5 newer lines below", rows[0].plain)
        area.scroll("ctrl-home")
        self.assertEqual("message 0", re.sub(r"^\+\d+:\d\d:\d\d\s+[A-Z] ", "", area.lines(60, 6)[1].plain))
        area.scroll("pagedown")
        area.scroll("ctrl-end")
        self.assertEqual(0, area.offset)

    def make(self, levels):
        buffer = screen.LogBuffer(started=0.0)
        for number, level in enumerate(levels):
            buffer.add(f"{level} {number}", level, "\n", when=float(number))
        return screen.LogArea(buffer)

    def test_insert_and_delete_show_more_or_fewer_levels_and_the_title_has_the_letters_and_the_name_of_the_threshold(self):
        area = self.make(["core", "error", "warn", "message", "verbose", "info", "debug"])
        area.level = "message"
        texts = lambda: [re.sub(r"^\+\d+:\d\d:\d\d\s+[A-Z] ", "", row.plain) for row in area.lines(80, 9)[1:] if row.plain]
        self.assertEqual(["core 0", "error 1", "warn 2", "message 3"], texts())
        area.step_level("insert")
        self.assertEqual("verbose", area.level)
        self.assertEqual(5, len(texts()))
        for _ in range(5):
            area.step_level("insert")
        self.assertEqual(("debug", 7), (area.level, len(texts())))  # debug is the last one
        for _ in range(9):
            area.step_level("delete")
        self.assertEqual(("core", ["core 0"]), (area.level, texts()))  # and core the first
        title = area.lines(80, 3)[0]
        self.assertTrue(title.plain.startswith("Log  [core]EWMVID"), title.plain)
        styles = {title.plain[span.start:span.end]: str(span.style) for span in title.spans}
        self.assertEqual(screen.LETTER_STYLES["core"], styles["[core]"])
        self.assertEqual(screen.HIDDEN_LETTER_STYLE, styles["E"])  # not shown
        area.step_level("insert")
        self.assertTrue(area.lines(80, 3)[0].plain.startswith("Log  C[error]WMVID"))

    def test_the_letters_of_the_levels_have_the_colors_of_their_messages(self):
        for level, letter in screen.LEVEL_LETTERS.items():
            row = screen.log_row((1.0, level, "text", None), 40)
            self.assertEqual(f"+00:00:01 {letter} text", row.plain)
            self.assertIn(screen.LETTER_STYLES[level], [str(span.style) for span in row.spans])

    def test_home_end_left_and_right_scroll_the_messages_sideways(self):
        buffer = screen.LogBuffer(started=0.0)
        buffer.add("0123456789" * 8, "message", "\n", when=1.0)
        area = screen.LogArea(buffer)
        with mock.patch.object(screen, "current_stage_name", return_value=""):
            first = area.lines(40, 3)[1].plain
            self.assertTrue(first.startswith("+00:00:01 M 0123456789"), first)
            area.scroll("right")
            self.assertTrue(area.lines(40, 3)[1].plain.startswith("+00:00:01 M 89012345"))
            self.assertIn("← 8 columns", area.lines(40, 3)[0].plain)
            area.scroll("end")  # the end of the longest line shown, not more
            last = area.lines(40, 3)[1].plain
            self.assertTrue(last.rstrip().endswith("789"), last)
            area.scroll("left")
            self.assertLess(area.column, 80 - 12)
            area.scroll("home")
            self.assertEqual(0, area.column)

    def test_a_short_log_is_padded_to_the_rows(self):
        rows = self.area(2).lines(40, 6)
        self.assertEqual(6, len(rows))
        self.assertEqual(["", "", ""], [row.plain for row in rows[3:]])


class TestScreen(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        self.console = rich.console.Console(file=self.out, force_terminal=True, width=120, height=40,
                                            color_system=None)
        self.logs = list(reporting.Reporters.log)
        self.addCleanup(self.restore)

    def restore(self):
        screen.stop_screen()
        reporting.Reporters.log[:] = self.logs

    def test_the_log_goes_to_the_area_and_is_written_when_the_screen_is_given_back(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(10, info=True)
        reporter.progress.nodes = []
        scr = screen.Screen()
        with mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                mock.patch.dict(os.environ, {"ENB_STAGES": "s0_a.py,s1_b.py", "ENB_STAGE": "s1_b.py"}), \
                mock.patch("sys.argv", ["/work/s1_b.py"]):
            scr.start(self.console, capture=False, keys=False)
            scr.reporter = reporter
            self.assertNotIn(reporting.Reporters.console_log, reporting.Reporters.log)
            enb.logger.warn("something happened")
            console = rich.console.Console(file=io.StringIO(), force_terminal=False, width=120, height=40, color_system=None)
            console.print(screen._ScreenView(scr), end="")
            frame = console.file.getvalue().splitlines()
        self.assertTrue(frame[0].startswith("╭─ enb @ "), frame[0])
        self.assertEqual(40, len(frame))
        log = next(position for position, line in enumerate(frame) if line.startswith("│ Log"))  # a section of the box
        self.assertRegex(frame[-1], r"^╰─+ log level \[Ins\]/\[Del\]  CPU limit \[F5\]  mem limit \[F6\]  ▁▃▅ all \[F7\]  RAM packing \[F8\] ─╯$")  # the shortcuts, in the bottom border
        self.assertEqual(1, sum(line.startswith("╰") for line in frame), frame)  # one box: the log is inside
        self.assertTrue(any(re.match(r"│ \+\d+:\d\d:\d\d .*something happened", line) for line in frame[log:]),
                        frame[log:])
        scr.stop()
        self.assertIn("something happened", self.out.getvalue().split("\x1b[?1049l")[-1])  # after the screen
        self.assertIn(reporting.Reporters.console_log, reporting.Reporters.log)  # the console log is back

    def test_before_the_first_table_the_box_of_the_run_shows_what_the_run_waits_for(self):
        import enb._console.startup as startup  # pylint: disable=import-outside-toplevel
        scr = screen.Screen()
        view = lambda: "\n".join(self._frame(scr))
        states = [dict(name="hw", ip="10.0.0.2", state="joined", since=None, error=None, next_retry=None),
                  dict(name="ssd", ip="10.0.0.3", state="building", since=time.time() - 65, error=None, next_retry=None)]
        with mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                mock.patch.object(screen, "current", return_value=scr), \
                mock.patch.object(screen.Screen, "wanted", return_value=True), \
                mock.patch.object(enb.logger, "is_wanted", return_value=True), \
                mock.patch.object(enb.parallel._ray, "is_parallel_process", return_value=False), \
                mock.patch.object(enb.parallel._ray, "cluster_node_states", return_value=states), \
                mock.patch.object(scr, "start", side_effect=lambda: setattr(scr, "active", True)), \
                mock.patch.dict(os.environ, {"ENB_STAGES": "s0_a.py,s1_b.py", "ENB_STAGE": "s1_b.py"}), \
                mock.patch("sys.argv", ["/work/s1_b.py"]), \
                mock.patch.object(enb.logger, "debug") as debug:
            with startup.phase("Waiting for the nodes of the cluster to join (1 of 2)", section="cluster") as item:
                text = view()
                # in the section of the machines, where they are shown once joined; not a step of the stage
                cluster = text[:text.index("Stages")]
                self.assertIn("Waiting for the nodes of the cluster to join (1 of 2)", cluster)
                self.assertRegex(cluster, r"ssd +building 1m05s")
                self.assertRegex(cluster, r"hw +")
                self.assertNotIn("Current stage", text)
                item.update("Waiting for the nodes of the cluster to join (2 of 2)")
                self.assertIn("(2 of 2)", view())
            with startup.phase("Starting ray"):  # not of a section: the running step of the stage
                text = view()
                self.assertIn("Current stage", text)
                self.assertIn("Starting ray", text[text.index("Current stage"):])
            debug.assert_not_called()  # not a line of its own, and not logged
            self.assertIsNone(startup._live)
            self.assertTrue(scr.active)  # the screen stays for the progress of the first table
            self.assertNotIn("Waiting for the nodes", view())

    @staticmethod
    def _frame(scr):
        console = rich.console.Console(file=io.StringIO(), force_terminal=False, width=120, height=40, color_system=None)
        console.print(screen._ScreenView(scr), end="")
        return console.file.getvalue().splitlines()

    def test_one_line_per_table_and_one_for_the_stage_stay_in_the_terminal(self):
        scr = screen.current()
        with mock.patch.dict(os.environ, {"ENB_STAGE": "s3.4_runs.py", "ENB_STAGE_STARTED": str(time.time() - 125)}):
            scr.start(self.console, capture=False, keys=False)
            scr.record_table("Squares", 8, 4.8)
            scr.record_table("Cubes", 2, 0.5, failed=True)
            lines = []
            with mock.patch.object(enb.logger, "info", side_effect=lines.append), \
                    mock.patch.object(enb.logger, "verbose", side_effect=lines.append):
                scr.stop()
        self.assertEqual(["Table Squares done in 4.8s (8 rows)", "Table Cubes failed after 500ms (2 rows)",
                          "Stage runs done in 2m05s (10 rows)"], lines)

    def test_text_for_a_stream_of_the_program_is_not_logged(self):
        # dill captures sys.stdout while it disassembles a function with dis.dis, which uses print
        import contextlib  # pylint: disable=import-outside-toplevel
        scr = screen.Screen()
        reporting.Reporters.log.remove(reporting.Reporters.console_log)  # as while the screen is used
        reporting.Reporters.log.append(screen.ScreenLog(scr.buffer))
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                print("LOAD_FAST x")
                print("LOAD_GLOBAL y", file=out)
        finally:
            reporting.Reporters.log.pop()
            reporting.Reporters.log.append(reporting.Reporters.console_log)
        self.assertEqual("LOAD_FAST x\nLOAD_GLOBAL y\n", out.getvalue())
        self.assertEqual([], scr.buffer.snapshot())

    def test_the_shortcuts_of_the_controls_are_in_the_bottom_border_and_f7_changes_the_scale(self):
        scr = screen.Screen()
        console = rich.console.Console(file=io.StringIO(), force_terminal=False, width=100, height=30, color_system=None)
        console.print(screen._ScreenView(scr), end="")
        shown = console.file.getvalue()
        self.assertEqual(30, len(shown.splitlines()))
        self.assertEqual(["F5", "F6", "F7", "F8"], [key for key, _ in screen.controls.shortcuts()])
        before = screen.controls.Controls.speed_span
        scr.on_key("f7")
        self.assertNotEqual(before, screen.controls.Controls.speed_span)
        self.assertEqual(["1m", "10m", "1h", "12h", "1d"], [screen.controls.span_text(s) for s in (60, 600, 3600, 43200, 86400)])
        self.assertEqual("90s", screen.controls.span_text(90))
        # the default is the whole run, autoscaled; F7 goes through the round times and comes back to it
        self.assertEqual(screen.controls.ALL_SPAN, screen.controls.DEFAULT_SPEED_SPAN)
        self.assertEqual("all", screen.controls.span_text(screen.controls.ALL_SPAN))
        screen.controls.Controls.speed_span = screen.controls.ALL_SPAN
        seen = [screen.controls.next_speed_span() for _ in screen.controls.SPEED_SPANS]
        self.assertEqual(screen.controls.SPEED_SPANS[1:] + (screen.controls.ALL_SPAN,), tuple(seen))
        self.addCleanup(setattr, screen.controls.Controls, "speed_span", before)

    def test_the_reporter_of_a_table_uses_the_screen_only_where_it_is_wanted(self):
        self.assertFalse(screen.Screen.wanted())  # not under enb run, and not a terminal
        with mock.patch.dict(os.environ, {"ENB_STAGES": "s0_a.py"}), \
                mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                mock.patch.object(sys.stdin, "isatty", return_value=False):
            self.assertFalse(screen.Screen.wanted())  # the keyboard is not a terminal

    def test_the_run_start_given_by_enb_run_is_the_origin_of_the_times(self):
        with mock.patch.dict(os.environ, {"ENB_RUN_STARTED": "1000.5"}):
            self.assertEqual(1000.5, enb._console.plan.run_started())
            self.assertEqual(1000.5, screen.Screen().buffer.started)
        self.assertIn("ENB_RUN_STARTED=1000.500",
                      enb._console.plan.timing_variables({}, 1001.0, 1000.5))


if __name__ == "__main__":
    unittest.main()
