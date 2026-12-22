#!/usr/bin/env python3
"""Tests of the steps of a stage (tables, plots, custom code) and of the checklist that shows them."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/17"

import io
import re
import os
import tempfile
import types
import unittest
from unittest import mock

import rich.console

from test_all import options  # pylint: disable=unused-import

from full_glyphs import setUpModule  # pylint: disable=unused-import
import enb
import enb._console.boxes as boxes
import enb._console.progress as progress
import enb._console.settings as settings
import enb._console.steps as steps

#: The row of the running table in the current stage: its spinner and its name (the bordered panel is only used below the box)
TABLE_ROW = r"[⠀-⣿] Table \[\S*test_progress.py:\d+\]"


class TestSteps(unittest.TestCase):
    def setUp(self):
        self.steps = steps.Steps()
        self.now = [100.0]
        self.steps._clock = lambda: self.now[0]

    def states(self):
        return [(item["label"], item["state"]) for item in self.steps.describe()]

    def test_planned_steps_run_and_finish_in_place(self):
        self.steps.plan("table", "A")
        self.steps.plan("plots", "plots of A", "3 plots")
        self.steps.plan("table", "A")  # again: still one
        self.assertEqual([("A", "planned"), ("plots of A", "planned")], self.states())
        self.steps.start("table", "A")
        self.now[0] += 12
        self.assertEqual(12, self.steps.describe()[0]["seconds"])  # so far
        self.steps.finish("table", "A")
        self.now[0] += 50
        self.assertEqual([("A", "done"), ("plots of A", "planned")], self.states())
        self.assertEqual(12, self.steps.describe()[0]["seconds"])

    def test_a_table_that_was_not_planned_is_listed_when_it_starts_and_a_failed_one_is_not_done(self):
        self.steps.start("table", "B")
        self.steps.finish("table", "B", done=False)
        self.assertEqual([("B", "planned")], self.states())
        self.steps.start("table", "B")
        self.steps.finish("table", "B")
        self.assertEqual([("B", "done")], self.states())
        self.assertEqual(2, self.steps.describe()[0]["runs"])

    def test_tables_have_a_failed_rows_field_only_if_some_row_failed(self):
        self.steps.plan("table", "A")
        self.steps.plan("table", "B")
        self.steps.plan("plots", "plots of A", "1 plot")
        self.assertTrue(all("failed_rows" not in item for item in self.steps.describe()))
        failure = enb.tables._failures.FailedRow("A", 3, "it broke")
        with mock.patch.object(enb.tables._failures, "failed_rows", return_value=[failure, failure]), \
                mock.patch.object(enb.tables._failures, "has_failed_rows", return_value=True):
            by_label = {item["label"]: item for item in self.steps.describe()}
        self.assertEqual(2, by_label["A"]["failed_rows"])
        self.assertEqual(0, by_label["B"]["failed_rows"])  # all the tables have the field
        self.assertNotIn("failed_rows", by_label["plots of A"])

    def test_the_step_of_custom_code(self):
        with self.steps.step("custom analysis"):
            self.assertEqual([("custom analysis", "running")], self.states())
        self.assertEqual([("custom analysis", "done")], self.states())
        with self.assertRaises(ValueError):
            with self.steps.step("broken"):
                raise ValueError()
        self.assertEqual("planned", self.steps.describe()[1]["state"])

    def test_tables_that_compute_are_listed_by_their_progress(self):
        class Square(enb.tables.Table):
            pass

        steps.STEPS.reset()
        model = enb._console.reporting.TableProgress(Square(index="i"), row_count=1, chunk_size=None)
        with model:
            self.assertEqual([("Square", "running")], [(i["label"], i["state"]) for i in steps.steps()])
        self.assertEqual([("Square", "done")], [(i["label"], i["state"]) for i in steps.steps()])
        steps.STEPS.reset()

    def test_a_declared_analysis_plans_its_table_and_plots(self):
        class Square(enb.tables.Table):
            pass

        steps.STEPS.reset()
        analysis = enb.analysis.Analysis(Square(index="i"))
        self.assertEqual([("Square", "planned")], [(i["label"], i["state"]) for i in steps.steps()])
        enb._stages._registry["analyses"].remove(analysis)
        steps.STEPS.reset()


class TestChecklist(unittest.TestCase):
    STEPS = [dict(kind="table", label="A", detail=None, state="done", seconds=61.0, runs=1),
             dict(kind="table", label="B", detail=None, state="running", seconds=5.0, runs=1),
             dict(kind="plots", label="plots of B", detail="5 plots", state="planned", seconds=None, runs=0)]

    def test_compacted_it_is_one_row_without_times(self):
        text = boxes.step_rows(self.STEPS, now=0.0)
        self.assertEqual("☑ A  ☐ B  ☐ plots of B", text.plain)

    def test_expanded_it_is_a_row_per_step_with_the_times_aligned_and_the_detail_after_them(self):
        console = rich.console.Console(width=80, force_terminal=False, file=io.StringIO())
        console.print(boxes.step_rows(self.STEPS, expanded=True, now=0.0))
        self.assertEqual(["☑ A           ⏱ 1m01s", "☐ B           ⏱  5.0s", "☐ plots of B           5 plots"],
                         [line.rstrip() for line in console.file.getvalue().splitlines()])

    def test_the_running_table_shows_the_time_expected_to_remain_after_a_plus(self):
        steps_ = [dict(self.STEPS[0]), dict(self.STEPS[1], remaining=24.0), dict(self.STEPS[2])]
        console = rich.console.Console(width=80, force_terminal=False, file=io.StringIO())
        console.print(boxes.step_rows(steps_, expanded=True))
        lines = [line.rstrip() for line in console.file.getvalue().splitlines()]
        self.assertTrue(lines[1].endswith("⏱  5.0s  +24s"), lines)
        self.assertNotIn("+", lines[0] + lines[2])
        # the clocks have their icon in the same column, and end in the same one
        self.assertEqual(lines[0].index("⏱"), lines[1].index("⏱"))
        self.assertEqual(lines[0].index("1m01s") + 5, lines[1].index("5.0s") + 4)
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(10, info=True)
        reporter.row_task = types.SimpleNamespace(completed=3, total=10, speed=1.0, finished=False, time_remaining=61.0,
                                                  elapsed=4)
        found = progress._with_remaining([dict(item) for item in self.STEPS], reporter)
        self.assertEqual([None, 61.0, None], [item.get("remaining") for item in found])
        reporter.row_task.time_remaining = None
        self.assertNotIn("remaining", progress._with_remaining([dict(self.STEPS[1])], reporter)[0])

    def test_the_box_has_the_rows_of_the_steps_and_expands_only_if_it_fits(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(10, info=True)
        reporter.progress.nodes = []
        above = progress._ConfigurationAbove(reporter)

        def draw(height):
            console = rich.console.Console(width=110, height=height, force_terminal=False, file=io.StringIO())
            with mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                    mock.patch.object(steps, "steps", return_value=self.STEPS), \
                    mock.patch.object(enb._console.steps, "steps", return_value=self.STEPS), \
                    mock.patch("sys.argv", ["/work/s0_a.py"]):
                console.print(above)
            return console.file.getvalue()

        tall, short = draw(60), draw(12)
        self.assertIn("1m01s ⏱", tall)
        self.assertRegex(short, "☑ A  [⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏] B  ☐ plots of B")  # the one that runs has the dots of a snake
        self.assertNotIn("⏱", short)


if __name__ == "__main__":
    unittest.main()


class TestProgressInTheCurrentStage(unittest.TestCase):
    """The CPU, RAM, swap and disk are in the machines section above, and the progress box of the table is in the steps of
    the current stage, in place of the row of its table, with only the jobs of each host."""

    def draw(self, height=60, width=120, nodes=2):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(1000, info=True)
        usage = dict(ram_total=100, ram_used=48, swap_total=100, swap_used=3, disk_total=100, disk_used=41)
        reporter.progress.nodes = [dict(name=name, ip="x", hostname=name, head=position == 0, cpus=8, running=4, cpu=.5,
                                        usage=usage, state="joined")
                                   for position, name in enumerate(["node-a", "node-b"][:nodes])]
        console = rich.console.Console(width=width, height=height, force_terminal=False, file=io.StringIO())
        with mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                mock.patch.dict(os.environ, {"ENB_STAGES": "s0_a.py,s1_b.py", "ENB_STAGE": "s1_b.py"}), \
                mock.patch("sys.argv", ["/work/s1_b.py"]):
            console.print(rich.console.Group(progress._ConfigurationAbove(reporter), progress._PanelBelow(reporter)))
        return reporter, console.file.getvalue().splitlines()

    def test_the_resources_are_in_the_line_of_each_machine_and_not_in_the_progress_box(self):
        reporter, lines = self.draw()
        text = "\n".join(lines)
        machines = [line for line in lines if "■ " in line or "● " in line]
        self.assertEqual(2, len(machines), text)
        for line in machines:
            self.assertGreaterEqual(line.count("%"), 3)  # the percentages are inside the bars
        self.assertEqual(1, sum(all(label in line for label in ("Node", "Workers", "CPU", "RAM", "Swap", "IO", "Space"))
                                for line in lines), text)  # one row with the labels of the columns
        progress_lines = text[re.search(TABLE_ROW, text).start():]
        for label in ("CPU:", "RAM:", "Swap:", "Disk:"):
            self.assertNotIn(label, progress_lines)
        self.assertNotIn("■", progress_lines)  # the jobs are in the lines of the machines: a block for each CPU
        for line in machines:
            self.assertIn("■", line)
            self.assertRegex(line, r"\d+/\d+")
        self.assertRegex(progress_lines, r"Progress: \d+/\d+ rows \(\d+%\)")

    def test_the_progress_box_is_in_the_steps_of_the_current_stage_inside_the_box(self):
        reporter, lines = self.draw()
        row = next(position for position, line in enumerate(lines) if re.search(TABLE_ROW, line))
        self.assertTrue(lines[row].startswith("│ "), lines[row])  # inside the border, at the left of the steps
        self.assertFalse(any("╭─ " in line and "Table" in line for line in lines))  # no bordered panel of its own
        self.assertIn("Current stage", lines[row - 1])  # the row is in the checklist, right under its heading
        self.assertTrue(reporter.panel_embedded)
        self.assertEqual(116, reporter.embedded_width)
        self.assertEqual(1, sum(bool(re.search(TABLE_ROW, line)) for line in lines))  # drawn once
        self.assertRegex(lines[row], r"Progress: \d+/\d+ rows \(\d+%\)")  # its progress bar and its times in the same row
        self.assertRegex(lines[row], r"s ⏱ *│$")

    def test_in_a_short_terminal_the_progress_box_goes_below(self):
        reporter, lines = self.draw(height=11)
        self.assertFalse(reporter.panel_embedded)
        self.assertIsNone(reporter.embedded_width)
        self.assertTrue(lines[-1].startswith("╰") and any(re.match(r"╭─ . Table", line) for line in lines), lines)

    def test_with_the_stages_compacted_the_table_is_inside_the_stages_part(self):
        reporter, lines = self.draw(width=84)
        self.assertTrue(reporter.panel_embedded)
        self.assertEqual(1, sum(bool(re.search(TABLE_ROW, line)) for line in lines))  # drawn once
        self.assertFalse(any("current table" in line for line in lines), lines)  # no section and no label for it
        heading = next(position for position, line in enumerate(lines) if "Stages" in line)
        self.assertLess(heading, next(position for position, line in enumerate(lines) if re.search(TABLE_ROW, line)))
        self.assertTrue(lines[-1].startswith("╰") and not any(re.match(r"╭─ . Table", line) for line in lines), lines)

    def test_in_a_terminal_too_narrow_for_it_the_progress_box_goes_below(self):
        reporter, lines = self.draw(width=70)
        self.assertFalse(reporter.panel_embedded)
        self.assertTrue(any(re.match(r"╭─ . Table", line) for line in lines), lines)

    def test_a_single_machine_has_its_resources_above_too(self):
        reporter, lines = self.draw(nodes=1)
        self.assertTrue(any("■ " in line and "%" in line for line in lines), lines)
        self.assertTrue(any(all(label in line for label in ("Node", "Workers", "CPU", "RAM", "Swap", "IO", "Space"))
                            for line in lines), lines)  # the labels of the columns


class TestJobBlocks(unittest.TestCase):
    def tracker(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        return new_box(100, info=True)

    @staticmethod
    def plain(markup):
        import rich.text  # pylint: disable=import-outside-toplevel
        return rich.text.Text.from_markup(markup).plain

    def test_one_block_per_cpu_running_waiting_and_idle(self):
        tracker = self.tracker()
        blocks = progress.job_blocks(tracker, running=3, allowed=8, per_char=1, waiting=2)
        self.assertEqual("■■■■■■■■", self.plain(blocks))
        self.assertEqual(["#9b5ccb"] * 3 + ["#e6c15c"] * 2 + ["#5a5a5a"] * 3, re.findall(r"\[(#[0-9a-f]{6})(?: bold)?\]", blocks))
        self.assertEqual("■■■■", self.plain(progress.job_blocks(tracker, 9, 4, 1)))  # never more than the CPUs

    def test_with_many_cpus_a_character_is_a_group_whose_height_is_the_share_running(self):
        tracker = self.tracker()
        blocks = self.plain(progress.job_blocks(tracker, running=6, allowed=16, per_char=4))
        self.assertEqual(4, len(blocks))  # 16 CPUs in groups of 4
        self.assertEqual("█▄▁▁", blocks)
        self.assertEqual(3, len(self.plain(progress.job_blocks(tracker, 0, 10, per_char=4))))  # the last group is 2

    def test_the_scale_is_the_same_for_all_the_machines(self):
        tracker = self.tracker()
        tracker.progress.nodes = [dict(name="a", cpus=64), dict(name="b", cpus=8)]
        per_char = progress.blocks_per_char(tracker, room=16)
        self.assertEqual(4, per_char)  # the machine with the most CPUs fits
        self.assertEqual(2, len(self.plain(progress.job_blocks(tracker, 0, 8, per_char))))  # 8 CPUs: 2 characters
        self.assertEqual(1, progress.blocks_per_char(tracker, room=100))


class TestThreeColumns(unittest.TestCase):
    def draw(self, width):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(1000, info=True)
        reporter.progress.nodes = [dict(name="node-a", ip="x", hostname="d", head=True, cpus=8, running=4, cpu=.5,
                                        usage={}, state="joined")]
        console = rich.console.Console(width=width, height=60, force_terminal=False, file=io.StringIO(),
                                       color_system=None)
        steps_ = [dict(kind="table", label="PerformanceExperiment", detail=None, state="running", seconds=5.0, runs=1),
                  dict(kind="plots", label="plots of PerformanceExperiment", detail="12 plots", state="planned",
                       seconds=None, runs=0)]
        with mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                mock.patch.object(enb._console.steps, "steps", return_value=steps_), \
                mock.patch.dict(os.environ, {"ENB_STAGES": "s0_a.py,s1_b.py", "ENB_STAGE": "s1_b.py"}), \
                mock.patch("sys.argv", ["/work/s1_b.py"]):
            console.print(rich.console.Group(progress._ConfigurationAbove(reporter), progress._PanelBelow(reporter)))
        return console.file.getvalue().splitlines()

    def test_the_progress_box_is_in_the_steps_at_the_whole_width_whatever_the_width_with_no_split(self):
        for width in (100, 190):
            lines = self.draw(width)
            table_row = next(line for line in lines if re.search(r"[⠀-⣿] PerformanceExperiment .*Progress: \d+/\d+", line))
            self.assertEqual(2, table_row.count("│"), table_row)  # the borders: no divider
            self.assertEqual(width, len(table_row.rstrip()), table_row)  # its bar fills the row, up to its times
            self.assertRegex(table_row, r"⏱ +│$")
            self.assertFalse(any("╭─ " in line and "Performance" in line for line in lines))  # no bordered panel
            self.assertTrue(any("plots of PerformanceExperiment" in line for line in lines), lines)
            self.assertFalse(any("current stage" in line for line in lines), "\n".join(lines))
            heading = next(position for position, line in enumerate(lines) if "Current stage" in line)
            self.assertRegex(lines[heading + 1], r"[⠀-⣿] PerformanceExperiment ")  # right under the heading of the checklist, with no line between

    def test_long_stage_descriptions_do_not_take_the_room_of_the_table(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(1000, info=True)
        reporter.progress.nodes = []
        console = rich.console.Console(width=124, height=42, force_terminal=False, file=io.StringIO(), color_system=None)
        stages = [dict(label=str(number), state="scheduled", seconds=None, fraction=0.5, count=None,
                       name="performance_runs_irish",
                       description="A long description of what this stage does and what it needs to do it well")
                  for number in range(6)]
        with mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                mock.patch.object(enb._console.plan, "stage_plan", return_value=stages), \
                mock.patch.dict(os.environ, {"ENB_STAGES": "s0_a.py", "ENB_STAGE": "s0_a.py"}), \
                mock.patch("sys.argv", ["/work/s0_a.py"]):
            console.print(rich.console.Group(progress._ConfigurationAbove(reporter), progress._PanelBelow(reporter)))
        lines = console.file.getvalue().splitlines()
        self.assertTrue(reporter.panel_embedded, "\n".join(lines))
        self.assertEqual(1, sum(bool(re.search(TABLE_ROW, line)) for line in lines))


class TestAlignment(unittest.TestCase):
    def text_of(self, renderable, width=100):
        console = rich.console.Console(width=width, force_terminal=False, file=io.StringIO())
        console.print(renderable)
        return [line.rstrip() for line in console.file.getvalue().splitlines()]

    def test_the_descriptions_of_the_stages_start_in_the_same_column_and_so_do_the_clocks(self):
        found = [dict(label="0", state="done", seconds=4.2, name="prepare", description="Prepare the files"),
                 dict(label="1", state="done", seconds=95.0, name="tune_the_codecs", description="Search parameters"),
                 dict(label="2", state="current", seconds=40.0, name="run", description="Measure the ratios")]
        lines = self.text_of(boxes.stage_tree(found, now=0.0))
        self.assertEqual(1, len({line.index(word) for line, word in zip(lines, ("Prepare", "Search", "Measure"))}), lines)
        # the clocks of what is done are aligned, and the stage that runs has none: its time is next to the title of the section
        self.assertEqual(1, len({line.index("⏱") for line in lines[:2]}), lines)
        self.assertNotIn("⏱", lines[2])
        self.assertNotIn("━", "".join(lines))  # no bars in the checklist

    def test_the_checkbox_and_number_of_the_stage_that_runs_are_bold_in_proportion_to_what_is_done(self):
        for fraction, bold_characters in ((0.0, 0), (0.5, 3), (1.0, 5)):
            found = [dict(label="2.1", state="current", seconds=40.0, name="run", description="Measure", fraction=fraction)]
            console = rich.console.Console(width=60, force_terminal=True, file=io.StringIO(), color_system="truecolor")
            console.print(boxes.stage_tree(found, now=0.0))
            line = console.file.getvalue().splitlines()[0]
            # "☐ 2.1" is 5 characters: the first ones are bold, in the bright green of the stage that runs
            bold = re.findall(r"\x1b\[1;38;2;92;240;122m([^\x1b]*)\x1b\[0m", line.split("run")[0])
            self.assertEqual(bold_characters, sum(len(part) for part in bold), (fraction, line))

    def test_the_time_of_the_stage_that_runs_is_a_bar_next_to_the_title_of_the_section(self):
        found = [dict(label="1", state="current", seconds=95.0, name="run", description="Measure", fraction=0.5)]
        shown = "\n".join(self.text_of(boxes._stages_and_steps(
            boxes.stage_tree(found), [dict(state="planned", label="a", kind="step", detail=None)], False, None,
            "Current stage", found[0])))
        heading = next(position for position, line in enumerate(lines) if "Stages" in line)
        self.assertLess(heading, next(position for position, line in enumerate(lines) if re.search(r"╭─ . Table \[test_progress.py", line)))
        self.assertTrue(lines[-1].startswith("╰") and not any(re.match(r"╭─ . Table", line) for line in lines), lines)

    def test_in_a_terminal_too_narrow_for_it_the_progress_box_goes_below(self):
        reporter, lines = self.draw(width=70)
        self.assertFalse(reporter.panel_embedded)
        self.assertTrue(any(re.match(r"╭─ . Table", line) for line in lines), lines)

    def test_a_single_machine_has_its_resources_above_too(self):
        reporter, lines = self.draw(nodes=1)
        self.assertTrue(any("■ " in line and "%" in line for line in lines), lines)
        self.assertTrue(any(all(label in line for label in ("Node", "Workers", "CPU", "RAM", "Swap", "IO", "Space"))
                            for line in lines), lines)  # the labels of the columns


class TestJobBlocks(unittest.TestCase):
    def tracker(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        return new_box(100, info=True)

    @staticmethod
    def plain(markup):
        import rich.text  # pylint: disable=import-outside-toplevel
        return rich.text.Text.from_markup(markup).plain

    def test_one_block_per_cpu_running_waiting_and_idle(self):
        tracker = self.tracker()
        blocks = progress.job_blocks(tracker, running=3, allowed=8, per_char=1, waiting=2)
        self.assertEqual("■■■■■■■■", self.plain(blocks))
        self.assertEqual(["#9b5ccb"] * 3 + ["#e6c15c"] * 2 + ["#5a5a5a"] * 3, re.findall(r"\[(#[0-9a-f]{6})(?: bold)?\]", blocks))
        self.assertEqual("■■■■", self.plain(progress.job_blocks(tracker, 9, 4, 1)))  # never more than the CPUs

    def test_with_many_cpus_a_character_is_a_group_whose_height_is_the_share_running(self):
        tracker = self.tracker()
        blocks = self.plain(progress.job_blocks(tracker, running=6, allowed=16, per_char=4))
        self.assertEqual(4, len(blocks))  # 16 CPUs in groups of 4
        self.assertEqual("█▄▁▁", blocks)
        self.assertEqual(3, len(self.plain(progress.job_blocks(tracker, 0, 10, per_char=4))))  # the last group is 2

    def test_the_scale_is_the_same_for_all_the_machines(self):
        tracker = self.tracker()
        tracker.progress.nodes = [dict(name="a", cpus=64), dict(name="b", cpus=8)]
        per_char = progress.blocks_per_char(tracker, room=16)
        self.assertEqual(4, per_char)  # the machine with the most CPUs fits
        self.assertEqual(2, len(self.plain(progress.job_blocks(tracker, 0, 8, per_char))))  # 8 CPUs: 2 characters
        self.assertEqual(1, progress.blocks_per_char(tracker, room=100))


class TestThreeColumns(unittest.TestCase):
    def draw(self, width):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(1000, info=True)
        reporter.progress.nodes = [dict(name="node-a", ip="x", hostname="d", head=True, cpus=8, running=4, cpu=.5,
                                        usage={}, state="joined")]
        console = rich.console.Console(width=width, height=60, force_terminal=False, file=io.StringIO(),
                                       color_system=None)
        steps_ = [dict(kind="table", label="PerformanceExperiment", detail=None, state="running", seconds=5.0, runs=1),
                  dict(kind="plots", label="plots of PerformanceExperiment", detail="12 plots", state="planned",
                       seconds=None, runs=0)]
        with mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                mock.patch.object(enb._console.steps, "steps", return_value=steps_), \
                mock.patch.dict(os.environ, {"ENB_STAGES": "s0_a.py,s1_b.py", "ENB_STAGE": "s1_b.py"}), \
                mock.patch("sys.argv", ["/work/s1_b.py"]):
            console.print(rich.console.Group(progress._ConfigurationAbove(reporter), progress._PanelBelow(reporter)))
        return console.file.getvalue().splitlines()

    def test_the_progress_box_is_in_the_steps_at_the_whole_width_whatever_the_width_with_no_split(self):
        for width in (100, 190):
            lines = self.draw(width)
            table_row = next(line for line in lines if re.search(r"[⠀-⣿] PerformanceExperiment .*Progress: \d+/\d+", line))
            self.assertEqual(2, table_row.count("│"), table_row)  # the borders: no divider
            self.assertEqual(width, len(table_row.rstrip()), table_row)  # its bar fills the row, up to its times
            self.assertRegex(table_row, r"⏱ +│$")
            self.assertFalse(any("╭─ " in line and "Performance" in line for line in lines))  # no bordered panel
            self.assertTrue(any("plots of PerformanceExperiment" in line for line in lines), lines)
            self.assertFalse(any("current stage" in line for line in lines), "\n".join(lines))
            heading = next(position for position, line in enumerate(lines) if "Current stage" in line)
            self.assertRegex(lines[heading + 1], r"[⠀-⣿] PerformanceExperiment ")  # right under the heading of the checklist, with no line between

    def test_long_stage_descriptions_do_not_take_the_room_of_the_table(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(1000, info=True)
        reporter.progress.nodes = []
        console = rich.console.Console(width=124, height=42, force_terminal=False, file=io.StringIO(), color_system=None)
        stages = [dict(label=str(number), state="scheduled", seconds=None, fraction=0.5, count=None,
                       name="performance_runs_irish",
                       description="A long description of what this stage does and what it needs to do it well")
                  for number in range(6)]
        with mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                mock.patch.object(enb._console.plan, "stage_plan", return_value=stages), \
                mock.patch.dict(os.environ, {"ENB_STAGES": "s0_a.py", "ENB_STAGE": "s0_a.py"}), \
                mock.patch("sys.argv", ["/work/s0_a.py"]):
            console.print(rich.console.Group(progress._ConfigurationAbove(reporter), progress._PanelBelow(reporter)))
        lines = console.file.getvalue().splitlines()
        self.assertTrue(reporter.panel_embedded, "\n".join(lines))
        self.assertEqual(1, sum(bool(re.search(TABLE_ROW, line)) for line in lines))


class TestAlignment(unittest.TestCase):
    def text_of(self, renderable, width=100):
        console = rich.console.Console(width=width, force_terminal=False, file=io.StringIO())
        console.print(renderable)
        return [line.rstrip() for line in console.file.getvalue().splitlines()]

    def test_the_descriptions_of_the_stages_start_in_the_same_column_and_so_do_the_clocks(self):
        found = [dict(label="0", state="done", seconds=4.2, name="prepare", description="Prepare the files"),
                 dict(label="1", state="done", seconds=95.0, name="tune_the_codecs", description="Search parameters"),
                 dict(label="2", state="current", seconds=40.0, name="run", description="Measure the ratios")]
        lines = self.text_of(boxes.stage_tree(found, now=0.0))
        self.assertEqual(1, len({line.index(word) for line, word in zip(lines, ("Prepare", "Search", "Measure"))}), lines)
        # the clocks of what is done are aligned, and the stage that runs has none: its time is next to the title of the section
        self.assertEqual(1, len({line.index("⏱") for line in lines[:2]}), lines)
        self.assertNotIn("⏱", lines[2])
        self.assertNotIn("━", "".join(lines))  # no bars in the checklist

    def test_the_name_of_the_table_is_at_the_left_of_the_title_and_the_times_at_the_right(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(10, info=True)
        for embedded in (None, 70):
            reporter.embedded_width = embedded
            title = reporter.panel.timed_title(80).plain
            self.assertRegex(title, r"^. Table \[test_progress.py:\d+\] .*─ \S+s ⏱")
            self.assertTrue(title.rstrip().endswith("⏱") or "+" in title.split("⏱")[-1], title)
        reporter.embedded_width = None


from test_boxes import settings_data  # noqa: E402  pylint: disable=wrong-import-position,wrong-import-order


class TestRunningTableInTheList(unittest.TestCase):
    def test_the_progress_box_takes_the_place_of_the_row_of_the_running_table_with_its_description(self):
        steps = [dict(label="Done", state="done", seconds=3.0, fraction=1.0),
                 dict(label="Running", state="running", seconds=5.0, remaining=9.0, fraction=0.4,
                      detail="What the table does"),
                 dict(label="Planned", state="planned", seconds=None)]
        calls = []

        def progress(width, description=None, body=False):
            calls.append((width, description, body))
            return rich.text.Text("the progress box")

        def table_row(room):
            return rich.text.Text(f"the bar in {room}")
        text = boxes.box_text(dict(kind="startup", settings=settings_data(), nodes=[], steps=steps,
                                   stages=[dict(label="0", state="current", name="a")], expanded=True,
                                   progress=progress, table_row=table_row, table_name="Running"), width=90)
        lines = text.splitlines()
        self.assertEqual([(86, "What the table does", True)], calls)  # the whole width of the box, with no border
        order = [next(position for position, line in enumerate(lines) if mark in line)
                 for mark in ("Done", "Running", "the progress box", "Planned")]
        self.assertEqual(sorted(order), order, text)
        self.assertIn("the bar in ", lines[order[1]])  # its row: the name and, after it, its bar
        self.assertEqual(order[0] - 1, next(position for position, line in enumerate(lines) if "Current stage" in line))
        self.assertEqual("", lines[order[1] + 1].strip("│ "))  # a blank row between its row and its body
        self.assertEqual("", lines[order[2] + 1].strip("│ "))  # and another one before the steps that follow
        self.assertIn("⏱", next(line for line in boxes.box_text(dict(
            kind="startup", settings=settings_data(), nodes=[], steps=steps,
            stages=[dict(label="0", state="current", name="a")], expanded=True), width=90).splitlines()
                                if "Running" in line))  # without the box, the row has its times

    def test_compacted_the_running_table_is_only_named_by_the_title_of_its_progress_box(self):
        steps = [dict(label="Done", state="done", seconds=3.0, fraction=1.0),
                 dict(label="Running", state="running", seconds=5.0, detail="What it does"),
                 dict(label="Planned", state="planned", seconds=None)]
        text = boxes.box_text(dict(kind="startup", settings=settings_data(), nodes=[], steps=steps,
                                   stages=[dict(label="0", state="current", name="a")],
                                   progress=lambda width, description=None: rich.text.Text("╭─ Running ─╮")), width=90)
        self.assertEqual(1, text.count("Running"), text)  # in the title of the box, not in the list
        self.assertIn("Done", text)
        self.assertIn("Planned", text)

    def test_compacted_the_descriptions_of_the_stage_and_the_table_are_shown_if_they_fit(self):
        steps = [dict(label="Running", state="running", seconds=5.0, detail="What the table does")]
        calls = []

        def progress(width, description=None):
            calls.append(description)
            return rich.text.Text("the box")
        make = lambda description, width=90: boxes.box_text(dict(
            kind="startup", settings=settings_data(), nodes=[], steps=steps, progress=progress,
            stages=[dict(label="0", state="current", name="a", description=description)]), width=width)
        text = make("What the stage does")
        self.assertIn("What the stage does", text)
        self.assertEqual(["What the table does"], calls)  # inside the box
        self.assertNotIn("What the stage does", make("A long description " * 20))  # too long: not shown

    def test_the_description_is_inside_the_progress_box_in_a_few_rows(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        reporter = new_box(10, info=True)
        reporter.embedded_width, reporter.embedded_description = 60, "What it does " * 30
        console = rich.console.Console(width=60, force_terminal=False, file=io.StringIO())
        console.print(reporter.panel)
        lines = console.file.getvalue().splitlines()
        self.assertEqual(progress.DESCRIPTION_MAX_ROWS, sum("What it does" in line for line in lines), lines)
        self.assertIn("…", lines[progress.DESCRIPTION_MAX_ROWS])
        self.assertEqual("", lines[1 + progress.DESCRIPTION_MAX_ROWS].strip("│ "))  # one blank row below it
        reporter.embedded_width, reporter.embedded_description = None, None


class TestStageColors(unittest.TestCase):
    BRIGHT, DONE = "38;2;92;240;122", "38;2;46;139;67"

    def test_only_the_stage_that_runs_is_bright_green_and_the_texts_have_the_color_of_their_checkbox(self):
        found = [dict(label="0", state="done", seconds=4.0, name="make", description="Make it", fraction=1.0),
                 dict(label="1.1", state="done", seconds=4.0, name="a", description="First"),
                 dict(label="1.2", state="current", seconds=4.0, name="b", description="Second"),
                 dict(label="2", state="scheduled", seconds=None, name="plots", description="Plot it")]
        console = rich.console.Console(width=100, force_terminal=True, file=io.StringIO(), color_system="truecolor")
        console.print(boxes.stage_tree(found, now=0.0))
        lines = console.file.getvalue().splitlines()
        bright = [position for position, line in enumerate(lines) if self.BRIGHT in line]
        self.assertEqual(5, len(lines), lines)
        self.assertEqual([3], bright, lines)  # only the stage "1.2" (the group of it is bold)
        done = lines[0]
        self.assertGreaterEqual(done.count(self.DONE), 3, done)  # checkbox, name and description
        self.assertNotIn(self.DONE, lines[-1])


class TestDiscardedStages(unittest.TestCase):
    def test_the_stages_that_are_not_run_keep_the_theme_color_with_no_dim_nor_strike(self):
        found = [dict(label="1", state="current", seconds=4.0, name="b", description="Second"),
                 dict(label="2", state="discarded", seconds=None, name="plots", description="Plot it", fraction=0.4)]
        console = rich.console.Console(width=100, force_terminal=True, file=io.StringIO(), color_system="truecolor")
        console.print(boxes.stage_tree(found, now=0.0))
        lines = console.file.getvalue().splitlines()
        self.assertIn("plots", lines[-1])
        for sgr in ("\x1b[2m", "\x1b[9m", "\x1b[2;9m", "\x1b[9;2m"):
            self.assertNotIn(sgr, lines[-1])  # no dim nor strike


class TestSpinner(unittest.TestCase):
    def marks(self, now, live):
        found = [dict(label="0", state="done", seconds=1.0, name="a"), dict(label="1", state="current", name="b"),
                 dict(label="2", state="scheduled", name="c")]
        steps = [dict(label="T", state="running", seconds=1.0), dict(label="U", state="planned", seconds=None)]
        with mock.patch.object(boxes._AlignedRows, "clock", staticmethod(lambda: now)):
            console = rich.console.Console(width=60, force_terminal=False, file=io.StringIO())
            console.print(boxes.stage_tree(found, now=0.0, scroll=live))
            console.print(boxes.step_rows(steps, expanded=True, scroll=live))
            console.print(boxes.step_rows(steps, scroll=live))
            console.print(boxes.stage_rows(found, live=live))
        return [line.rstrip().lstrip(" ━─") for line in console.file.getvalue().splitlines()]  # without the padding and bar line

    def test_what_runs_has_the_dots_of_a_snake_that_turn_in_a_live_box_instead_of_an_empty_checkbox(self):
        first, second = self.marks(0.0, True), self.marks(0.1, True)
        self.assertEqual("☑", first[0][0])
        self.assertIn(first[1][0], boxes.SPINNER_FRAMES)
        self.assertNotEqual(first[1][0], second[1][0])
        self.assertEqual("☐", first[2][0])  # what is to come
        self.assertIn(first[3][0], boxes.SPINNER_FRAMES)  # the step that runs (expanded list)
        self.assertEqual("☐", first[4][0])
        self.assertIn(boxes.SPINNER_FRAMES[0], first[5])  # the compact rows too
        self.assertIn(boxes.SPINNER_FRAMES[0], first[6])

    def test_a_box_that_is_not_live_has_the_empty_checkbox(self):
        for line in self.marks(0.0, False):
            self.assertFalse(any(frame in line for frame in boxes.SPINNER_FRAMES), line)
        self.assertEqual("☐", self.marks(0.0, False)[1][0])


class TestScrolling(unittest.TestCase):
    LONG = "A long description of what the stage does, that needs more room than there is to be read"

    def lines(self, now, scroll=True, width=40):
        found = [dict(label="0", state="done", seconds=1.0, name="a", description=self.LONG),
                 dict(label="1", state="current", seconds=2.0, name="b", description=self.LONG)]
        with mock.patch.object(boxes._AlignedRows, "clock", staticmethod(lambda: now)):
            console = rich.console.Console(width=width, force_terminal=False, file=io.StringIO())
            console.print(boxes.stage_tree(found, now=0.0, scroll=scroll))
        return [line.rstrip()[2:] for line in console.file.getvalue().splitlines()]  # without the blank and the mark: it turns

    def test_the_description_of_the_current_stage_scrolls_if_it_does_not_fit_and_the_others_do_not(self):
        first = self.lines(0.0)
        self.assertTrue(first[0].endswith("…"), first)  # not the current stage: cut
        self.assertEqual(first[0].split("a  ")[1][:10], "A long des")
        self.assertIn("A long des", first[1])  # it waits at its start
        self.assertEqual(first[1], self.lines(1.9)[1])
        later = self.lines(5.0)
        self.assertNotEqual(first[1], later[1])
        self.assertEqual(first[0], later[0])
        self.assertNotIn("…", later[1])
        self.assertLessEqual(abs(len(first[1]) - len(later[1])), 1)  # the scrolled text may end in a blank

    def test_it_repeats(self):
        length = len(self.LONG) + boxes._AlignedRows.SCROLL_GAP
        period = (length / boxes._AlignedRows.SCROLL_SPEED) + boxes._AlignedRows.SCROLL_HOLD
        self.assertEqual(self.lines(1.0)[1], self.lines(1.0 + period)[1])
        self.assertEqual(self.lines(1.0)[1], self.lines(1.0 + 3 * period)[1])

    def test_a_description_that_fits_or_a_static_box_do_not_scroll(self):
        self.assertEqual(self.lines(0.0, scroll=False)[1], self.lines(5.0, scroll=False)[1])
        self.assertTrue(self.lines(5.0, scroll=False)[1].endswith("…"))
        self.assertEqual(self.lines(0.0, width=200)[1], self.lines(5.0, width=200)[1])


class TestDescriptions(unittest.TestCase):
    def test_a_table_is_described_by_its_attribute_or_the_first_line_of_its_own_docstring(self):
        class Plain(enb.Table):
            pass

        class Documented(enb.Table):
            """Compression ratio of each codec.

            More details that are not shown.
            """

        class Declared(Documented):
            description = "  What it   accomplishes  "

        self.assertIsNone(enb._console.steps.describe_table(Plain()))
        self.assertEqual("Compression ratio of each codec.", enb._console.steps.describe_table(Documented()))
        self.assertEqual("What it accomplishes", enb._console.steps.describe_table(Declared()))
        instance = Plain()
        instance.description = "Set on the instance"
        self.assertEqual("Set on the instance", enb._console.steps.describe_table(instance))

    def test_the_description_of_a_running_table_is_the_detail_of_its_step(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        enb._console.steps.STEPS.reset()
        self.addCleanup(enb._console.steps.STEPS.reset)

        class Documented(enb.Table):
            """Squares of the index."""

        enb._console.steps.STEPS.start(enb._console.steps.TABLE, "Documented",
                                       enb._console.steps.describe_table(Documented()))
        self.assertEqual("Squares of the index.", enb._console.steps.steps()[0]["detail"])

    def test_the_stages_have_the_first_line_of_their_docstring(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in (("s0_a.py", '"""Write the files.\n\nMore."""\n'), ("s1_b.py", "x = 1\n"),
                               ("s2_c.py", "def broken(:\n")):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as file:
                    file.write(text)
            stages = enb._console.plan.stage_plan({"ENB_STAGES": "s0_a.py,s1_b.py,s2_c.py", "ENB_STAGE": "s0_a.py"},
                                                  argv0=os.path.join(folder, "s0_a.py"))
        self.assertEqual(["Write the files.", None, None], [stage["description"] for stage in stages])

    def test_the_stages_show_their_description_in_the_theme_color_when_not_run(self):
        console = rich.console.Console(width=100, force_terminal=True, file=io.StringIO(), color_system="truecolor")
        console.print(boxes.stage_tree([dict(label="1", state="discarded", seconds=None, name="b",
                                             description="Does b.")]))
        self.assertIn("Does b.", console.file.getvalue())
        self.assertNotIn("38;2;112;112;112", console.file.getvalue())  # not the gray of before

class TestBetweenTables(unittest.TestCase):
    def test_the_layout_does_not_change_when_the_table_that_ran_is_done_and_the_next_has_not_started(self):
        """The rows of the tables keep their bars, times and columns (no bordered box, no other format) between two tables."""
        steps = [dict(label="A", state="done", seconds=1.3, kind="table")]
        stages = [dict(label="0", state="current", name="a")]
        calls = []

        def progress(width, description=None, body=False):
            calls.append(body)
            return rich.text.Text("body")
        text = boxes.box_text(dict(kind="startup", settings=settings_data(), nodes=[], steps=steps, stages=stages,
                                   expanded=True, progress=progress, table_row=lambda room: rich.text.Text("x" * room),
                                   table_name=None, save_bar=lambda width: rich.text.Text(" " * width)), width=90)
        self.assertIn("A", text)
        self.assertRegex(text, r"1\.3s ⏱ +│")  # the clock of the done table is at the right end
        self.assertNotIn("╭─ A", text)  # no bordered box
        self.assertEqual([True], calls)  # what the last table showed stays, as the body of the list

    def test_the_bar_of_the_stage_heading_starts_where_the_bars_of_the_tables_do_and_has_the_save_bar_at_the_right_end(self):
        steps = [dict(label="A", state="done", seconds=1.3, kind="table"),
                 dict(label="A much longer table name", state="running", seconds=2.0, kind="table"),
                 dict(label="C", state="planned", seconds=None, kind="table")]
        stages = [dict(label="0", state="current", name="a", seconds=3.0)]

        def render(save):
            def progress_box(width, description=None, body=False):
                return rich.text.Text("body")
            text = boxes.box_text(dict(kind="startup", settings=settings_data(), nodes=[], steps=steps, stages=stages,
                                       expanded=True, progress=progress_box, table_name=None,
                                       table_row=lambda room: rich.text.Text("─" * room),
                                       save_bar=save), width=110)
            lines = text.splitlines()
            heading = next(line for line in lines if "Current stage" in line)
            row = next(line for line in lines if "A much longer table name" in line)
            return heading, row
        heading, row = render(lambda width: rich.text.Text("Save in 4m12s".center(width, "-")))
        self.assertIn("Progress: 1/3 tables", heading)
        bar = lambda line: min(line.index(char) for char in "─━" if char in line)
        self.assertEqual(bar(row), bar(heading))  # the same column
        self.assertIn("Save in 4m12s", heading)
        self.assertTrue(heading.rstrip("│ ").endswith("-"), heading)  # over the time columns, at the right end
        heading_none, row_none = render(lambda width: None)  # its room is kept when it does not apply
        self.assertEqual(bar(row_none), bar(heading_none))
        self.assertNotIn("Save in", heading_none)

