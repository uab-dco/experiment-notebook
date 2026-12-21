#!/usr/bin/env python3
"""Tests of the line that tells what the run waits for before the first table shows its progress."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/17"

import io
import os
import unittest
from unittest import mock

import rich.console

from test_all import options  # pylint: disable=unused-import

import enb
import enb._console.startup as startup


def setUpModule():
    # These tests are about what the full set of characters draws; the plain Windows console would get the basic one
    patcher = mock.patch.dict(os.environ, {"ENB_GLYPHS": "full"})
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class TestPhase(unittest.TestCase):
    def test_nothing_without_verbosity(self):
        with mock.patch.object(enb.logger, "is_wanted", return_value=False), \
                mock.patch.object(enb.logger, "debug") as debug:
            with startup.phase("Waiting") as item:
                item.update("Waiting more")
        debug.assert_not_called()
        self.assertEqual([], startup._stack)

    def test_without_a_terminal_the_text_is_logged_once_for_each_change(self):
        console = rich.console.Console(file=io.StringIO(), force_terminal=False)
        with mock.patch.object(enb.logger, "is_wanted", return_value=True), \
                mock.patch.object(enb.parallel._ray, "is_parallel_process", return_value=False), \
                mock.patch("rich.get_console", return_value=console), \
                mock.patch.object(startup, "_logged", set()), \
                mock.patch.object(enb.logger, "debug") as debug:
            with startup.phase("Waiting for the nodes (0 of 2)") as item:
                item.update("Waiting for the nodes (0 of 2)")
                item.update("Waiting for the nodes (1 of 2)")
        self.assertEqual(["Waiting for the nodes (0 of 2)...", "Waiting for the nodes (1 of 2)..."],
                         [call.args[0] for call in debug.call_args_list])
        self.assertEqual([], startup._stack)
        self.assertIsNone(startup._live)

    def test_a_text_is_logged_once_per_process_and_never_in_the_screen(self):
        import enb._console.screen as screen  # pylint: disable=import-outside-toplevel
        console = rich.console.Console(file=io.StringIO(), force_terminal=False)
        with mock.patch.object(enb.logger, "is_wanted", return_value=True), \
                mock.patch.object(enb.parallel._ray, "is_parallel_process", return_value=False), \
                mock.patch("rich.get_console", return_value=console), \
                mock.patch.object(startup, "_logged", set()), \
                mock.patch.object(enb.logger, "debug") as debug:
            for _ in range(3):  # one table after the other
                with startup.phase("Starting the parallel workers"):
                    pass
            self.assertEqual(1, debug.call_count)
            with mock.patch.object(screen.current(), "active", True):
                with startup.phase("Another wait"):
                    pass
            self.assertEqual(1, debug.call_count)

    def test_a_terminal_gets_a_line_that_goes_away(self):
        output = io.StringIO()
        console = rich.console.Console(file=output, force_terminal=True, width=80)
        with mock.patch.object(enb.logger, "is_wanted", return_value=True), \
                mock.patch.object(enb.parallel._ray, "is_parallel_process", return_value=False), \
                mock.patch("rich.get_console", return_value=console):
            with startup.phase("Starting ray") as item:
                self.assertIsNotNone(startup._live)
                item.update("Starting ray, still")
                startup._live.refresh()
                self.assertIn("Starting ray, still", output.getvalue())
            self.assertIsNone(startup._live)
            self.assertEqual([], startup._stack)

    def test_nested_phases_show_the_innermost(self):
        console = rich.console.Console(file=io.StringIO(), force_terminal=True, width=80)
        with mock.patch.object(enb.logger, "is_wanted", return_value=True), \
                mock.patch.object(enb.parallel._ray, "is_parallel_process", return_value=False), \
                mock.patch("rich.get_console", return_value=console):
            with startup.phase("outer"):
                with startup.phase("inner"):
                    self.assertIs(startup._stack[-1].text, "inner") if False else self.assertEqual(
                        "inner", startup._stack[-1].text)
                self.assertEqual(["outer"], [p.text for p in startup._stack])
                self.assertIsNotNone(startup._live)
            self.assertIsNone(startup._live)


if __name__ == "__main__":
    unittest.main()
