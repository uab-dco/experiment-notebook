#!/usr/bin/env python3
"""The box that `enb run` shows while it prepares the first stage (enb/_cli/_runbox.py): one box for the container and
the machines, instead of a message per step."""
__author__ = "Miguel Hernández-Cabronero"

import io
import types
import unittest
from unittest import mock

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
        self.assertEqual(["building", "building, step 1/3: FROM python", "building, step 3/3: COPY . /x", "built"], seen)


if __name__ == "__main__":
    unittest.main()
