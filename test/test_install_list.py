#!/usr/bin/env python3
"""Tests for the output of `enb install --list`."""
__author__ = "Miguel Hernández-Cabronero"

import re
import subprocess
import sys
import unittest

import enb.plugins
import enb.plugins.installable


def listing(*args):
    """Run `enb install --list` with the given arguments and return its output without color codes."""
    result = subprocess.run([sys.executable, "-m", "enb", "install", "--list", *args],
                            capture_output=True, text=True, cwd="/tmp", timeout=300)
    return re.sub(r"\x1b\[[0-9;]*m", "", result.stdout + result.stderr)


class TestInstallList(unittest.TestCase):
    def test_default_shows_only_the_categories(self):
        output = listing()
        self.assertIn("compression", output)
        self.assertIn("template", output)
        self.assertNotIn("Ignoring import error", output)
        self.assertNotIn("Showing", output)
        self.assertNotIn(" :: ", output)  # no plugin is listed

    def test_v_lists_the_plugins_of_each_category_alphabetically(self):
        output = listing("-v")
        self.assertNotIn("Ignoring import error", output)
        sections = re.split(r"^(?=[a-z]+ \(\d+\): )", output, flags=re.M)
        sections = [s for s in sections if re.match(r"[a-z]+ \(\d+\): ", s)]
        self.assertGreaterEqual(len(sections), 3)
        for section in sections:
            names = re.findall(r"^ *(\S+) :: ", section, flags=re.M)
            self.assertTrue(names, section)
            self.assertEqual(sorted(names, key=str.lower), names)

    def test_old_tags_are_replaced_by_compression_and_template(self):
        tags = enb.plugins.installable.InstallableMeta.tag_to_installable
        enb.plugins.list_all_installables()
        for old in ("codec", "data compression", "image", "project"):
            self.assertNotIn(old, tags)
        self.assertIn("compression", tags)

    def test_old_names_still_work_as_a_filter(self):
        self.assertIn(" zip :: ", listing("codec"))
        self.assertIn(" zip :: ", listing("image"))


if __name__ == '__main__':
    unittest.main()
