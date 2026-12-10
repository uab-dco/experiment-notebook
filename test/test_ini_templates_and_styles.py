#!/usr/bin/env python3
"""Tests of the short and full enb.ini templates and of the ieee plot style."""
import configparser
import os
import runpy
import re
import tempfile
import unittest

import matplotlib.pyplot as plt

import enb
import enb.render

CONFIG_DIR = os.path.join(enb.enb_installation_dir, "config")


class TestIniTemplates(unittest.TestCase):
    def test_short_template_is_short_commented_and_only_mentions_real_options(self):
        with open(os.path.join(CONFIG_DIR, "enb_ini_short.template")) as short_file:
            lines = short_file.read().splitlines()
        self.assertLess(len(lines), 80)
        full = configparser.ConfigParser(interpolation=None)
        full.read(os.path.join(CONFIG_DIR, "enb.ini"))
        full_keys = {key for section in full.sections() for key in full[section]}
        short_keys = set()
        for line in lines:
            if line.strip() and not line.startswith("#"):
                self.fail(f"Not commented out: {line!r}")
            match = re.match(r"^#\s+([a-z_]+)\s*=", line)
            if match:
                short_keys.add(match.group(1))
        self.assertGreater(len(short_keys), 15)
        self.assertFalse(short_keys - full_keys, f"Options that are not in the full enb.ini: {short_keys - full_keys}")

    def test_install_short_and_full(self):
        for name, shorter in (("enb.ini", True), ("enb.full.ini", False)):
            with tempfile.TemporaryDirectory() as tmp:
                enb.plugin.install(name, tmp, overwrite=True, automatic_import=False)
                with open(os.path.join(tmp, "enb.ini")) as installed:
                    text = installed.read()
                self.assertTrue(all(not line.strip() or line.startswith("#") for line in text.splitlines()))
                self.assertEqual(len(text.splitlines()) < 100, shorter, name)
                self.assertIn("enb.full.ini" if shorter else "Complete enb.ini", text)


class TestIeeeStyle(unittest.TestCase):
    def test_ieee_style_sets_the_inner_text(self):
        with plt.style.context([]):
            enb.render._apply_styles(["ieee"])  # pylint: disable=protected-access
            self.assertEqual(plt.rcParams["font.size"], 8)
            self.assertEqual(plt.rcParams["legend.fontsize"], 8)
            self.assertEqual(plt.rcParams["xtick.labelsize"], 8)
            self.assertEqual(plt.rcParams["font.family"], ["serif"])
            self.assertEqual(plt.rcParams["pdf.fonttype"], 42)

    def test_ieee_style_is_distributed(self):
        root = os.path.dirname(enb.enb_installation_dir)
        setup = runpy.run_path(os.path.join(root, "setup.py"), run_name="setup_functions")
        _, data = setup["packages_and_data"](setup["enb_files"](root))
        self.assertIn("mpl_styles/ieee", data["enb.config"])


if __name__ == "__main__":
    unittest.main()
