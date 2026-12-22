#!/usr/bin/env python3
"""Unit tests for enb._console.hosted: one screen for a whole `enb run`.
"""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import io
import os
import sys
import tempfile
import unittest
from unittest import mock

import rich.console

from test_all import options  # pylint: disable=unused-import

import enb
import enb._console.hosted as hosted
import enb._console.screen as screen_module

ENTER, LEAVE = "\x1b[?1049h", "\x1b[?1049l"


class Terminal(io.StringIO):
    """A standard stream that says that it is a terminal."""

    def isatty(self):
        return True


class TestHostScreen(unittest.TestCase):
    def test_which_scripts_import_enb(self):
        for source, expected in (("import enb\n", True), ("import os, enb\n", True), ("    from enb.config import options\n", True),
                                 ("import enbridge\n# import enb\nprint('enb')\n", False), ("import os\n", False)):
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "s0_data.py")
                with open(path, "w") as script:
                    script.write(source)
                self.assertEqual(expected, hosted.imports_enb(path), source)

    def test_the_screen_is_taken_once_and_the_transcript_is_written_when_it_is_given_back(self):
        terminal = Terminal()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(sys, "__stdout__", terminal):
            host = hosted.HostScreen(os.path.join(folder, ".enb"))
            stdout, stderr = sys.stdout, sys.stderr
            self.assertTrue(host.enter())
            try:
                print_to = sys.stdout
                print_to.write("kept until the end\n")
                with open(host.path, "a") as stage:  # what a stage adds
                    stage.write("row of the stage\n")
                print_to.write("after the stage\n")
                self.assertNotIn("kept until the end", terminal.getvalue())
                status = host.run([sys.executable, "-c", "print('from a stage without enb')", ], folder)
                self.assertEqual(0, status)
                self.assertIn("from a stage without enb", terminal.getvalue())  # shown at once
            finally:
                host.leave()
            host.leave()
            self.assertEqual((stdout, stderr), (sys.stdout, sys.stderr))
            written = terminal.getvalue()
            self.assertEqual((1, 1), (written.count(ENTER), written.count(LEAVE)))
            after = written[written.index(LEAVE):]
            positions = [after.index(text) for text in ("kept until the end", "row of the stage", "after the stage",
                                                        "from a stage without enb")]
            self.assertEqual(sorted(positions), positions)
            self.assertFalse(os.path.exists(host.path))

    def test_a_stage_on_the_screen_of_enb_run_neither_takes_nor_gives_it(self):
        terminal = Terminal()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(sys, "__stdout__", terminal):
            path = os.path.join(folder, hosted.TRANSCRIPT_NAME)
            stdout, stderr = sys.stdout, sys.stderr
            hosted._Stage.transcript = path  # pylint: disable=protected-access
            stage = screen_module.Screen()
            try:
                stage.start()
                print("a row of the log")  # the streams of the stage are the log area
                stage.stop()
                sys.stdout.write("printed after the screen\n")
            finally:
                stage.stop()
                sys.stdout, sys.stderr = stdout, stderr
                if hosted._Stage.stream is not None:  # pylint: disable=protected-access
                    hosted._Stage.stream.close()  # pylint: disable=protected-access
                hosted._Stage.transcript = hosted._Stage.stream = None  # pylint: disable=protected-access
            self.assertNotIn(ENTER, terminal.getvalue())
            self.assertNotIn(LEAVE, terminal.getvalue())
            with open(path) as transcript:
                kept = transcript.read()
            self.assertIn("a row of the log", kept)
            self.assertIn("printed after the screen", kept)

    def test_a_box_written_after_the_screen_of_a_stage_goes_to_the_transcript(self):
        """The box that ends the run (stages and tables) is written after the screen of the last stage is stopped: it
        must reach the transcript that `enb run` writes at the end, and not the terminal under the screen of `enb run`."""
        terminal = Terminal()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(sys, "__stdout__", terminal):
            path = os.path.join(folder, hosted.TRANSCRIPT_NAME)
            stdout, stderr = sys.stdout, sys.stderr
            hosted._Stage.transcript = path  # pylint: disable=protected-access
            stage = screen_module.Screen()
            # The console of the last table, as in a real run: it writes to the terminal
            last_console = mock.patch.object(enb._console.progress.ConsoleReporter, "console",
                                             rich.console.Console(file=terminal, force_terminal=True))
            last_console.start()
            try:
                stage.start()
                stage.stop()
                enb._console.boxes.print_box(dict(kind="startup", title="enb", stages=[
                    dict(label="0", state="done", seconds=1.5, name="a stage", description=None, fraction=1.0)],
                    settings={}, nodes=[]), sys.stdout)
            finally:
                stage.stop()
                last_console.stop()
                sys.stdout, sys.stderr = stdout, stderr
                if hosted._Stage.stream is not None:  # pylint: disable=protected-access
                    hosted._Stage.stream.close()  # pylint: disable=protected-access
                hosted._Stage.transcript = hosted._Stage.stream = None  # pylint: disable=protected-access
            with open(path) as transcript:
                kept = transcript.read()
            self.assertIn("Stages", kept)
            self.assertNotIn("Stages", terminal.getvalue())


if __name__ == "__main__":
    unittest.main()
