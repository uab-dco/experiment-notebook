#!/usr/bin/env python3
"""Tests of the default folders of a project: everything that the stages produce goes in `output/`, unless the project already
has the folders of the former layout, and the reports are in the folder of the `report_dir` option."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/19"

import os
import subprocess
import sys
import tempfile
import unittest

from test_all import options  # pylint: disable=unused-import

import enb


SCRIPT = """import os
import sys
import enb
o = enb.config.options
rel = lambda p: os.path.relpath(p, os.getcwd())
sys.stdout.write(" ".join(["LAYOUT", enb.output_layout, rel(o.persistence_dir), rel(o.plot_dir), rel(o.analysis_dir),
                           o.report_dir]) + "\\n")
"""


class TestOutputLayout(unittest.TestCase):
    def layout_of(self, *folders):
        """What a stage script of a project with these folders sees: (layout, persistence, plots, analysis, report_dir)."""
        with tempfile.TemporaryDirectory(prefix="enb_layout_") as project:
            for folder in folders:
                os.makedirs(os.path.join(project, folder))
            with open(os.path.join(project, "s1_stage.py"), "w") as script:
                script.write(SCRIPT)
            environment = dict(os.environ, PYTHONPATH=os.pathsep.join(
                [os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__)))]
                + [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]))
            done = subprocess.run([sys.executable, "s1_stage.py"], cwd=project, env=environment, capture_output=True, text=True,
                                  check=False)
            lines = [line for line in done.stdout.splitlines() if line.startswith("LAYOUT ")]
            self.assertTrue(lines, done.stdout + done.stderr)
            return tuple(path.replace(os.sep, "/") for path in lines[-1].split()[1:])

    def test_a_project_without_results_puts_them_all_in_the_output_folder(self):
        self.assertEqual(("output", "output/persistence", "output/s1_stage", "output/s1_stage", "report"), self.layout_of())
        self.assertEqual(("output", "output/persistence", "output/s1_stage", "output/s1_stage", "report"),
                         self.layout_of("datasets", "report"))

    def test_a_project_with_the_former_folders_keeps_them(self):
        for folder in ("persistence", "plots", "analysis"):
            self.assertEqual(("legacy", "persistence", f"plots/s1_stage", "analysis/s1_stage", "report"), self.layout_of(folder))

    def test_the_output_folder_wins_over_the_former_ones(self):
        self.assertEqual("output", self.layout_of("output", "plots")[0])


if __name__ == '__main__':
    unittest.main()
