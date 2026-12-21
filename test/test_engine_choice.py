#!/usr/bin/env python3
"""Tests for the choice between the local pool and ray when ssh_cluster_csv_path changes after `import enb`.
Ray is replaced by a stand-in that runs each task when it is submitted.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/11"

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

import enb

FAKE_RAY = """
submitted = []

class ObjectRef:
    def __init__(self, value):
        self.value = value

def remote(*args, **kwargs):
    def wrap(function):
        def submit(*a, **k):
            submitted.append(function)
            return ObjectRef(function(*a, **k))

        class RemoteFunction:
            def __init__(self):
                self.remote = submit

            def options(self, **options_kwargs):
                return self
        return RemoteFunction()
    return wrap

def put(value):
    return value

def get(ids, **kwargs):
    return [ref.value for ref in ids]

def wait(ids, num_returns=1, timeout=None):
    return list(ids), []

def is_initialized():
    return True

def shutdown():
    pass
"""

SCRIPT = """
import sys
import enb
import ray

class Squares(enb.Table):
    def column_square(self, index, row):
        return index * index

enb.config.options.ssh_cluster_csv_path = {selected_after_import!r}
for ram_fraction in (0.9, 0):
    table = Squares(index="i", csv_support_path=f"persistence_{{ram_fraction}}.csv", ram_fraction=ram_fraction)
    assert list(table.get_df(target_indices=list(range(5)))["square"]) == [0, 1, 4, 9, 16]
sys.stdout.write(f"tasks submitted to ray: {{len(ray.submitted)}}\\n")
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "ray is only used on linux")
class TestOptionChangedAfterImport(unittest.TestCase):
    def run_script(self, selected_at_import, selected_after_import):
        """Run a script whose enb.ini has `selected_at_import` as cluster file, and that selects another value after
        importing enb. Return the number of tasks that it submitted to ray."""
        with tempfile.TemporaryDirectory() as project:
            os.makedirs(os.path.join(project, "fake", "ray"))
            with open(os.path.join(project, "fake", "ray", "__init__.py"), "w") as fake_file:
                fake_file.write(textwrap.dedent(FAKE_RAY))
            with open(os.path.join(project, "cluster.csv"), "w") as cluster_file:
                cluster_file.write("address,node_ip\nhead,127.0.0.1\nnode,127.0.0.9\n")
            if selected_at_import:
                with open(os.path.join(project, "enb.ini"), "w") as ini_file:
                    ini_file.write(f"[enb.config.options]\nssh_cluster_csv_path = {selected_at_import}\n")
            with open(os.path.join(project, "script.py"), "w") as script_file:
                script_file.write(SCRIPT.format(selected_after_import=selected_after_import))
            environment = dict(os.environ, ENB_CLUSTER_HEAD_IP="127.0.0.1", PYTHONPATH=os.pathsep.join(
                (os.path.join(project, "fake"), os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__))))))
            result = subprocess.run([sys.executable, "script.py", "--cpu_limit=2"], cwd=project, env=environment,
                                    capture_output=True, text=True, timeout=300)
            self.assertEqual(0, result.returncode, result.stdout[-3000:] + result.stderr[-3000:])
            return int(result.stdout.rsplit("tasks submitted to ray:", 1)[1].split()[0])

    def test_a_cluster_deselected_after_import_computes_in_the_local_pool(self):
        self.assertEqual(0, self.run_script("cluster.csv", None))

    def test_a_cluster_selected_after_import_computes_with_ray(self):
        self.assertEqual(10, self.run_script(None, "cluster.csv"))

    def test_the_selected_cluster_computes_with_ray(self):
        self.assertEqual(10, self.run_script("cluster.csv", "cluster.csv"))


if __name__ == '__main__':
    unittest.main()
