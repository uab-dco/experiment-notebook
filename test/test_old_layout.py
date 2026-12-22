#!/usr/bin/env python3
"""Going from the former module layout to the present one: a project written for the former names is run with the last
version that had them, rewritten with tools/migrate_names.py, and run again with this version, which must load every
stored result without computing or writing anything. Also the warning about the former names of .ini sections.

The former version is taken from git (the tests that need it are skipped without the repository).
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/11"

import importlib.util
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import unittest

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
#: Last commit with the former layout
OLD_LAYOUT_COMMIT = "7ac4785e5da1a93a4bf3e9edd2e1a9fa17fd983f"

spec = importlib.util.spec_from_file_location("migrate_names", os.path.join(ENB_ROOT, "tools", "migrate_names.py"))
migrate_names = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migrate_names)

#: A project written for the former names, which stores every kind of column
OLD_PROJECT = textwrap.dedent('''\
    import os
    import shutil
    import sys
    import numpy as np
    import enb
    from enb import atable
    from enb.compression import icompression
    from enb.sets import FilePropertiesTable
    from shapes import Point


    def computed(name):
        with open("computed.log", "a") as log:
            log.write(name + "\\n")


    class Columns(enb.atable.ATable):
        def column_integer(self, index, row):
            computed("integer")
            return np.int64(len(str(index)))

        def column_real(self, index, row):
            return np.float32(0.5)

        def column_text(self, index, row):
            return f"text of {index}"

        @atable.column_function(atable.ColumnProperties("mapping", has_dict_values=True))
        def set_mapping(self, index, row):
            row[_column_name] = {1: 2.5, "b": np.float64(3), (1, 2): [3, 4]}

        @atable.column_function(atable.ColumnProperties("sequence", has_iterable_values=True))
        def set_sequence(self, index, row):
            row[_column_name] = (1, 2.0, "three", None)

        @enb.atable.column_function(enb.atable.ColumnProperties("point", object_class=Point))
        def set_point(self, index, row):
            row[_column_name] = Point(x=index, tags=["a", complex(1, 2)])

        @atable.column_function("empty", nan_is_valid=True)
        def set_empty(self, index, row):
            row[_column_name] = float("nan")


    class Pairs(atable.ATable):
        @atable.column_function(atable.ColumnProperties("key", has_iterable_values=True))
        def set_key(self, sample, row):
            computed("key")
            row["key"] = sample


    class Properties(FilePropertiesTable):
        def column_first_byte(self, path, row):
            computed("first_byte")
            with open(path, "rb") as input_file:
                return input_file.read(1)[0]


    class Copy(icompression.WrapperCodec, enb.icompression.LosslessCodec):
        def __init__(self):
            super().__init__(compressor_path=shutil.which("cp"), decompressor_path=shutil.which("cp"))

        def get_compression_params(self, original_path, compressed_path, original_file_info):
            return f"{original_path} {compressed_path}"

        def get_decompression_params(self, compressed_path, reconstructed_path, original_file_info):
            return f"{compressed_path} {reconstructed_path}"


    class Task(enb.experiment.ExperimentTask):
        pass


    class Plain(enb.experiment.Experiment):
        def column_description(self, index, row):
            computed("description")
            return self.index_to_path_task(index)[1].name


    def show(name, df):
        def plain(value):
            if isinstance(value, np.generic):
                value = value.item()
            if isinstance(value, float) and value != value:
                return "nan"
            return value

        for index, row in df.iterrows():
            sys.stdout.write(f"RESULT {name} {index!r} {sorted((c, repr(plain(v))) for c, v in row.items())}\\n")


    def main():
        os.makedirs("data", exist_ok=True)
        for i in range(3):
            if not os.path.exists(f"data/{i}-u8be-1x8x8.raw"):
                with open(f"data/{i}-u8be-1x8x8.raw", "wb") as output_file:
                    output_file.write(bytes(range(i, i + 64)))
        paths = [f"data/{i}-u8be-1x8x8.raw" for i in range(3)]
        show("columns", Columns(index="i").get_df(target_indices=[1, 20, 300]))
        show("pairs", Pairs(index=["a", "b"]).get_df(target_indices=[("x", 1), ("y", 2)]))
        show("properties", Properties().get_df(target_indices=paths))
        # A direct instance of the base class, stored under its name
        show("base", enb.atable.ATable(index="n").get_df(target_indices=[1, 2]))
        compression = icompression.LosslessCompressionExperiment(codecs=[Copy()], dataset_paths=paths)
        show("compression", compression.get_df())
        show("experiment", Plain(tasks=[Task(param_dict=dict(level=1))], dataset_paths=paths).get_df())


    if __name__ == "__main__":
        main()
    ''')


#: Module of the project with the class of the objects of a column
SHAPES = textwrap.dedent('''\
    import dataclasses


    @dataclasses.dataclass
    class Point:
        x: int
        tags: list
    ''')


def files_of(folder):
    """{relative path: (size, modification time)} of the files of folder."""
    found = {}
    for current, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(current, name)
            found[os.path.relpath(path, folder)] = (os.path.getsize(path), os.stat(path).st_mtime_ns)
    return found


def run_script(script, enb_root, home):
    env = dict(os.environ, PYTHONPATH=enb_root, XDG_CONFIG_HOME=os.path.join(home, "config"),
               XDG_CACHE_HOME=os.path.join(home, "cache"))
    return subprocess.run([sys.executable, script], cwd=os.path.dirname(script), env=env, capture_output=True,
                          text=True, timeout=600, check=False)


class TestFormerProject(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = os.path.realpath(self._tmp.name)
        self.project = os.path.join(self.tmp, "project")
        os.makedirs(self.project)
        with open(os.path.join(self.project, "shapes.py"), "w") as output_file:
            output_file.write(SHAPES)
        self.script = os.path.join(self.project, "s0_run.py")
        with open(self.script, "w") as output_file:
            output_file.write(OLD_PROJECT)

    def old_library(self):
        archive = subprocess.run(["git", "-C", ENB_ROOT, "archive", OLD_LAYOUT_COMMIT, "enb"], capture_output=True,
                                 check=False)
        if archive.returncode != 0:
            self.skipTest("the former version is not available from git here")
        root = os.path.join(self.tmp, "former")
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(root, filter="data") if hasattr(tarfile, "data_filter") else tar.extractall(root)
        return root

    def test_stored_results_are_loaded_by_the_rewritten_project(self):
        former = self.old_library()
        written = run_script(self.script, former, self.tmp)
        self.assertEqual(written.returncode, 0, written.stdout + written.stderr)
        # A second run of the former version gives the results as it loads them
        before = run_script(self.script, former, self.tmp)
        self.assertEqual(before.returncode, 0, before.stdout + before.stderr)
        results = sorted(line for line in before.stdout.splitlines() if line.startswith("RESULT"))
        self.assertEqual(len(results), 3 + 2 + 3 + 2 + 3 + 3, before.stdout)
        persistence = os.path.join(self.project, "persistence")
        stored = files_of(persistence)
        self.assertTrue(any(path.startswith("ATable.parquet") or "ATable" in path for path in stored), sorted(stored))
        os.remove(os.path.join(self.project, "computed.log"))
        before = run_script(self.script, former, self.tmp)
        self.assertFalse(os.path.exists(os.path.join(self.project, "computed.log")))
        self.assertEqual(files_of(persistence), stored)

        self.assertEqual(migrate_names.main([self.project]), 0)
        with open(self.script) as input_file:
            rewritten = input_file.read()
        self.assertNotRegex(rewritten, r"\b(atable|ATable|icompression|enb\.sets|enb\.experiment)\b")

        after = run_script(self.script, ENB_ROOT, self.tmp)
        self.assertEqual(after.returncode, 0, after.stdout + after.stderr)
        self.assertEqual(sorted(line for line in after.stdout.splitlines() if line.startswith("RESULT")), results)
        self.assertFalse(os.path.exists(os.path.join(self.project, "computed.log")), "something was computed")
        self.assertEqual(files_of(persistence), stored, "the persisted tables changed")


class TestOldIniSections(unittest.TestCase):
    def test_former_section_names_are_warned_about(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(tmp, "s0.py")
            with open(script, "w") as output_file:
                output_file.write("import enb\n")
            with open(os.path.join(tmp, "enb.ini"), "w") as output_file:
                output_file.write("[enb.aanalysis.Analyzer]\nfig_width = 3\n[enb.log.Logger]\nshow_prefixes = True\n"
                                  "[enb.progress.ConsoleReporter]\n[enb.analysis.TwoNumericAnalyzer]\n")
            result = run_script(script, ENB_ROOT, tmp)
        output = " ".join((result.stdout + result.stderr).split())
        self.assertEqual(result.returncode, 0, output)
        for old, new in (("enb.aanalysis.Analyzer", "enb.analysis.Analyzer"), ("enb.log.Logger", "enb.logger"),
                         ("enb.progress.ConsoleReporter", "enb.progress")):
            self.assertRegex(output, rf"section \[{old}\] .*now called \[{new}\]")
        self.assertNotIn("section [enb.analysis.", output)


class TestMigrateNames(unittest.TestCase):
    def assert_rewrite(self, old, new):
        result, _ = migrate_names.rewrite_python(old)
        self.assertEqual(result, new)
        self.assertEqual(migrate_names.rewrite_python(result)[0], result, "not idempotent")

    def test_forms(self):
        self.assert_rewrite("import enb\nx = enb.atable.ATable, enb.logger, enb.Scatter\n",
                            "import enb\nx = enb.Table, enb.logger, enb.analysis.Scatter\n")
        self.assert_rewrite("from enb import atable\nclass A(atable.ATable):\n    pass\n",
                            "import enb\nclass A(enb.Table):\n    pass\n")
        self.assert_rewrite("from enb.compression.icompression import LosslessCodec, FitsWrapperCodec\n"
                            "FitsWrapperCodec()\n",
                            "from enb.compression import LosslessCodec, FITSWrapperCodec\nFITSWrapperCodec()\n")
        self.assert_rewrite("import enb\nenb.aanalysis.TwoNumericAnalyzer(), enb.plotdata.LineData\n",
                            "import enb\nenb.analysis.TwoNumericAnalyzer(), enb.analysis.LineData\n")
        self.assert_rewrite("import enb\nenb.Table('a', 'b', 'c')\nenb.plotdata.Table\n",
                            "import enb\nenb.analysis.JointTable('a', 'b', 'c')\nenb.analysis.TableData\n")
        self.assert_rewrite("from enb import log\n\n\ndef f():\n    log.warn('w')\n",
                            "import enb\n\n\ndef f():\n    enb.logger.warn('w')\n")
        self.assert_rewrite("from enb import compression\ncompression.icompression.LossyCodec, compression.LossyCodec\n",
                            "import enb\nfrom enb import compression\nenb.compression.LossyCodec, compression.LossyCodec\n")
        # A file that only imports enb inside functions keeps doing so
        self.assert_rewrite("def f():\n    from enb import isets\n    return isets.load_array\n",
                            "def f():\n    import enb\n    return enb.datasets.load_array\n")
        # Modules that `import enb` does not load are imported; a later local import would hide the module
        self.assert_rewrite("from enb import cluster\n\n\ndef f():\n    cluster.Cluster()\n    import enb\n",
                            "import enb\nimport enb.parallel._cluster\n\n\ndef f():\n    enb.parallel._cluster.Cluster()\n")
        # A parameter with the name of an old module, and the new table class, are left alone
        self.assert_rewrite("def f(atable):\n    return atable.columns\n",
                            "def f(atable):\n    return atable.columns\n")
        self.assert_rewrite("import enb\nenb.Table.add_column_function(A, f, 'c')\n",
                            "import enb\nenb.Table.add_column_function(A, f, 'c')\n")

    def test_renamed_plots_and_elements(self):
        self.assert_rewrite("import enb\nfrom enb.analysis import Bars, DictLine\nBars('a')\nDictLine('d')\n",
                            "import enb\nfrom enb.analysis import MeanBars, Line\nMeanBars('a')\nLine('d')\n")
        self.assert_rewrite("import enb\nenb.analysis.HorizontalLines(y_positions=[1, 2], alpha=0.5)\n",
                            'import enb\nenb.analysis.HorizontalLine(y_position=[1, 2], alpha=0.5, color="black")\n')
        self.assert_rewrite("from enb.analysis.draw import PlottableData, Histogram2D\n"
                            "class A(PlottableData):\n    pass\nHistogram2D()\n",
                            "from enb.analysis.draw import Element, MatrixData\n"
                            "class A(Element):\n    pass\nMatrixData()\n")
        remarks = migrate_names.rewrite_python("import enb\nenb.analysis.Line('x', 'y', modify=f)\n")[1]
        self.assertIn("extra=[enb.analysis.Custom(function)]", remarks[0][1])

    def test_what_cannot_be_rewritten_is_reported(self):
        source = "import enb\nenb.atable.nothing_like_this\n"
        new, remarks = migrate_names.rewrite_python(source)
        self.assertEqual(new, source)
        self.assertEqual([line for line, _ in remarks], [2])
        self.assertTrue(migrate_names.rewrite_python("from enb import atable\n(")[1])

    def test_ini_and_dry_run_and_skipped_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "persistence"))
            contents = {"enb.ini": "[enb.aanalysis.Analyzer]\r\nfig_width = 3\r\n",
                        "a.py": "import enb.atable\n", os.path.join("persistence", "b.py"): "import enb.atable\n"}
            for name, text in contents.items():
                with open(os.path.join(tmp, name), "w", newline="") as output_file:
                    output_file.write(text)

            def read(name):
                with open(os.path.join(tmp, name), newline="") as input_file:
                    return input_file.read()

            migrate_names.main(["--dry-run", tmp])
            self.assertEqual({name: read(name) for name in contents}, contents)
            migrate_names.main([tmp])
            self.assertEqual(read("enb.ini"), "[enb.analysis.Analyzer]\r\nfig_width = 3\r\n")
            self.assertEqual(read("a.py"), "import enb\n")
            self.assertEqual(read(os.path.join("persistence", "b.py")), "import enb.atable\n")

    def test_every_new_name_exists(self):
        import enb
        for module in migrate_names.LAZY_MODULES:
            importlib.import_module(module)
        for table in (migrate_names.NEW_PLACES, migrate_names.DEFINITIONS):
            for old_module, entries in table.items():
                for old_name, (module, name) in entries.items():
                    self.assertTrue(hasattr(importlib.import_module(module), name),
                                    f"{old_module}.{old_name} -> {module}.{name}")
        for old_section, new_section in migrate_names.INI_SECTIONS.items():
            self.assertEqual(enb.config.aini.RENAMED_SECTIONS[old_section], new_section)


if __name__ == "__main__":
    unittest.main()
