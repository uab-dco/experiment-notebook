#!/usr/bin/env python3
"""Tests of the help screens of the main `enb` command (enb/_cli/cli_help.py) and of `enb install`."""
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest

import enb.__main__ as enb_main
import enb._cli.cli_help
import enb

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def enb_cli(*args, cwd=None):
    env = dict(os.environ, PYTHONPATH=ENB_ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""), COLUMNS="80",
               NO_COLOR="1")
    code = "import sys; sys.argv[0] = 'enb'; from enb.__main__ import main; main()"
    return subprocess.run([sys.executable, "-c", code, *args], cwd=cwd, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, check=False)


def render(parser, width=80):
    buffer = io.StringIO()
    enb._cli.cli_help.show_help(parser, buffer)
    return buffer.getvalue()


def all_parsers(parser):
    yield parser
    for _, sub, _ in enb._cli.cli_help.subcommands(parser):
        yield from all_parsers(sub)


class TestFirstSentence(unittest.TestCase):
    def test_first_sentence(self):
        self.assertEqual("Run the stages", enb._cli.cli_help.first_sentence("run the stages. Then more text."))
        self.assertEqual("Use e.g. a name", enb._cli.cli_help.first_sentence("use e.g. a name. Next."))
        self.assertEqual("No dot", enb._cli.cli_help.first_sentence("no dot"))
        self.assertEqual("", enb._cli.cli_help.first_sentence(None))


class TestHelpScreens(unittest.TestCase):
    def setUp(self):
        self.parser = enb_main._get_cli_parser()

    def test_main_screen_has_categories_and_the_command_names(self):
        text = render(self.parser)
        for expected in ("Syntax: enb <command>", "Experiments", "Data and plugins", "Help", "run :", "install :",
                         "csv :", "clean :", "Examples", "enb install --list"):
            self.assertIn(expected, text)
        self.assertLess(text.index("Experiments"), text.index("Data and plugins"))
        self.assertNotIn("plugin :", text)  # the former command is not advertised
        # The colons of the commands are in one column
        columns = {line.index(" : ") for line in text.splitlines() if re.match(r"..\s+\w+ : ", line)}
        self.assertEqual(1, len(columns), text)

    def test_every_command_has_a_card_that_fits_80_columns(self):
        for parser in all_parsers(self.parser):
            text = render(parser)
            self.assertIn("Syntax: " + parser.prog, text, parser.prog)
            for line in text.splitlines():
                self.assertLessEqual(len(line), 80, (parser.prog, line))

    def test_run_card_describes_the_stage_selector_and_the_options(self):
        text = render(self.parser.run_parser)
        for expected in ("enb run [options] [stage] [script options]", "--dry-run", "--engine-opts", "x-y",
                         "--ssh_csv", "Examples"):
            self.assertIn(expected, text)

    def test_error_shows_a_box_and_the_card(self):
        buffer = io.StringIO()
        enb._cli.cli_help.show_error(self.parser.run_parser, "something is wrong", buffer)
        text = buffer.getvalue()
        self.assertIn("Error enb run", text)
        self.assertIn("something is wrong", text)
        self.assertIn("Syntax: enb run", text)


class TestCommandLine(unittest.TestCase):
    def test_bare_enb_shows_the_same_as_dash_h_and_exits_cleanly(self):
        bare, dash_h = enb_cli(), enb_cli("-h")
        self.assertEqual(0, bare.returncode, bare.stdout)
        self.assertEqual(0, dash_h.returncode, dash_h.stdout)
        self.assertEqual(bare.stdout, dash_h.stdout)
        self.assertIn("Syntax: enb <command>", bare.stdout)
        self.assertNotIn("Traceback", bare.stdout)

    def test_unknown_command_is_an_error_with_status_2(self):
        result = enb_cli("nonsense")
        self.assertEqual(2, result.returncode)
        self.assertIn("Error enb", result.stdout)
        self.assertIn("Syntax: enb <command>", result.stdout)

    def test_command_help_exits_cleanly(self):
        for args in (("run", "-h"), ("install", "-h"), ("csv", "-h"), ("clean", "-h"), ("show", "-h"),
                     ("help",)):
            result = enb_cli(*args)
            self.assertEqual(0, result.returncode, (args, result.stdout))
            self.assertIn("Syntax: enb", result.stdout)

    def test_install_list_and_the_deprecated_plugin_commands(self):
        with tempfile.TemporaryDirectory() as d:
            listed = enb_cli("install", "--list", "zstd", cwd=d)
            self.assertEqual(0, listed.returncode, listed.stdout)
            self.assertIn("zstd", listed.stdout)
            self.assertNotIn("deprecated", listed.stdout)
            former = enb_cli("plugin", "list", "zstd", cwd=d)
            self.assertEqual(0, former.returncode, former.stdout)
            self.assertIn("deprecated", former.stdout)
            self.assertIn("enb install --list", former.stdout)

    def test_install_without_a_name_is_an_error(self):
        result = enb_cli("install")
        self.assertEqual(2, result.returncode)
        self.assertIn("--list", result.stdout)


if __name__ == "__main__":
    unittest.main()
