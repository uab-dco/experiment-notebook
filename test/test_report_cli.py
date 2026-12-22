#!/usr/bin/env python3
"""Tests of the commands `enb report ...` and `enb init`: nothing is built without a report folder, `enb report new` takes any
name, `enb report <name>` is short for `build`, and `enb init` makes a project that has stages and documents to complete."""

import os
import subprocess
import sys
import tempfile
import unittest

from test_all import options  # pylint: disable=unused-import

import enb
import enb._cli.init_project

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__)))


def enb_cli(folder, *args):
    return subprocess.run([sys.executable, "-m", "enb", *args], cwd=folder, capture_output=True, text=True, timeout=300,
                          env=dict(os.environ, PYTHONPATH=ENB_ROOT, NO_COLOR="1"), check=False)


class TestReportCommands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_nothing_is_built_without_a_report_folder(self):
        for args in (("report",), ("report", "build"), ("report", "--no-pdf")):
            result = enb_cli(self.folder, *args)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn("enb report new", result.stdout)
        self.assertEqual([], [n for n in os.listdir(self.folder) if n == "report"])

    def test_new_takes_any_name_and_the_default_kit(self):
        result = enb_cli(self.folder, "report", "new", "my_results")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "report", "my_results", "main.tex")))
        result = enb_cli(self.folder, "report", "new", "slides-beamer", "talk_2027", "--title", "T")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "report", "talk_2027", "slides.tex")))
        # a kit name alone is not a name; an existing name is refused
        self.assertEqual(1, enb_cli(self.folder, "report", "new", "report-md").returncode)
        self.assertEqual(1, enb_cli(self.folder, "report", "new", "my_results").returncode)
        listing = enb_cli(self.folder, "report")
        self.assertIn("my_results", listing.stdout)
        self.assertIn("talk_2027", listing.stdout)
        self.assertIn("never built", listing.stdout)

    def test_a_name_is_short_for_build(self):
        enb_cli(self.folder, "report", "new", "mine")
        for args in (("report", "--no-pdf", "mine"), ("report", "build", "--no-pdf", "mine")):
            result = enb_cli(self.folder, *args)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(1, enb_cli(self.folder, "report", "--no-pdf", "no_such_report").returncode)

    def test_the_help_of_each_command(self):
        for command in ("new", "build", "list", "check", "kits", "docs"):
            result = enb_cli(self.folder, "report", command, "-h")
            self.assertEqual(0, result.returncode, command + result.stdout + result.stderr)
            self.assertIn(f"enb report {command}", result.stdout)
        self.assertIn("any names", enb_cli(self.folder, "report", "-h").stdout)


class TestInit(unittest.TestCase):
    def test_init_makes_stages_and_documents_and_keeps_what_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "new_project")
            created, skipped = enb._cli.init_project.init_project(target, title="Study", authors="A. B.")
            self.assertEqual([], skipped)
            for path in ("s0_data.py", "s1_experiment.py", ".gitignore", "report/results/main.tex",
                         "report/slides/slides.tex", "report/results/style/enbreport.cls", "report/results/report.ini"):
                self.assertTrue(os.path.exists(os.path.join(target, path)), path)
            with open(os.path.join(target, "report", "results", "style", "style.tex"), encoding="utf-8") as file:
                text = file.read()
            self.assertIn("Study", text)
            self.assertIn("To change the look", text)
            for script in ("s0_data.py", "s1_experiment.py"):
                with open(os.path.join(target, script), encoding="utf-8") as file:
                    compile(file.read(), script, "exec")
            # a second time nothing is overwritten
            with open(os.path.join(target, "s1_experiment.py"), "w", encoding="utf-8") as file:
                file.write("# mine\n")
            created, skipped = enb._cli.init_project.init_project(target)
            self.assertEqual([], created)
            self.assertIn("s1_experiment.py", skipped)
            with open(os.path.join(target, "s1_experiment.py"), encoding="utf-8") as file:
                self.assertEqual("# mine\n", file.read())

    def test_the_command_and_its_references_are_consistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = enb_cli(tmp, "init", "p")
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            project = os.path.join(tmp, "p")
            # the stages are run in check mode: the references of the documents are the plots that they declare
            os.makedirs(os.path.join(project, "datasets", "sample"), exist_ok=True)
            subprocess.run([sys.executable, "s0_data.py"], cwd=project, check=True, capture_output=True,
                           env=dict(os.environ, PYTHONPATH=ENB_ROOT))
            result = enb_cli(project, "report", "check")
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertNotIn("error", result.stdout.lower().replace("0 error(s)", ""), result.stdout)


if __name__ == '__main__':
    unittest.main()
