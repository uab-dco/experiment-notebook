#!/usr/bin/env python3
"""Tests for `enb init` and `enb run` (enb/project.py). No container engine is needed: `run` is tested with --dry-run.
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest

import enb.project as project

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def plain(text):
    """Remove ANSI escapes and line breaks (the logger wraps lines)."""
    return re.sub(r"\x1b\[[0-9;]*m", "", text).replace("\n", "")


def enb_cli(*args, cwd):
    env = dict(os.environ, PYTHONPATH=ENB_ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    return subprocess.run([sys.executable, "-m", "enb", *args], cwd=cwd, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


class TestInit(unittest.TestCase):
    def test_init_creates_project(self):
        with tempfile.TemporaryDirectory() as d:
            result = enb_cli("init", cwd=d)
            self.assertEqual(result.returncode, 0, result.stdout)
            for rel in ("datasets", "persistence", "run/Containerfile", "run/dependencies.txt",
                        "analysis", "plots", "s0_analyze.py", f"datasets/{project.DUMMY_IMAGE_NAME}"):
                self.assertTrue(os.path.exists(os.path.join(d, rel)), rel)
            self.assertEqual(os.path.getsize(os.path.join(d, "datasets", project.DUMMY_IMAGE_NAME)), 64 * 64 * 2)
            with open(os.path.join(d, "run", "Containerfile")) as f:
                text = f.read()
            self.assertIn("dependencies.txt", text)
            self.assertIn("pip install", text)

    def test_init_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            enb_cli("init", cwd=d)
            path = os.path.join(d, "s0_analyze.py")
            with open(path, "w") as f:
                f.write("# mine\n")
            self.assertEqual(enb_cli("init", cwd=d).returncode, 0)
            with open(path) as f:
                self.assertEqual(f.read(), "# mine\n")

    def test_dummy_script_runs(self):
        with tempfile.TemporaryDirectory() as d:
            enb_cli("init", cwd=d)
            env = dict(os.environ, PYTHONPATH=ENB_ROOT)
            result = subprocess.run([sys.executable, "s0_analyze.py"], cwd=d, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn("size_bytes", result.stdout)
            self.assertIn("8192", result.stdout)


class TestRun(unittest.TestCase):
    def test_run_command_is_unbuffered(self):
        commands = project.run_commands("/tmp/x", [(0.0, "s0_a.py")], "podman", ["--opt"])
        self.assertIn("PYTHONUNBUFFERED=1", commands[1])
        self.assertEqual(commands[1][-2:], ["s0_a.py", "--opt"])

    def test_no_engine_message_lists_requirements(self):
        with tempfile.TemporaryDirectory() as d:
            enb_cli("init", cwd=d)
            env = dict(os.environ, PYTHONPATH=ENB_ROOT, PATH=os.path.dirname(sys.executable),
                       ENB_CONTAINER_ENGINE="")
            result = subprocess.run([sys.executable, "-m", "enb", "run"], cwd=d, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.assertNotEqual(result.returncode, 0)
            text = plain(result.stdout)
            self.assertIn("Neither podman nor docker", text)
            self.assertIn("Python:", text)
            self.assertIn("pip packages", text)
            self.assertIn("numpy==", text)

    def test_stage_order_is_numeric(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("s10_c.py", "s2_b.py", "s1.5_x.py", "s0_a.py", "notastage.py", "s3.py"):
                open(os.path.join(d, name), "w").close()
            self.assertEqual([n for _, n in project.list_stages(d)], ["s0_a.py", "s1.5_x.py", "s2_b.py", "s10_c.py"])

    def test_select_stages(self):
        stages = [(0.0, "s0_a.py"), (1.5, "s1.5_x.py")]
        self.assertEqual(project.select_stages(stages, "1.5"), [(1.5, "s1.5_x.py")])
        self.assertEqual(project.select_stages(stages, "0"), [(0.0, "s0_a.py")])
        self.assertEqual(project.select_stages(stages, "some/dir/s0_a.py"), [(0.0, "s0_a.py")])
        self.assertEqual(project.select_stages(stages, "s0_a"), [(0.0, "s0_a.py")])
        self.assertEqual(project.select_stages(stages), stages)
        with self.assertRaises(ValueError):
            project.select_stages(stages, "7")

    def test_run_dry_run_creates_container_if_missing(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            open(os.path.join(d, "s1_b.py"), "w").close()
            result = enb_cli("run", "--dry-run", cwd=d)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertTrue(os.path.isfile(os.path.join(d, "run", "Containerfile")))
            self.assertLess(result.stdout.index("s0_a.py"), result.stdout.index("s1_b.py"))
            single = enb_cli("run", "1", "--dry-run", cwd=d)
            self.assertIn("s1_b.py", single.stdout)
            self.assertNotIn("s0_a.py", single.stdout.split("build")[-1])
            with_args = enb_cli("run", "--dry-run", "1", "--alpha", "x y", "-v", cwd=d)
            self.assertEqual(with_args.returncode, 0, with_args.stdout)
            self.assertIn("s1_b.py --alpha 'x y' -v", plain(with_args.stdout))
            self.assertNotEqual(enb_cli("run", "9", "--dry-run", cwd=d).returncode, 0)


if __name__ == '__main__':
    unittest.main()
