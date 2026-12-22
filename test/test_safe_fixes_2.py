#!/usr/bin/env python3
"""Tests of fixes in the declarative interface (get_df wrapper, exit hooks, validation of options), in the LaTeX table
of the joint analyzer, in `python -m enb` and in the handling of SystemExit in column functions."""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/08"

import copy
import datetime
import glob
import os
import pickle
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

import pandas as pd

import enb
from main_guard import guard

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_python(folder, *args, text=None, timeout=600):
    """Run `python <args>` in `folder`, after writing `text` (if given) as script.py."""
    if text is not None:
        with open(os.path.join(folder, "script.py"), "w", encoding="utf-8") as file:
            file.write(guard(text))
    return subprocess.run([sys.executable, *args], cwd=folder, capture_output=True, text=True, timeout=timeout,
                          env=dict(os.environ, PYTHONPATH=ENB_ROOT), check=False)


class WithDataset(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name
        for name, size in (("a.raw", 30), ("b.raw", 40), ("c.raw", 50)):
            path = os.path.join(self.folder, "datasets", name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as file:
                file.write(os.urandom(size))

    def tearDown(self):
        self.tmp.cleanup()


TABLE = """
import os, pickle, enb

class T(enb.Table):
    def column_size(self, index, row):
        return os.path.getsize(index)

table = T(dataset=enb.Dataset("datasets"))
"""


class TestGetDfWrapper(WithDataset):
    def test_positional_and_keyword_forms_are_forwarded(self):
        result = run_python(self.folder, "script.py", text=TABLE + """
df = table.get_df()
print("plain", len(df))
print("positional", len(table.get_df(None, True)))
print("fill_none", len(table.get_df(None, False)))
print("all", len(table.get_df(fill=False, all=True)))
print("overwrite_positional", len(table.get_df(None, True, True)))
""")
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        for line in ("plain 3", "positional 3", "fill_none 3", "all 3", "overwrite_positional 3"):
            self.assertIn(line, result.stdout)

    def test_the_remembered_table_is_the_last_complete_one_and_does_not_travel(self):
        result = run_python(self.folder, "script.py", text=TABLE + """
first = table.get_df()
assert table._enb_last_df is first
assert b"_enb_last_df" not in pickle.dumps(table), "the remembered table is pickled"
assert not hasattr(pickle.loads(pickle.dumps(table)), "_enb_last_df")
second = table.get_df(overwrite=True)
assert table._enb_last_df is second, "stale after overwrite"
table.get_df(None, False)
assert table._enb_last_df is second, "a call with fill=False must not replace it"

class Filtering(T):
    def get_df(self, *args, **kwargs):
        return super().get_df(*args, **kwargs).iloc[:1]

filtering = Filtering(dataset=enb.Dataset("datasets"))
assert len(filtering.get_df()) == 1
assert len(enb.Analysis(filtering).df) == 1, "the table of the get_df of the subclass is the one to plot"
print("fine")
""")
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertIn("fine", result.stdout)


class TestExitHooks(WithDataset):
    def test_nothing_is_drawn_when_unittest_ends(self):
        with open(os.path.join(self.folder, "test_fixture.py"), "w", encoding="utf-8") as file:
            file.write(textwrap.dedent("""
                import unittest, pandas as pd, enb
                class Fixture(unittest.TestCase):
                    def test_declares_a_plot(self):
                        analysis = enb.Analysis(df=pd.DataFrame({"a": [1, 2, 3], "b": [1, 4, 9]}))
                        analysis.plot(enb.analysis.Scatter("a", "b"))
                        self.assertEqual(1, len(analysis.plots))
                """))
        result = run_python(self.folder, "-m", "unittest", "test_fixture")
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertEqual([], glob.glob(os.path.join(self.folder, "output", "**", "*.png"), recursive=True))

    def test_a_table_computed_at_exit_leaves_no_lock_behind(self):
        result = run_python(self.folder, "script.py", text=TABLE + """
analysis = enb.Analysis(table)
analysis.plot(enb.analysis.Histogram("size"))
""")
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertTrue(glob.glob(os.path.join(self.folder, "output", "**", "*.png"), recursive=True))
        self.assertTrue(glob.glob(os.path.join(self.folder, "output", "persistence", "T.parquet", "*.parquet")))
        self.assertEqual([], glob.glob(os.path.join(self.folder, "output", "persistence", "**", "*.lock"), recursive=True))


class TestDeclaration(unittest.TestCase):
    def test_options_that_the_plot_decides_are_refused(self):
        analysis = enb.Analysis(df=pd.DataFrame({"a": [1., 2.], "g": ["x", "y"]}))
        analysis.done = True
        for option, value in (("selected_render_modes", ["hbar"]), ("column_to_properties", {})):
            with self.assertRaises(ValueError) as context:
                analysis.plot(enb.analysis.Boxplot("a", group_by="g", **{option: value}))
            self.assertIn(option, str(context.exception))
            self.assertIn("cannot be given", str(context.exception))
        with self.assertRaises(ValueError):
            analysis.plot(enb.analysis.Boxplot("a", output_plot_path="x.pdf"))
        self.assertEqual([], analysis.plots)

    def test_an_analysis_is_not_copied_and_what_workers_get_says_so(self):
        analysis = enb.Analysis(df=pd.DataFrame({"a": [1., 2.]}))
        analysis.done = True
        for function in (copy.copy, copy.deepcopy):
            with self.assertRaises(TypeError):
                function(analysis)
        stand_in = pickle.loads(pickle.dumps(analysis))
        with self.assertRaises(AttributeError) as context:
            stand_in.plots  # pylint: disable=pointless-statement
        self.assertIn("worker", str(context.exception))


class TestMetadata(unittest.TestCase):
    def test_no_since_date_is_in_the_future(self):
        today = datetime.date.today()
        found = []
        for folder in ("enb", "test"):
            for path in glob.glob(os.path.join(ENB_ROOT, folder, "**", "*.py"), recursive=True):
                with open(path, encoding="utf-8", errors="replace") as file:
                    match = re.search(r'^__since__ = "(\d{4})/(\d\d)/(\d\d)"', file.read(), re.MULTILINE)
                if match and datetime.date(*map(int, match.groups())) > today:
                    found.append(path)
        self.assertEqual([], found)

    def test_python_requires_matches_the_documentation(self):
        with open(os.path.join(ENB_ROOT, "enb", "config", "enb.ini"), encoding="utf-8") as file:
            self.assertRegex(file.read(), r"(?m)^python_requires = >=3\.10$")


class TestJointTable(unittest.TestCase):
    def test_the_header_is_followed_by_a_midrule_not_a_second_toprule(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run_python(folder, "script.py", text="""
                import pandas as pd, enb
                df = pd.DataFrame({"codec": list("aabbab"), "corpus": list("xyxyxy"), "bpp": [1., 2, 3, 4, 5, 6]})
                analysis = enb.Analysis(df=df)
                analysis.plot(enb.analysis.JointTable("codec", "corpus", "bpp"))
                """)
            self.assertEqual(0, result.returncode, result.stderr[-2000:])
            paths = glob.glob(os.path.join(folder, "output", "**", "*.tex"), recursive=True)
            self.assertEqual(1, len(paths))
            with open(paths[0], encoding="utf-8") as file:
                text = file.read()
        tables = re.findall(r"\\begin\{tabular\}.*?\\end\{tabular\}", text, re.DOTALL)
        self.assertEqual(6, len(tables))
        for table in tables:
            self.assertEqual(1, table.count(r"\toprule"), table)
            self.assertEqual(1, table.count(r"\midrule"), table)


class TestCli(unittest.TestCase):
    def test_python_m_enb_shows_the_help_of_the_command(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run_python(folder, "-m", "enb", "run", "-h")
        self.assertEqual(0, result.returncode, result.stderr[-2000:])
        self.assertIn("Syntax: enb run", result.stdout)
        self.assertNotIn("--cpu_limit", result.stdout.split("Syntax: enb run")[0])


class TestSystemExitInAColumn(WithDataset):
    def test_it_is_a_column_failure_and_does_not_hang(self):
        result = run_python(self.folder, "script.py", timeout=180, text="""
            import os, sys, enb

            class T(enb.Table):
                def column_size(self, index, row):
                    sys.exit(3)

            T(dataset=enb.Dataset("datasets")).get_df()
            print("THE SCRIPT GOES ON")
            """)
        output = result.stderr + result.stdout
        self.assertNotEqual(0, result.returncode, output)
        self.assertIn("THE SCRIPT GOES ON", output)
        self.assertIn("SystemExit(3)", output)
        self.assertIn("row(s) failed", output)


if __name__ == "__main__":
    unittest.main()
