#!/usr/bin/env python3
"""Tests of the stage checklist and of the box of the settings that stays below the progress of the tables."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/17"

import io
import os
import shutil
import tempfile
import unittest
from unittest import mock

import rich.console

from test_all import options  # pylint: disable=unused-import

from full_glyphs import setUpModule  # pylint: disable=unused-import
import enb
import enb._cli.project
import enb._console.boxes as boxes
import enb._console.plan as plan
import enb._console.settings as settings
import enb._console.progress as progress


class TestStagePlan(unittest.TestCase):
    ENVIRON = {plan.STAGES_VARIABLE: "s0_a.py,s1.5_b.py,s2_c.py,s10_d.py", plan.STAGE_VARIABLE: "s1.5_b.py"}

    def test_labels(self):
        self.assertEqual("3.4", plan.stage_label("s3.4_search.py"))
        self.assertEqual("12", plan.stage_label("/x/y/stage12_search.py"))
        self.assertIsNone(plan.stage_label("search.py"))

    def folder_with(self, names):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name in names:
            open(os.path.join(folder.name, name), "w").close()
        return folder.name

    def test_the_plan_of_enb_run_has_done_current_scheduled_and_discarded_stages(self):
        folder = self.folder_with(["s0_a.py", "s1.5_b.py", "s2_c.py", "s3_x.py", "s10_d.py", "notes.py"])
        environ = dict(self.ENVIRON, **{plan.STAGES_VARIABLE: "s0_a.py,s1.5_b.py,s2_c.py,s10_d.py"})
        found = plan.stage_plan(environ, os.path.join(folder, "s1.5_b.py"))
        self.assertEqual([("0", "done"), ("1.5", "current"), ("2", "scheduled"), ("3", "discarded"),
                          ("10", "scheduled")], [(stage["label"], stage["state"]) for stage in found])

    def test_many_discarded_stages_of_a_group_are_one_item(self):
        names = ["s2_a.py", "s3.1_a.py", "s3.2_a.py", "s3.3_a.py", "s3.4_a.py", "s4.1_a.py", "s4.2_a.py"]
        folder = self.folder_with(names)
        environ = {plan.STAGES_VARIABLE: "s3.4_a.py,s4.2_a.py", plan.STAGE_VARIABLE: "s3.4_a.py"}
        found = plan.stage_plan(environ, os.path.join(folder, "s3.4_a.py"))
        # 3.1, 3.2 and 3.3 are not all of group 3, 4.1 is alone in its group's discarded ones: shown one by one
        self.assertEqual([("2", "discarded"), ("3.1", "discarded"), ("3.2", "discarded"), ("3.3", "discarded"),
                          ("3.4", "current"), ("4.1", "discarded"), ("4.2", "scheduled")],
                         [(stage["label"], stage["state"]) for stage in found])
        folder = self.folder_with(["s3.1_a.py", "s3.2_a.py", "s3.3_a.py", "s4.1_a.py", "s4.2_a.py", "s5_a.py"])
        environ = {plan.STAGES_VARIABLE: "s5_a.py", plan.STAGE_VARIABLE: "s5_a.py"}
        found = plan.stage_plan(environ, os.path.join(folder, "s5_a.py"))
        self.assertEqual([("3", "discarded"), ("4.1", "discarded"), ("4.2", "discarded"), ("5", "current")],
                         [(stage["label"], stage["state"]) for stage in found])

    def test_the_variables_of_a_command(self):
        arguments = plan.plan_variables(["s0_a.py", "s1_b.py"], "s1_b.py")
        self.assertEqual(["-e", "ENB_STAGES=s0_a.py,s1_b.py", "-e", "ENB_STAGE=s1_b.py"], arguments)
        command = enb._cli.project.run_commands("/tmp/x", [(0.0, "s0_a.py"), (1.0, "s1_b.py")], "podman")
        self.assertIn("ENB_STAGES=s0_a.py,s1_b.py", command[1])
        self.assertIn("ENB_STAGE=s0_a.py", command[1])
        self.assertIn("ENB_STAGE=s1_b.py", command[2])

    def test_by_hand_the_others_are_discarded(self):
        folder = self.folder_with(["s2_c.py", "s10_d.py", "s1_b.py", "notes.py"])
        found = plan.stage_plan({}, os.path.join(folder, "s2_c.py"))
        self.assertEqual([("1", "discarded"), ("2", "current"), ("10", "discarded")],
                         [(stage["label"], stage["state"]) for stage in found])

    def test_a_script_that_is_not_a_stage_has_no_plan(self):
        self.assertEqual([], plan.stage_plan({}, "/work/analysis.py"))

    def test_the_checklist_styles(self):
        found = [dict(label="0", state="done", seconds=125.0), dict(label="1", state="current", seconds=61.0),
                 dict(label="2", state="scheduled"), dict(label="3", state="discarded")]
        text = boxes.stage_rows(found, now=0.0)
        self.assertEqual("☑ 0  ☐ 1  ☐ 2  ☐ 3", text.plain)  # compacted: no times
        styles = {text.plain[span.start:span.end]: str(span.style) for span in text.spans}
        self.assertEqual(boxes.STAGE_STYLES["done"], styles["☑ 0"])
        self.assertEqual(boxes.STAGE_STYLES["current"], styles["☐ 1"])
        self.assertNotIn("on ", styles["☐ 1"])
        self.assertNotIn("☐ 2", styles)  # the regular font: no style
        self.assertNotIn("☐ 3", styles)  # not run: the theme color too

    @staticmethod
    def text_of(renderable, width=80):
        console = rich.console.Console(width=width, force_terminal=False, file=io.StringIO())
        console.print(renderable)
        return [line.rstrip() for line in console.file.getvalue().splitlines()]

    def test_the_stages_are_a_tree_and_only_the_current_group_is_expanded_with_the_times_aligned(self):
        found = [dict(label="0", state="done", seconds=125.0, name="make_data"),
                 dict(label="1.1", state="done", seconds=60.0, name="a"),
                 dict(label="1.2", state="done", seconds=40.0, name="b"),
                 dict(label="2.1", state="done", seconds=10.0, name="c"),
                 dict(label="2.2", state="current", seconds=61.0, name="performance_runs"),
                 dict(label="2.3", state="scheduled", seconds=None, name="plots"),
                 dict(label="3", state="discarded", seconds=None, name=None, count=4)]
        # the number of stages of a group is in the column of the names; the checkbox and the number have a blank at each
        # side (also those of a group); the time of the stage that runs is not here, its stages have it
        self.assertEqual([" ☑ 0       ⏱ 2m05s  make_data",
                          " ☑ 1       ⏱ 1m40s  2 stages",
                          " ☐ 2",
                          "   ☑ 2.1   ⏱   10s  c",
                          "   ☐ 2.2            performance_runs",
                          "   ☐ 2.3            plots",
                          " ☐ 3                4 stages"], self.text_of(boxes.stage_tree(found, now=0.0)))

    @unittest.skipIf(os.name == "nt", "the stages run in a container, so enb run is not supported on Windows")
    def test_the_project_path_is_given_to_the_stage_and_is_the_title_of_the_box(self):
        variables = plan.plan_variables(["s1_a.py"], "s1_a.py", "/data/exp/../exp2")
        self.assertIn("ENB_PROJECT=/data/exp2", variables)
        self.assertNotIn("ENB_PROJECT", " ".join(plan.plan_variables(["s1_a.py"], "s1_a.py")))
        self.assertEqual("/data/exp2", plan.project_path({"ENB_PROJECT": "/data/exp2"}))
        self.assertEqual(os.getcwd(), plan.project_path({}))
        text = boxes.box_text(dict(kind="startup", settings=settings.current_dict(), nodes=[],
                                   project_path="/data/exp2"), width=60)
        self.assertTrue(text.startswith("╭─ enb @ /data/exp2 ─"), text)

    def test_the_checkbox_of_a_stage_that_runs_is_a_bar_filled_with_its_progress_and_the_time_is_that_of_the_done(self):
        found = [dict(label="0", state="done", seconds=4.2, name="a", fraction=1.0),
                 dict(label="1", state="current", seconds=95.0, name="b", fraction=0.5),
                 dict(label="2", state="scheduled", seconds=None, name="c", fraction=0.4),
                 dict(label="3", state="scheduled", seconds=None, name="d")]
        rows = self.text_of(boxes.stage_tree(found, now=0.0))
        self.assertIn("⏱ 4.2s", rows[0])
        self.assertNotIn("━", rows[0])
        self.assertNotIn("⏱", "".join(rows[1:]))  # the time of the stage that runs is next to the title of the list
        for row in rows[1:3]:  # the mark of a stage that runs, or that is partly stored, is a small bar
            self.assertIn("━", row)
            self.assertIn("─", row)
        self.assertEqual(" ☐ 3", rows[3][:4])
        self.assertNotIn("━", rows[3])

    def test_the_time_of_the_group_of_the_running_stage_is_not_shown(self):
        found = [dict(label="3.3", state="done", seconds=10.0, name="a"),
                 dict(label="3.4", state="current", seconds=5.0, name="b")]
        rows = self.text_of(boxes.stage_tree(found, now=0.0))
        self.assertEqual(" ☐ 3", rows[0].rstrip())
        self.assertIn("⏱ 10s", rows[1])

    def test_the_stage_name_comes_from_the_script_name(self):
        found = plan.stage_plan({plan.STAGES_VARIABLE: "s1_search.py,s2.5_make_plots.py,stage3_none.py",
                                 plan.STAGE_VARIABLE: "s1_search.py"}, "/nowhere/s1_search.py")
        self.assertEqual(["search", "make_plots", "none"], [stage["name"] for stage in found])
        self.assertEqual("search", plan.stage_title("/x/s1_search.py"))
        self.assertEqual("a_b", plan.stage_title("stage3.4_a_b.py"))

    def test_the_current_stage_is_bright_green_and_the_done_ones_a_darker_green_and_nothing_blinks(self):
        done, current = boxes.STAGE_STYLES["done"], boxes.STAGE_STYLES["current"]
        self.assertTrue(current.startswith("bold #"))
        self.assertNotEqual(done, current)
        rgb = lambda style: tuple(int(style[-6:][i:i + 2], 16) for i in (0, 2, 4))
        self.assertGreater(sum(rgb(current)), sum(rgb(done)))
        first = self.text_of(boxes.stage_tree([dict(label="0", state="current", seconds=None, name="a")], now=0.0))
        later = self.text_of(boxes.stage_tree([dict(label="0", state="current", seconds=None, name="a")], now=0.5))
        self.assertEqual(first, later)
        self.assertFalse(hasattr(boxes, "blink_style"))


class TestConfigurationBox(unittest.TestCase):
    DATA = dict(kind="startup", stages=[dict(label="0", state="done"), dict(label="1", state="current"), dict(label="2", state="discarded")], nodes=[])

    def data(self, **kwargs):
        return dict(self.DATA, settings=settings.current_dict(), **kwargs)

    def test_the_box_has_the_stages_and_the_machines_of_the_cluster(self):
        nodes = [dict(name="head", head=True, cpus=16, state="joined"),
                 dict(name="other", head=False, cpus=12, state="joining")]
        text = boxes.box_text(self.data(nodes=nodes), 100)
        self.assertNotIn("─ stages", text)  # no title in the border
        self.assertIn("☑ 0  ☐ 1  ☐ 2", text)
        self.assertNotIn("Cluster", text)  # the machines need no subtitle
        self.assertNotIn("2 machines", text)
        for heading in ("Stages",):
            self.assertIn(heading, text)
        self.assertNotIn("├", text)  # the sections are divided by their titles, not by lines
        self.assertIn("other", text)
        self.assertIn("joining", text)
        self.assertNotIn("cluster ·", boxes.box_text(self.data(nodes=nodes[:1]), 100))  # a single machine

    def test_the_dot_of_a_joined_machine_is_not_red(self):
        self.assertEqual("#3fb950", boxes.NODE_DOT_STYLES["joined"])
        nodes = [dict(name="head", head=True, cpus=16, state="joined"),
                 dict(name="other", head=False, cpus=12, state="error")]
        console = rich.console.Console(width=80, force_terminal=True, color_system="truecolor", file=io.StringIO())
        console.print(boxes._machines(nodes))  # pylint: disable=protected-access
        out = console.file.getvalue()
        dots = [style for style in ("38;2;63;185;80", "38;2;179;38;30") if style in out]
        self.assertEqual(2, len(dots))
        self.assertLess(out.index("38;2;63;185;80"), out.index("38;2;179;38;30"))
        dots = ["#3fb950", "#b3261e"]
        self.assertEqual(["#3fb950", "#b3261e"], dots)

    def test_the_box_follows_the_options(self):
        before = settings.current_dict()
        self.assertIs(before, settings.current_dict(), "not collected again if nothing changed")
        saved = settings.options.save_period
        try:
            settings.options.save_period = 1234.5
            self.assertEqual(1234.5, settings.current_dict()["persistence"]["save_period_s"])
        finally:
            settings.options.save_period = saved
        self.assertNotEqual(1234.5, settings.current_dict()["persistence"]["save_period_s"])


    def test_the_progress_draws_the_box_above_it_while_live_and_not_when_done(self):
        from test_progress import new_box  # pylint: disable=import-outside-toplevel
        box = new_box(10, info=True)
        box.progress.nodes = []
        console = rich.console.Console(width=110, force_terminal=False, file=io.StringIO(), record=True)
        below = progress._ConfigurationAbove(box)
        with mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                mock.patch.dict(os.environ, {plan.STAGES_VARIABLE: "s0_a.py,s1_b.py", plan.STAGE_VARIABLE: "s0_a.py"}), \
                mock.patch("sys.argv", ["/work/s0_a.py"]):
            console.print(below)
            live = console.export_text()
            self.assertIn("Node", live)
            self.assertNotIn("cpu limit", live)  # the limits are in the machines
            self.assertRegex(live, "[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏] 0")  # the stage that runs
            box.configuration_hidden = True
            console.file = io.StringIO()
            console.print(below)
            self.assertEqual("", console.file.getvalue())
        with mock.patch.object(settings, "live_box_is_shown", return_value=False):
            box.configuration_hidden = False
            console.file = io.StringIO()
            console.print(below)
            self.assertEqual("", console.file.getvalue())

    def test_the_static_box_is_not_written_when_the_progress_shows_it(self):
        settings._shown = False
        with mock.patch.object(settings, "live_box_is_shown", return_value=True), \
                mock.patch.object(enb._console.boxes, "log_box") as log_box:
            settings.show_once()
        log_box.assert_not_called()
        settings._shown = False
        with mock.patch.object(settings, "live_box_is_shown", return_value=False), \
                mock.patch.object(enb.logger, "is_wanted", return_value=True), \
                mock.patch.object(enb._console.boxes, "log_box") as log_box:
            settings.show_once()
        log_box.assert_called_once()
        self.assertIn("stages", log_box.call_args[0][0])
        settings._shown = False


if __name__ == "__main__":
    unittest.main()
