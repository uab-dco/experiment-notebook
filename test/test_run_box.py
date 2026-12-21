#!/usr/bin/env python3
"""The box that `enb run` shows while it prepares the first stage (enb/_cli/_runbox.py): one box for the container and
the machines, instead of a message per step."""
__author__ = "Miguel Hernández-Cabronero"

import io
import types
import sys
import unittest
from unittest import mock

from full_glyphs import setUpModule  # pylint: disable=unused-import
import enb
import enb._cli.project
import enb._cli._runbox as runbox
from test_boxes import RecorderCase


def cluster():
    nodes = [types.SimpleNamespace(address="hw", cpu_limit=None, ram_floor=0.2, pattern=".*"),
             types.SimpleNamespace(address="ssd", cpu_limit=8, ram_floor=None, pattern="a|b|c")]
    return types.SimpleNamespace(nodes=nodes, head_node=types.SimpleNamespace(cpu_limit=6, ram_floor=0.1, pattern=".*"))


class TestRunBox(RecorderCase):
    def test_the_data_has_the_head_first_and_the_nodes_as_configured(self):
        data = runbox.node_data(cluster())
        self.assertEqual([True, False, False], [node["head"] for node in data])
        self.assertEqual(["hw", "ssd"], [node["name"] for node in data[1:]])
        self.assertEqual([6, None, 8], [node["cpus"] for node in data])
        self.assertEqual([0.1, 0.2, None], [node["ram_floor"] for node in data])
        self.assertEqual([], runbox.node_data(None))

    def test_one_box_is_logged_when_the_stage_starts_without_a_terminal(self):
        recorder = self.recorder()
        box = runbox.RunBox("s1_a, s2_b", runbox.node_data(cluster()))
        box.shown = True
        box.start()  # the output of the tests is not a terminal
        box.update(container="building, step 2/9: RUN pip install")
        box.update(container="built", notes={"ssd": "does not answer"})
        self.assertEqual([], [m for m in recorder.messages if m.data])  # nothing yet
        box.finish()
        box.finish()  # once
        messages = [m for m in recorder.messages if m.data]
        self.assertEqual(1, len(messages))
        self.assertEqual("verbose", messages[0].level)
        self.assertEqual("run", messages[0].data["kind"])
        self.assertIn("container  built", messages[0].text)
        self.assertIn("does not answer", messages[0].text)
        self.assertIn("cluster · 3 machines", messages[0].text)

    def test_what_enb_run_does_is_a_row_of_the_box(self):
        recorder = self.recorder()
        box = runbox.RunBox("s1_a")
        box.shown = True
        box.start()
        box.say("the enb source in /x changed, updating the copy in /y")
        box.say("starting s1_a in the container...")
        box.finish()
        text = [m for m in recorder.messages if m.data][0].text
        self.assertIn("run        the enb source in /x changed", text)
        self.assertIn("run        starting s1_a in the container...", text)

    def test_nothing_is_shown_without_the_verbosity(self):
        recorder = self.recorder()
        box = runbox.RunBox("s1_a")
        box.shown = False
        box.start()
        box.update(container="built")
        box.finish()
        self.assertEqual([], [m for m in recorder.messages if m.data])

    def test_a_terminal_gets_the_box_redrawn_in_place(self):
        out = io.StringIO()
        console = enb._console.boxes.rich.console.Console(file=out, force_terminal=True, width=80, color_system=None)
        with mock.patch.object(runbox.rich.console, "Console", return_value=console):
            box = runbox.RunBox("s1_a")
            box.shown = True
            box.start()
            box.update(container="building")
            box.update(container="built")
            box.finish()
        text = out.getvalue()
        self.assertIn("container  building", text)
        self.assertIn("container  built", text)
        self.assertIn("\x1b[1A", text)  # the cursor goes back up to draw over the previous drawing
        self.assertTrue(box._finished)
        self.assertTrue(text.endswith("\x1b[1A\x1b[2K"), repr(text[-60:]))  # the last thing it does is erase the box

    def test_the_box_is_cleared_when_the_stage_starts_and_the_notes_are_logged(self):
        out = io.StringIO()
        console = enb._console.boxes.rich.console.Console(file=out, force_terminal=True, width=80, color_system=None)
        with mock.patch.object(runbox.rich.console, "Console", return_value=console), \
                mock.patch.object(enb.logger, "warn") as warn:
            box = runbox.RunBox("s1_a", nodes=[dict(name="hw", head=False, cpus=4, note=None)])
            box.shown = True
            box.start()
            box.update(notes={"hw": "does not answer"})
            box.finish()
        self.assertTrue(out.getvalue().endswith("\x1b[1A\x1b[2K"), repr(out.getvalue()[-80:]))  # erased
        warn.assert_called_once_with("enb cluster: hw does not answer.")


