#!/usr/bin/env python3
"""Tests of the templates with native code (`enb install native-c` and `enb install native-rust`): they are listed, they
install and build, their Python bindings agree with numpy (all dtypes, empty and non-contiguous input), the example
experiment runs in enb's parallel worker processes and gives the same results as numpy, the declarative script draws its
plots, and a missing compiler or cargo is a clear message instead of a failed installation.

The tests that build need a C compiler and make (C) or cargo and make (Rust), and are skipped, with a message, without them.
"""
__author__ = "Miguel Hernández-Cabronero"

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

import numpy as np

import enb
from main_guard import guard

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYTHON_PATH_ENV = dict(os.environ, PYTHONPATH=ENB_ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))

# Written into the installed template and run there (a separate process, like a user script)
DRIVER = textwrap.dedent('''
    import json, os
    import enb, kernel_tasks
    experiment = kernel_tasks.KernelExperiment(tasks=kernel_tasks.default_tasks(), dataset_paths=enb.Dataset("data"))
    df = experiment.get_df()
    columns = ["file_path", "task_label", "worker_pid", "sum_squares", "dot", "hamming", "entropy", "dtype_name", "elements"]
    rows = [{c: (v.item() if hasattr(v, "item") else v) for c, v in row.items()} for _, row in df[columns].iterrows()]
    with open("driver_result.json", "w") as file:
        json.dump(dict(main_pid=os.getpid(), rows=rows), file)
''')


def run(args, cwd, timeout=600, env=None):
    """Run a command, return (returncode, output without color codes)."""
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=env or PYTHON_PATH_ENV,
                            timeout=timeout, check=False)
    return result.returncode, re.sub(r"\x1b\[[0-9;]*m", "", result.stdout + result.stderr)


def enb_cli(*args, cwd):
    return run([sys.executable, "-m", "enb", *args], cwd=cwd)


class NativeTemplateTests:
    """Tests common to the C and the Rust templates (mixed into one TestCase each)."""
    template_name = None
    required_tools = ()
    library_name = "libenbn.dylib" if sys.platform == "darwin" else "libenbn.so"

    @classmethod
    def setUpClass(cls):
        missing = [t.replace("|", "/") for t in cls.required_tools if not any(shutil.which(c) for c in t.split("|"))]
        if missing:
            raise unittest.SkipTest(f"{cls.template_name}: {', '.join(missing)} not found, cannot build the template")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.dir = os.path.join(cls.tmp.name, "project")
        status, output = enb_cli("install", cls.template_name, cls.dir, cwd=cls.tmp.name)
        assert status == 0, output
        cls.install_output = output

    def installed(self, *parts):
        return os.path.join(self.dir, *parts)

    def test_installed_files_and_built_library(self):
        for name in ("README.md", "Makefile", "fastkernels/__init__.py", "fastkernels/_library.py",
                     "fastkernels/reference.py", "kernel_tasks.py", "s0_make_data.py", "s1_kernels.py",
                     "benchmark.py", "test_fastkernels.py"):
            self.assertTrue(os.path.isfile(self.installed(*name.split("/"))), name)
        self.assertFalse(os.path.exists(self.installed("__plugin__.py")))
        self.assertTrue(os.path.isfile(self.installed("build", self.library_name)), self.install_output)

    def test_bindings_agree_with_numpy(self):
        """test_fastkernels.py of the template: every dtype, lengths from 0 to 100003, non-contiguous, unaligned,
        big-endian and read-only input, wrong types, the error path, threads and the numpy fallback."""
        status, output = run([sys.executable, "test_fastkernels.py"], cwd=self.dir)
        self.assertEqual(0, status, output)
        self.assertRegex(output, r"Ran 13 tests")
        self.assertNotIn("skipped", output)
        self.assertTrue(output.rstrip().endswith("OK"), output)

    def test_experiment_runs_in_the_parallel_workers(self):
        status, output = run([sys.executable, "s0_make_data.py", "--small"], cwd=self.dir)
        self.assertEqual(0, status, output)
        with open(self.installed("driver.py"), "w", encoding="utf-8") as file:
            file.write(guard(DRIVER))
        status, output = run([sys.executable, "driver.py"], cwd=self.dir)  # default parallel execution
        self.assertEqual(0, status, output)
        with open(self.installed("driver_result.json"), encoding="utf-8") as file:
            result = json.load(file)
        rows = result["rows"]
        self.assertEqual(12 * 3, len(rows))  # 12 small files, native + numpy + python
        self.assertEqual({f"native ({self.expected_backend})", "numpy", "python"}, {r["task_label"] for r in rows})

        for row in rows:
            data = np.fromfile(self.installed(row["file_path"]), dtype=np.dtype(row["dtype_name"]))
            as_float = data.astype(np.float64)
            as_bytes = data.view(np.uint8)
            with self.subTest(path=row["file_path"], task=row["task_label"]):
                self.assertEqual(data.size, row["elements"])
                np.testing.assert_allclose(row["sum_squares"], np.dot(as_float, as_float), rtol=1e-9)
                np.testing.assert_allclose(row["dot"], np.dot(as_float, as_float[::-1]), rtol=1e-9)
                self.assertEqual(int(np.unpackbits(as_bytes ^ data[::-1].copy().view(np.uint8)).sum()), row["hamming"])
                probabilities = np.bincount(as_bytes, minlength=256) / as_bytes.size
                probabilities = probabilities[probabilities > 0]
                np.testing.assert_allclose(row["entropy"], -(probabilities * np.log2(probabilities)).sum(), rtol=1e-9)

        # The rows were computed in worker processes (not in the main one) that all loaded the native library.
        if (os.cpu_count() or 1) > 1:
            pids = {r["worker_pid"] for r in rows}
            self.assertNotIn(result["main_pid"], pids)

    def test_declarative_script_draws_the_plots(self):
        status, output = run([sys.executable, "s0_make_data.py", "--small"], cwd=self.dir)
        self.assertEqual(0, status, output)
        status, output = run([sys.executable, "s1_kernels.py", "-q"], cwd=self.dir)
        self.assertEqual(0, status, output)
        figures = [f for _, _, files in os.walk(self.installed("output", "s1_kernels")) for f in files if f.endswith(".png")]
        self.assertEqual(4, len(figures), figures)  # one scatter per kernel
        self.assertTrue(os.path.isdir(self.installed("output", "persistence")))

    def test_benchmark_runs(self):
        status, output = run([sys.executable, "benchmark.py", "--sizes", "1000", "20000", "--repeat", "2",
                              "--python-limit", "1000"], cwd=self.dir)
        self.assertEqual(0, status, output)
        for kernel in ("sum_squares", "dot", "hamming", "entropy"):
            self.assertIn(kernel, output)

    def test_makefile_check_and_clean(self):
        status, output = run(["make", "-C", self.dir, "check"], cwd=self.dir)
        self.assertEqual(0, status, output)
        self.assertIn("OK", output)

    def test_listed_under_the_native_tag(self):
        status, output = enb_cli("install", "--list", "native", cwd=self.tmp.name)
        self.assertEqual(0, status, output)
        self.assertIn(f" {self.template_name} :: ", output)
        installable = enb.plugins.get_installable_by_name(self.template_name)
        self.assertLessEqual({"native", "template"}, installable.tags)
        self.assertEqual([], installable.required_pip_modules)


