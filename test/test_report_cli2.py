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
import unittest.mock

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


class TestStrictCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.realpath(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_unknown_options_are_errors_for_report_and_init(self):
        for args in (("report", "-v"), ("report", "--version"), ("report", "list", "--bogus"),
                     ("report", "new", "report-latex", "zz", "--titel", "X"), ("init", "--bogus"), ("report", "--no-such")):
            result = enb_cli(self.folder, *args)
            self.assertEqual(2, result.returncode, args)
            self.assertIn("unrecognized arguments", result.stderr + result.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "report")))

    def test_a_flag_of_build_alone_is_a_build_but_the_unknown_ones_are_not(self):
        result = enb_cli(self.folder, "report", "--no-pdf")
        self.assertEqual(0, result.returncode)
        self.assertIn("nothing to build", result.stdout)

    def test_run_still_forwards_the_options_that_it_does_not_know(self):
        result = enb_cli(self.folder, "run", "--dry-run", "--some_script_option", "3")
        self.assertNotIn("unrecognized arguments", result.stderr + result.stdout)

    def test_an_unknown_word_is_an_error_with_a_suggestion_and_no_stage_runs(self):
        write(self.folder, "s1_marker.py", "open('ran', 'w').close()\n")
        write(self.folder, "report", "results", "main.tex", DOCUMENT % "a")
        for args, suggestion in ((("report", "lst"), "list"), (("report", "resutls"), "results"), (("report", "zzz"), None)):
            result = enb_cli(self.folder, *args)
            self.assertEqual(1, result.returncode, args)
            self.assertIn("unknown command or report", result.stdout)
            self.assertIn("Commands: new, build, list, check, kits, docs. Reports: results.", result.stdout)
            if suggestion:
                self.assertIn(f"did you mean {suggestion!r}", result.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "ran")))
        # a report of the project is the shorthand of build, with or without its folder prefix
        for word in ("results", "report/results"):
            self.assertEqual(0, enb_cli(self.folder, "report", "--no-pdf", word).returncode, word)
        os.remove(os.path.join(self.folder, "ran"))
        self.assertIn("unknown command or report", enb_cli(self.folder, "report", "nothere").stdout)
        self.assertIn("there is no report 'nothere'", enb_cli(self.folder, "report", "build", "nothere").stdout)
        self.assertIn("there is no report 'nothere'", enb_cli(self.folder, "report", "check", "nothere").stdout)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "ran")))  # the stages were not run to find it out

    def test_the_words_of_the_commands_and_names_with_spaces_are_not_names(self):
        for name in ("build", "help", "all", "list", "a b", "a\tb", "a\\b", "x/y"):
            with self.assertRaises(ValueError, msg=name):
                enb.reports.normalize_name(name)
            if "/" not in name and "\\" not in name:
                self.assertEqual(1, enb_cli(self.folder, "report", "new", "report-latex", name).returncode, name)
        self.assertEqual("report-latex_2", enb.reports.normalize_name("report-latex_2"))
        self.assertEqual("results", enb.reports.normalize_name("report/results"))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "report")))

    def test_a_filter_key_that_does_not_exist_says_which_ones_do(self):
        from enb import _report_keys
        for key in ("grp", "colour"):
            with self.assertRaises(_report_keys.ReferenceError) as context:
                _report_keys.parse_reference(f"perf:ratio[{key}=kind]")
            self.assertIn("unknown filter key", str(context.exception))
            self.assertIn("group, columns, type, analyzer, title", str(context.exception))
        # the old names are still read
        plot = dict(key="perf:ratio", stage="perf", title="t", group_by="codec", columns="a vs b", plot_type="Scatter",
                    figures=[], tables=[])
        for text in ("perf:ratio[group_by=codec]", "perf:ratio[column=a]", "perf:ratio[plot_type=scatter]",
                     "perf:ratio[group=codec,type=scatter,columns=b,analyzer=scat,title=T]"):
            self.assertEqual(["perf:ratio"], [p["key"] for p in _report_keys.resolve(text, [dict(plot, analyzer="Scatter")])], text)

    def test_the_cli_reports_a_wrong_filter_key(self):
        write(self.folder, "report", "results", "main.tex", DOCUMENT % "a")
        result = enb_cli(self.folder, "report", "list", "perf:*[grp=kind]")
        self.assertEqual(1, result.returncode)
        self.assertIn("unknown filter key 'grp'", result.stdout)


class TestProjectRoot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.realpath(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_the_root_is_the_first_folder_upward_with_report_or_stages(self):
        write(self.folder, "outer", "s1_a.py", "")
        deep = os.path.join(self.folder, "outer", "report", "mine", "sub")
        os.makedirs(deep)
        self.assertEqual(os.path.join(self.folder, "outer"), enb.reports.find_project_root(deep))
        write(self.folder, "outer", "inner", "report", "x", "main.tex", "")
        self.assertEqual(os.path.join(self.folder, "outer", "inner"),
                         enb.reports.find_project_root(os.path.join(self.folder, "outer", "inner", "report", "x")))
        self.assertEqual(os.path.join(self.folder, "outer"), enb.reports.find_project_root(os.path.join(self.folder, "outer")))

    def test_without_a_project_the_root_is_where_it_starts(self):
        nowhere = os.path.join(self.folder, "a", "b")
        os.makedirs(nowhere)
        with unittest.mock.patch("os.path.dirname", lambda path: path):  # the filesystem root is "reached" at once
            self.assertEqual(nowhere, enb.reports.find_project_root(nowhere))

    def test_the_commands_work_from_a_subfolder_of_the_project(self):
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "a")
        sub = os.path.join(self.folder, "report", "mine")
        listing = enb_cli(sub, "report")
        self.assertIn("project in " + self.folder, listing.stdout)
        self.assertRegex(listing.stdout, r"mine\s+your own\s+never built")
        self.assertEqual(0, enb_cli(sub, "report", "build", "--no-pdf", "mine").returncode)
        self.assertIn("1 reference", "1 reference " + enb_cli(sub, "report", "check").stdout)
        # a command that creates something uses the working dir as it is
        os.makedirs(os.path.join(self.folder, "elsewhere"))
        self.assertEqual(0, enb_cli(os.path.join(self.folder, "elsewhere"), "report", "new", "report-latex", "made").returncode)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "elsewhere", "report", "made", "main.tex")))


if __name__ == '__main__':
    unittest.main()
