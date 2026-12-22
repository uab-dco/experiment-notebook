#!/usr/bin/env python3
"""Tests for the directory options: nothing is left behind when they are checked.
"""
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

import enb
from enb.config import singleton_cli

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CREABLE_ACTIONS = (singleton_cli.WritableOrCreableDirAction, singleton_cli.ReadableOrCreableDirAction)


def tree(root):
    return sorted(str(p.relative_to(root)) for p in pathlib.Path(root).rglob("*"))


class TestCreableCheck(unittest.TestCase):
    def test_missing_parents_are_not_left_behind(self):
        for action in CREABLE_ACTIONS:
            with tempfile.TemporaryDirectory() as d:
                os.mkdir(os.path.join(d, "existing"))
                action.assert_valid_value(os.path.join(d, "existing", "a", "b", "c"))
                self.assertEqual(tree(d), ["existing"], action)

    def test_relative_path_going_up(self):
        previous_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "w", "cwd"))
            try:
                os.chdir(os.path.join(d, "w", "cwd"))
                for action in CREABLE_ACTIONS:
                    action.assert_valid_value(os.path.join("..", "..", "data", "missing", "..", "other", "leaf"))
                    self.assertEqual(tree(d), ["w", os.path.join("w", "cwd")], action)
            finally:
                os.chdir(previous_cwd)

    def test_below_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "file").touch()
            for action in CREABLE_ACTIONS:
                for path in (os.path.join(d, "file"), os.path.join(d, "file", "a", "b")):
                    with self.assertRaises(ValueError):
                        action.assert_valid_value(path)
            self.assertEqual(tree(d), ["file"])

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "root can write anywhere, and on Windows folders can always")
    def test_not_creable(self):
        with tempfile.TemporaryDirectory() as d:
            locked = os.path.join(d, "locked")
            os.mkdir(locked, mode=0o500)
            for action in CREABLE_ACTIONS:
                with self.assertRaises(ValueError):
                    action.assert_valid_value(os.path.join(locked, "a", "b"))
            self.assertEqual(tree(d), ["locked"])


class TestCommandLineTool(unittest.TestCase):
    def test_absolute_dir_outside_is_used_as_is_and_nothing_is_created(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as config_home:
            d = os.path.realpath(d)
            # Deep enough for a path relative to where enb is installed to stay inside d
            cwd = os.path.join(d, *["w"] * (ENB_ROOT.count(os.sep) + 2))
            os.makedirs(cwd)
            os.makedirs(os.path.join(d, "data"))
            target = os.path.join(d, "data", "s1", "persistence")
            before = tree(d)
            env = dict(os.environ, XDG_CONFIG_HOME=config_home,
                       PYTHONPATH=ENB_ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
            result = subprocess.run([sys.executable, "-m", "enb", "csv", "--persistence_dir", target],
                                    cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True)
            output = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout).replace("\n", "")
            self.assertIn(f"no persisted table found for {target!r}", output)
            self.assertEqual(tree(d), before)


if __name__ == "__main__":
    unittest.main()