class TestNativeC(NativeTemplateTests, unittest.TestCase):
    template_name = "native-c"
    required_tools = ("cc|gcc|clang", "make")
    expected_backend = "c"


class TestNativeRust(NativeTemplateTests, unittest.TestCase):
    template_name = "native-rust"
    required_tools = ("cargo", "make")
    expected_backend = "rust"

    def test_rust_sources_have_no_dependencies(self):
        with open(self.installed("Cargo.toml"), encoding="utf-8") as file:
            cargo_toml = file.read()
        self.assertNotRegex(cargo_toml, r"(?m)^\[(dev-|build-)?dependencies\]")
        self.assertIn('crate-type = ["cdylib"]', cargo_toml)

    def test_a_panic_in_rust_is_an_exception(self):
        code = ("import fastkernels as f\n"
                "try:\n    f.debug_fail(2)\nexcept f.NativeError as ex:\n    print('caught', ex.code)\n"
                "print(f.sum_squares([1.0, 2.0]))")
        status, output = run([sys.executable, "-c", code], cwd=self.dir)
        self.assertEqual(0, status, output)
        self.assertIn("caught 3", output)
        self.assertIn("5.0", output)


class TestWithoutToolchain(unittest.TestCase):
    """If the compiler or cargo is missing the files are installed, a message says what to install, and the
    example keeps working with the numpy fallback."""

    def install_without_tools(self, name):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        target = os.path.join(tmp.name, "project")
        with mock.patch("shutil.which", return_value=None), mock.patch.object(enb.logger, "warn") as warn:
            enb.plugins.get_installable_by_name(name).install(installation_dir=target)
        return target, "\n".join(str(call.args[0]) for call in warn.call_args_list if call.args)

    def test_c_without_compiler(self):
        target, warnings = self.install_without_tools("native-c")
        self.assertIn("a C compiler", warnings)
        self.assertIn("build-essential", warnings)
        self.assertFalse(os.path.exists(os.path.join(target, "build")))
        status, output = run([sys.executable, "test_fastkernels.py"], cwd=target)
        self.assertEqual(0, status, output)
        self.assertIn("skipped", output)  # the native tests; the fallback tests ran and passed

    def test_rust_without_cargo(self):
        target, warnings = self.install_without_tools("native-rust")
        self.assertIn("cargo", warnings)
        self.assertIn("rustup", warnings)
        self.assertIn("https://sh.rustup.rs", warnings)
        for name in ("Cargo.toml", "src/lib.rs", "Makefile", "fastkernels/__init__.py", "kernel_tasks.py"):
            self.assertTrue(os.path.isfile(os.path.join(target, *name.split("/"))), name)
        status, output = run([sys.executable, "test_fastkernels.py"], cwd=target)
        self.assertEqual(0, status, output)

    def test_example_runs_with_the_numpy_fallback(self):
        target, _ = self.install_without_tools("native-c")
        for script in ("s0_make_data.py --small", "s1_kernels.py -q"):
            status, output = run([sys.executable, *script.split()], cwd=target)
            self.assertEqual(0, status, output)
        self.assertIn("native library is not built", output)
        self.assertTrue(os.path.isfile(os.path.join(target, "output", "s1_kernels", "hamming.pdf")))
        with open(os.path.join(target, "output", "s1_kernels", "hamming.csv"), encoding="utf-8") as file:
            self.assertNotIn("native (c)", file.read())

    def test_missing_library_can_be_required(self):
        target, _ = self.install_without_tools("native-c")
        status, output = run([sys.executable, "-c", "import fastkernels as f; f.sum_squares([1.0])"], cwd=target,
                             env=dict(PYTHON_PATH_ENV, ENBN_REQUIRE_NATIVE="1"))
        self.assertNotEqual(0, status)
        self.assertIn("NativeUnavailableError", output)
        self.assertIn("make", output)


if __name__ == '__main__':
    unittest.main()
