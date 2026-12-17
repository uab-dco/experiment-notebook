#!/usr/bin/env python3
"""Tests of the steps of a stage (tables, plots, custom code) and of the checklist that shows them."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/17"

import io
import types
import unittest
from unittest import mock

import rich.console

from test_all import options  # pylint: disable=unused-import

import enb
import enb._console.boxes as boxes
import enb._console.progress as progress
import enb._console.settings as settings
import enb._console.steps as steps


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
        self.assertEqual(["☑ A           ⏱ 1m01s", "☐ B            ⏱ 5.0s", "☐ plots of B           5 plots"],
                         [line.rstrip() for line in console.file.getvalue().splitlines()])

    def test_the_running_table_shows_the_time_expected_to_remain_after_a_plus(self):
        steps_ = [dict(self.STEPS[0]), dict(self.STEPS[1], remaining=24.0), dict(self.STEPS[2])]
        console = rich.console.Console(width=80, force_terminal=False, file=io.StringIO())
        console.print(boxes.step_rows(steps_, expanded=True))
        lines = [line.rstrip() for line in console.file.getvalue().splitlines()]
        self.assertTrue(lines[1].endswith("⏱ 5.0s +24s"), lines)
        self.assertNotIn("+", lines[0] + lines[2])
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
        self.assertIn("⏱ 1m01s", tall)
        self.assertIn("☑ A  ☐ B  ☐ plots of B", short)
        self.assertNotIn("⏱", short)


if __name__ == "__main__":
    unittest.main()
