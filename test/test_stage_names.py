#!/usr/bin/env python3
"""Stage scripts can be named s<x.y>_*.py or stage<x.y>_*.py, but not both in one project."""
__author__ = "Miguel Hernández-Cabronero"

import os
import tempfile
import unittest

import enb
import enb._cli.project


def touch(folder, *names):
    for name in names:
        with open(os.path.join(folder, name), "w", encoding="utf-8") as file:
            file.write("")


class TestStageNames(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_s_names(self):
        touch(self.folder, "s2_b.py", "s0_a.py", "s10_c.py", "s1.5_d.py", "common.py", "stages.py")
        self.assertEqual(["s0_a.py", "s1.5_d.py", "s2_b.py", "s10_c.py"],
                         [n for _, n in enb._cli.project.list_stages(self.folder)])

    def test_stage_names(self):
        touch(self.folder, "stage2_b.py", "stage0_a.py", "stage1.5_d.py", "util.py")
        stages = enb._cli.project.list_stages(self.folder)
        self.assertEqual(["stage0_a.py", "stage1.5_d.py", "stage2_b.py"], [n for _, n in stages])

    def test_mixing_both_is_an_error(self):
        touch(self.folder, "s0_a.py", "stage1_b.py")
        with self.assertRaisesRegex(ValueError, "mix"):
            enb._cli.project.list_stages(self.folder)

    def test_selectors_accept_both_prefixes(self):
        touch(self.folder, "stage0_a.py", "stage1_b.py", "stage1.5_c.py")
        stages = enb._cli.project.list_stages(self.folder)
        for selector in ("1", "s1", "stage1"):
            self.assertEqual(["stage1_b.py", "stage1.5_c.py"], [n for _, n in enb._cli.project.select_stages(stages, selector)])
        self.assertEqual(["stage0_a.py", "stage1_b.py"],
                         [n for _, n in enb._cli.project.select_stages(stages, "stage0-1")][:2])
        self.assertEqual(["stage1_b.py"], [n for _, n in enb._cli.project.select_stages(stages, "stage1_b")])

    def test_a_stage_is_selected_by_its_name_without_the_number(self):
        touch(self.folder, "s0_prepare.py", "s1_search.py", "s2_plot_search.py", "s3_report.py", "s4_report.py")
        stages = enb._cli.project.list_stages(self.folder)
        self.assertEqual(["s1_search.py"], [n for _, n in enb._cli.project.select_stages(stages, "search")])
        self.assertEqual(["s0_prepare.py"], [n for _, n in enb._cli.project.select_stages(stages, "prepare")])
        self.assertEqual(["s0_prepare.py"], [n for _, n in enb._cli.project.select_stages(stages, "prep")])
        with self.assertRaisesRegex(ValueError, r"3: s3_report.py, 4: s4_report.py"):
            enb._cli.project.select_stages(stages, "report")
        with self.assertRaisesRegex(ValueError, "No stage matches"):
            enb._cli.project.select_stages(stages, "unknown")

    def test_a_stage_runs_from_the_project_root_and_imports_its_modules(self):
        import subprocess
        import sys
        touch(self.folder)
        with open(os.path.join(self.folder, "common.py"), "w", encoding="utf-8") as file:
            file.write("VALUE = 42\n")
        with open(os.path.join(self.folder, "s0_stage.py"), "w", encoding="utf-8") as file:
            file.write("import os\nimport enb\nimport common\nprint('CWD', os.path.realpath(os.getcwd()), common.VALUE)\n")
        elsewhere = tempfile.mkdtemp()
        try:
            result = subprocess.run([sys.executable, os.path.join(self.folder, "s0_stage.py")], cwd=elsewhere,
                                    capture_output=True, text=True, timeout=300, check=False,
                                    env=dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(
                                        os.path.abspath(__file__)))))
        finally:
            os.rmdir(elsewhere)
        self.assertEqual(0, result.returncode, result.stderr[-1500:])
        self.assertIn(f"CWD {os.path.realpath(self.folder)} 42", result.stdout.replace("\x1b[0m", ""))

    def test_run_reports_the_mix_instead_of_failing(self):
        touch(self.folder, "s0_a.py", "stage1_b.py")
        self.assertEqual(1, enb._cli.project.run_project(project_dir=self.folder, dry_run=True))


if __name__ == '__main__':
    unittest.main()
