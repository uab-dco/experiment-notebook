#!/usr/bin/env python3
"""Tests for enb._console.terminal."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import unittest

from enb._console import terminal


class TestColorSystem(unittest.TestCase):
    def test_a_terminal_with_true_color_gets_it(self):
        self.assertEqual("truecolor", terminal.color_system({"COLORTERM": "truecolor", "TERM": "screen"}))
        self.assertEqual("truecolor", terminal.color_system({"COLORTERM": "24bit", "TERM": "xterm"}))

    def test_tmux_and_screen_get_at_least_256_colors_not_the_16_of_their_term(self):
        self.assertEqual("256", terminal.color_system({"TERM": "screen"}))
        self.assertEqual("256", terminal.color_system({"TERM": "tmux"}))
        self.assertEqual("256", terminal.color_system({"TERM": "xterm", "TMUX": "/tmp/tmux-1000/default,1,0"}))

    def test_the_terminals_that_rich_knows_are_left_to_it(self):
        for term in ("xterm-256color", "screen-256color", "tmux-256color", "xterm-kitty"):
            self.assertEqual("auto", terminal.color_system({"TERM": term}), term)
        self.assertEqual("auto", terminal.color_system({"TERM": "xterm"}))
        self.assertEqual("auto", terminal.color_system({}))


if __name__ == "__main__":
    unittest.main()
