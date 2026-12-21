#!/usr/bin/env python3
"""Folders with the kits of the user: `enb report kits add|remove`, kept in the user enb.ini, and the example custom kits."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import enb
from enb import _report_kits as kits

PLUGIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "enb", "plugins", "template_custom_kits")


class TestKitsFolders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ini = os.path.join(self.tmp, "config", "enb.ini")
        for patcher in (mock.patch.object(kits, "user_ini_path", lambda: self.ini),
                        mock.patch.object(enb, "user_config_dir", os.path.join(self.tmp, "config"))):
            patcher.start()
            self.addCleanup(patcher.stop)
        before = enb.config.options.report_kits_dir
        enb.config.options.report_kits_dir = ""
        self.addCleanup(setattr, enb.config.options, "report_kits_dir", before)

    def make_kits(self, *names):
        base = os.path.join(self.tmp, "mine")
        for name in names:
            os.makedirs(os.path.join(base, name))
            with open(os.path.join(base, name, "kit.ini"), "w") as file:
                file.write("[kit]\nkind = report\nformat = latex\ndescription = mine\nmain = main.tex\n")
            with open(os.path.join(base, name, "main.tex"), "w") as file:
                file.write("\\documentclass{article}\n\\begin{document}x\\end{document}\n")
        return base

    def test_added_folders_are_kept_in_the_user_ini_and_their_kits_are_listed(self):
        base = self.make_kits("lab-report", "lab-slides")
        self.assertEqual(["lab-report", "lab-slides"], kits.add_kits_folder(base))
        self.assertEqual([base], kits.configured_kits_folders())
        with open(self.ini) as file:
            self.assertIn(f"[enb.config.options]\nreport_kits_dir = {base}", file.read())
        listed = {k.name: k for k in kits.list_kits()}
        self.assertEqual("user", listed["lab-report"].source)
        self.assertIn("report-latex", listed)  # those of enb stay
        self.assertEqual(listed["lab-slides"].folder, kits.find_kit("lab-slides").folder)
        kits.add_kits_folder(base)  # twice is the same
        self.assertEqual([base], kits.configured_kits_folders())
        self.assertTrue(kits.remove_kits_folder(base))
        self.assertFalse(kits.remove_kits_folder(base))
        self.assertNotIn("lab-report", {k.name for k in kits.list_kits()})

    def test_the_rest_of_the_user_ini_is_kept_and_a_folder_without_kits_is_refused(self):
        os.makedirs(os.path.dirname(self.ini))
        with open(self.ini, "w") as file:
            file.write("# mine\n[enb.config.options]\nselected_log_level = verbose\n[other]\na = 1\n")
        base = self.make_kits("one")
        kits.add_kits_folder(base)
        with open(self.ini) as file:
            text = file.read()
        self.assertIn("# mine", text)
        self.assertIn("selected_log_level = verbose", text)
        self.assertIn("[other]\na = 1", text)
        other = os.path.join(self.tmp, "second")
        os.makedirs(os.path.join(other, "k"))
        shutil.copy(os.path.join(base, "one", "kit.ini"), os.path.join(other, "k", "kit.ini"))
        shutil.copy(os.path.join(base, "one", "main.tex"), os.path.join(other, "k", "main.tex"))
        kits.add_kits_folder(other)  # a second one replaces the line, not a second line
        with open(self.ini) as file:
            self.assertEqual(1, file.read().count("report_kits_dir"))
        self.assertEqual([base, other], kits.configured_kits_folders())
        with self.assertRaises(ValueError):
            kits.add_kits_folder(self.tmp)  # no kit.ini inside any subfolder
        with self.assertRaises(ValueError):
            kits.add_kits_folder(os.path.join(self.tmp, "nothing"))

    def test_the_example_custom_kits_are_kits_with_a_style_folder_and_make_a_report(self):
        base = os.path.join(self.tmp, "examples")
        shutil.copytree(PLUGIN, base, ignore=shutil.ignore_patterns("__plugin__.py", "__pycache__"))
        self.assertEqual(["my-report", "my-report-md", "my-slides"], kits.add_kits_folder(base))
        for name in ("my-report", "my-report-md", "my-slides"):
            kit = kits.find_kit(name)
            self.assertTrue(os.path.isfile(os.path.join(kit.folder, "style", "logo.png")), name)
            folder = kits.new_report(kit, "n_" + name, self.tmp, title="T", authors="A")
            self.assertTrue(os.path.isfile(os.path.join(folder, kit.main)))
            self.assertTrue(os.path.isfile(os.path.join(folder, "style", "logo.png")))


if __name__ == "__main__":
    unittest.main()
