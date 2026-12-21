#!/usr/bin/env python3
"""The characters drawn in terminals that cannot show them all (Linux console, old Windows console)."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import ast
import io
import os
import pathlib
import unittest
from unittest import mock

import rich.console

import test_all  # noqa: F401  (the same settings as the rest of the tests)
from enb._console import terminal

#: What the Linux console (and, but for the last ones, the code page 437) shows
BASIC = set("·…←↑→↓≈−─│═┊┌┐└┘├┤┬┴┼░▒█■•µá")


def drawn_characters():
    """The non-ASCII characters of the texts of the modules that draw in the terminal."""
    root = pathlib.Path(__file__).resolve().parent.parent / "enb"
    paths = [*(root / "_console").glob("*.py"), *(root / "_cli").glob("*.py")]
    return {char for path in paths for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Constant) and isinstance(node.value, str) for char in node.value if ord(char) > 127}


class TestGlyphs(unittest.TestCase):
    def test_the_level_is_deduced_from_the_terminal(self):
        def level(environ, encoding="utf-8", windows=False):
            return terminal.glyphs(environ, encoding, windows)

        self.assertEqual("full", level({"TERM": "xterm-kitty"}))
        self.assertEqual("basic", level({"TERM": "linux"}))
        self.assertEqual("ascii", level({"TERM": "xterm"}, encoding="ascii"))
        self.assertEqual("basic", level({}, windows=True))
        self.assertEqual("full", level({"WT_SESSION": "1"}, windows=True))
        self.assertEqual("full", level({"TERM": "linux", "ENB_GLYPHS": "full"}))
        self.assertEqual("ascii", level({"ENB_GLYPHS": "ascii"}))

    def test_all_that_enb_draws_has_a_replacement_that_the_basic_terminals_show(self):
        for char in sorted(drawn_characters()):
            with self.subTest(char=char, code=hex(ord(char))):
                basic = terminal.translate(char, "basic")
                self.assertEqual(1, len(basic))
                self.assertTrue(ord(basic) < 128 or basic in BASIC, basic)
                self.assertTrue(terminal.translate(char, "ascii").replace("á", "a").isascii())

    def test_the_console_writes_only_what_the_terminal_shows(self):
        output = io.StringIO()
        with mock.patch.dict(os.environ, {"ENB_GLYPHS": "ascii"}):
            terminal.console(file=output, width=40, color_system=None).print("╭─ ━━ ▁▇ ⠋ ⏱ 5s")
        self.assertEqual("+- ## _' |   5s\n", output.getvalue())

    def test_a_terminal_that_shows_everything_gets_a_normal_console(self):
        with mock.patch.dict(os.environ, {"ENB_GLYPHS": "full"}):
            self.assertIs(rich.console.Console, type(terminal.console()))


if __name__ == "__main__":
    unittest.main()
