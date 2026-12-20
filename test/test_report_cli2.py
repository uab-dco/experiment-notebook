#!/usr/bin/env python3
"""Tests of the report commands that go through one engine (`enb report build` is what `enb run` uses: incremental, with the
state in `.enb-built`), the strict parsing of `enb report` and `enb init`, the shorthand and the project root."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/20"

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_all import options  # pylint: disable=unused-import

import enb
import enb.reports

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__)))
HAS_LATEX = bool(shutil.which("latexmk") or shutil.which("pdflatex"))
DOCUMENT = "\\documentclass{article}\\begin{document}%s\\end{document}\n"


def enb_cli(folder, *args):
    return subprocess.run([sys.executable, "-m", "enb", *args], cwd=folder, capture_output=True, text=True, timeout=300,
                          env=dict(os.environ, PYTHONPATH=ENB_ROOT, NO_COLOR="1"), check=False)


def write(folder, *path_and_text):
    *path, text = path_and_text
    full = os.path.join(folder, *path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as file:
        file.write(text)
    return full


class TestOneBuildEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def state(self, name="mine"):
        return enb.reports.read_built_state(os.path.join(self.folder, "report", name))

    @unittest.skipUnless(HAS_LATEX, "LaTeX is not installed")
    def test_build_is_incremental_writes_the_state_and_force_ignores_it(self):
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "a")
        result = enb_cli(self.folder, "report", "build", "--host", "mine")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual("built", self.state()["status"])
        self.assertTrue(self.state()["digest"])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "report", "mine", "main.pdf")))
        again = enb_cli(self.folder, "report", "build", "--host", "mine")
        self.assertIn("up to date", again.stdout)
        forced = enb_cli(self.folder, "report", "build", "--host", "--force", "mine")
        self.assertNotIn("up to date", forced.stdout)
        self.assertIn("main.pdf", forced.stdout)

    @unittest.skipUnless(HAS_LATEX, "LaTeX is not installed")
    def test_the_status_says_built_out_of_date_never_built_and_failed(self):
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "a")
        write(self.folder, "report", "other", "main.tex", DOCUMENT % "b")
        listing = enb_cli(self.folder, "report").stdout
        self.assertEqual(2, listing.count("never built"), listing)
        enb_cli(self.folder, "report", "build", "--host", "mine")
        listing = enb_cli(self.folder, "report").stdout
        self.assertRegex(listing, r"mine\s+your own\s+built \(PDF report/mine/main\.pdf\)")
        self.assertRegex(listing, r"other\s+your own\s+never built")
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "changed")
        self.assertRegex(enb_cli(self.folder, "report").stdout, r"mine\s+your own\s+out of date")
        # a document that does not compile is remembered as failed, until its sources change
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "\\undefinedmacro")
        result = enb_cli(self.folder, "report", "build", "--host", "mine")
        self.assertEqual(1, result.returncode)
        self.assertEqual("failed", self.state()["status"])
        self.assertRegex(enb_cli(self.folder, "report").stdout, r"mine\s+your own\s+failed")
        self.assertNotIn("up to date", enb_cli(self.folder, "report", "build", "--host", "mine").stdout)
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "fixed")
        self.assertRegex(enb_cli(self.folder, "report").stdout, r"mine\s+your own\s+out of date")
        self.assertEqual(0, enb_cli(self.folder, "report", "build", "--host", "mine").returncode)
        self.assertEqual("built", self.state()["status"])

    def test_the_old_state_file_without_a_status_is_still_read(self):
        folder = os.path.join(self.folder, "report", "mine")
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "a")
        write(self.folder, "report", "mine", "main.pdf", "pdf")
        manifest = dict(plots=[], tables=[])
        digest = enb.reports.inputs_digest("mine", self.folder, manifest)
        write(self.folder, "report", "mine", ".enb-built", json.dumps(dict(digest=digest, seconds=1, pdfs=["main.pdf"])))
        self.assertEqual(("built", [os.path.join(folder, "main.pdf")]), enb.reports.report_state("mine", self.folder, manifest))
        self.assertEqual((True, [os.path.join(folder, "main.pdf")]), enb.reports.is_up_to_date("mine", self.folder, manifest))

    def test_a_failed_state_is_never_up_to_date(self):
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "a")
        write(self.folder, "report", "mine", "main.pdf", "pdf")
        manifest = dict(plots=[], tables=[])
        enb.reports._write_built_state(  # pylint: disable=protected-access
            os.path.join(self.folder, "report", "mine"), enb.reports.inputs_digest("mine", self.folder, manifest), 1, [],
            status="failed")
        self.assertEqual(("failed", []), enb.reports.report_state("mine", self.folder, manifest))
        self.assertEqual((False, []), enb.reports.is_up_to_date("mine", self.folder, manifest))


if __name__ == '__main__':
    unittest.main()
