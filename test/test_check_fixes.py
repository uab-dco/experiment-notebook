#!/usr/bin/env python3
"""Tests of `enb check`: the fields of a table index are columns for the plots, and a report built by `enb report build`
is up to date for `enb check` too, whatever the number of stages that declare plots."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/20"

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

from test_all import options  # pylint: disable=unused-import
from main_guard import guard

import enb
import enb.reports
from enb import _stages

STAGE = '''
import enb


class T(enb.Table):
    @enb.tables.column_function("val")
    def set_val(self, index, row):
        row["val"] = float(index[1]) * 2


analysis = enb.Analysis(T(index=["system", "workers"]))
analysis.plot(enb.analysis.Line("workers", "val", group_by="system", name="%s"))
analysis.plot(enb.analysis.Scatter("workers", "val", name="%s_b"))
'''


class TestIndexFields(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="enb_checkfix_")
        self.addCleanup(shutil.rmtree, self.root, True)
        # the scripts run in another folder: enb must be found by an absolute path
        self.enb_parent = os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__)))
        patcher = unittest.mock.patch.dict(os.environ, PYTHONPATH=self.enb_parent)
        patcher.start()
        self.addCleanup(patcher.stop)

    def stage(self, name, plot):
        with open(os.path.join(self.root, name), "w") as file:
            file.write(guard(STAGE % (plot, plot)))

    def run_enb(self, *args, env=None):
        environment = dict(os.environ, **(env or {}))
        return subprocess.run([sys.executable, "-m", "enb", *args], cwd=self.root, env=environment, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)

    def test_a_checked_script_does_not_warn_that_get_df_was_never_called(self):
        self.stage("s1_a.py", "first")
        result = self.run_enb("check", "s1_a.py")
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertNotIn("never called", result.stdout)

    def test_the_index_fields_of_the_table_are_columns_of_the_plots(self):
        self.stage("s1_a.py", "first")
        result = self.run_enb("check", "s1_a.py")
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertNotIn("is not a column", result.stdout)

    def test_an_unknown_column_is_still_a_problem(self):
        with open(os.path.join(self.root, "s1_a.py"), "w") as file:
            file.write((STAGE % ("first", "first")).replace('Line("workers"', 'Line("nope"'))
        result = self.run_enb("check", "s1_a.py")
        self.assertNotEqual(0, result.returncode, result.stdout)
        self.assertIn("'nope' is not a column", result.stdout)

    def test_a_report_built_from_the_plots_of_several_stages_is_up_to_date_for_check(self):
        self.stage("s1_a.py", "first")
        self.stage("s2_b.py", "second")
        folder = os.path.join(self.root, "report", "doc")
        os.makedirs(folder)
        with open(os.path.join(folder, "main.tex"), "w") as file:
            file.write("\\documentclass{article}\\begin{document}\\enbgallery{*}\\end{document}\n")
        # what `enb report build` remembers: the digest of the plots of all the stages
        messages = []
        manifest = enb.reports.collect_manifest(self.root, messages=messages)
        self.assertGreaterEqual(len(manifest["plots"]), 4, messages)
        with open(os.path.join(folder, "main.pdf"), "w") as file:
            file.write("pdf")
        enb.reports._write_built_state(  # pylint: disable=protected-access
            folder, enb.reports.inputs_digest("doc", self.root, manifest), 1.0, [os.path.join(folder, "main.pdf")])
        result = self.run_enb("check")
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertIn("main.tex built (up to date)", result.stdout)
        self.assertNotIn("out of date", result.stdout)
        # a script alone, as `python s1_a.py` with ENB_CHECK=1, finds the plots of the others too
        alone = subprocess.run([sys.executable, "s1_a.py"], cwd=self.root, text=True, check=False,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               env=dict(os.environ, **{_stages.CHECK_ENV: "1"}))
        self.assertIn("main.tex built (up to date)", alone.stdout)

    def test_the_scripts_that_tell_their_plots_do_not_collect_them_again(self):
        old = os.environ.get(_stages.REPORT_MANIFEST_ENV)
        os.environ[_stages.REPORT_MANIFEST_ENV] = os.path.join(self.root, "none.json")
        try:
            self.assertIsNone(_stages._project_manifest(self.root))  # pylint: disable=protected-access
        finally:
            if old is None:
                del os.environ[_stages.REPORT_MANIFEST_ENV]
            else:
                os.environ[_stages.REPORT_MANIFEST_ENV] = old


if __name__ == "__main__":
    unittest.main()
