#!/usr/bin/env python3
"""The help of every option can be shown (`-h` of any enb script), and the core requirements are complete."""
import os
import re
import unittest

import enb

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestOptionsHelp(unittest.TestCase):
    def test_help_of_every_option_can_be_formatted(self):
        parser = enb.config.options._argparser  # pylint: disable=protected-access
        self.assertGreater(len(parser._actions), 10)  # pylint: disable=protected-access
        for action in parser._actions:  # pylint: disable=protected-access
            if action.help:
                try:
                    action.help % dict(default=action.default, prog="x", dest=action.dest, type=None,
                                       choices=None, metavar=action.metavar)
                except (TypeError, ValueError, KeyError) as ex:
                    self.fail(f"The help of {action.option_strings} cannot be formatted by argparse "
                              f"(escape % as %%): {ex}")

    def test_the_whole_help_can_be_printed(self):
        import io
        parser = enb.config.options._argparser  # pylint: disable=protected-access
        self.assertIn("--ram_fraction", parser.format_help())

    def test_general_options_group_keeps_its_own_description(self):
        with open(os.path.join(ENB_ROOT, "enb", "config", "aoptions.py")) as source:
            text = source.read()
        self.assertRegex(text, r"@_singleton_cli\.property_class\(OptionsBase\)\nclass GeneralOptions")

    def test_core_requires_jinja2_for_the_latex_summaries(self):
        with open(os.path.join(ENB_ROOT, "setup.py")) as setup_file:
            self.assertIn('"jinja2"', setup_file.read())
        import pandas as pd
        self.assertIn("tabular", pd.DataFrame({"a": [1.0]}).style.format(precision=1).to_latex())


if __name__ == "__main__":
    unittest.main()