class TestBuildSteps(unittest.TestCase):
    def test_the_steps_of_the_build_go_to_the_box_not_to_messages(self):
        output = ["STEP 1/3: FROM python\n", "pip noise\n", "STEP 3/3: COPY . /x\n"]
        process = mock.MagicMock()
        process.__enter__.return_value = process
        process.stdout = iter(output)
        process.wait.return_value = 0
        box = runbox.RunBox("s1_a")
        box.shown = False
        seen = []
        original = box.update
        box.update = lambda **kwargs: (seen.append(kwargs.get("container")), original(**kwargs))[1]
        with mock.patch.object(enb._cli.project.subprocess, "Popen", return_value=process), \
                mock.patch.object(enb.logger, "verbose") as verbose:
            self.assertEqual(0, enb._cli.project.run_build(["build"], ".", box))
        verbose.assert_not_called()
        self.assertEqual(["building", "step 1/3: FROM python", "step 3/3: COPY . /x", "built"], seen)


class TestHardwareAndBuild(unittest.TestCase):
    def test_the_probe_output_is_parsed(self):
        from enb._cli import _runbox
        self.assertEqual(dict(cpus=16, ram=33_000_000_000, gpus=1), _runbox.parse_hardware("16\n33000000000\n1\n"))
        self.assertIsNone(_runbox.parse_hardware("bash: nproc: not found"))

    def test_the_machines_are_quantified(self):
        import enb._console.boxes as boxes
        node = dict(name="hw", head=False, cpus=None, ram_floor=0.2, datasets=".*", note=None,
                    hardware=dict(cpus=12, ram=33_000_000_000, gpus=1))
        self.assertEqual(("12 CPUs", "33 GB RAM, limit 80% · 1 GPU"), boxes.describe_hardware(node))
        self.assertEqual(("8 of 12 CPUs", "33 GB RAM, limit 80% · 1 GPU"),
                         boxes.describe_hardware(dict(node, cpus=8)))
        self.assertEqual(("all CPUs", "memory limit 80%"), boxes.describe_hardware(dict(node, hardware=None)))
        text = boxes.box_text(dict(kind="run", title="s1", container="built", container_progress=None,
                                   nodes=[dict(node, name="node-a", head=True), node]), 110)
        self.assertIn("33 GB RAM, limit 80% · 1 GPU", text)
        self.assertIn("12 CPUs", text)

    def test_the_build_has_a_bar_that_advances(self):
        import enb._console.boxes as boxes
        data = dict(kind="run", title="s1", container="step 3/12: RUN pip install", container_progress=0.25, nodes=[])
        text = boxes.box_text(data, 100)
        self.assertIn("━" * 6 + "─" * 18, text)
        self.assertIn(" 25%  step 3/12", text)
        data.update(container="built", container_progress=1.0)
        self.assertIn("━" * boxes.BUILD_BAR_WIDTH + " 100%  built", boxes.box_text(data, 100))

    def test_run_build_gives_the_box_the_progress_of_the_steps(self):
        from enb._cli import project, _runbox
        box = _runbox.RunBox("s1", [])
        box.shown = False
        seen = []
        original = box.update

        def record(**kwargs):
            seen.append(kwargs.get("progress"))
            original(**kwargs)

        box.update = record
        script = "print('STEP 1/4: FROM x'); print('STEP 2/4: RUN y'); print('STEP 3/4: RUN z'); print('STEP 4/4: COPY')"
        self.assertEqual(0, project.run_build([sys.executable, "-c", script], ".", box))
        self.assertEqual([0.0, 0.0, 0.25, 0.5, 0.75, 1.0], seen)


if __name__ == "__main__":
    unittest.main()
