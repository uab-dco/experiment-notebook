#!/usr/bin/env python3
"""The core of enb, which works on Linux, macOS and Windows (see "Platforms" in the installation page): the CI runs this
module and test_platform on the three of them.

Each test runs a script in its own process and project folder, as users do, so that the processes of the pool start the
way they do in that system (on Windows they import the script again).
"""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

from test_all import options  # pylint: disable=unused-import

REPOSITORY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TABLE = """
    import os
    import enb

    class Squares(enb.Table):
        def column_square(self, index, row):
            return int(index) ** 2

    if __name__ == "__main__":
        df = Squares(index="i").get_df(target_indices=list(range(12)))
        print("SQUARES", sum(df["square"]))
"""

EXPERIMENT = """
    import os
    import zlib
    import enb

    class Deflate(enb.compression.codecs.LosslessCodec):
        def compress(self, original_path, compressed_path, original_file_info=None):
            with open(original_path, "rb") as source, open(compressed_path, "wb") as output:
                output.write(zlib.compress(source.read()))

        def decompress(self, compressed_path, reconstructed_path, original_file_info=None):
            with open(compressed_path, "rb") as source, open(reconstructed_path, "wb") as output:
                output.write(zlib.decompress(source.read()))

    if __name__ == "__main__":
        os.makedirs("data", exist_ok=True)
        for i in range(3):
            with open(os.path.join("data", f"sample{i}-u8be-1x32x32.raw"), "wb") as output:
                output.write(bytes(range(256)) * 4)
        enb.config.options.base_dataset_dir = os.path.abspath("data")
        df = enb.compression.experiments.LosslessCompressionExperiment(codecs=[Deflate()]).get_df()
        enb.analysis.TwoNumericAnalyzer().get_df(
            full_df=df, target_columns=[("compression_ratio", "compression_time_seconds")], group_by="task_label")
        plots = [name for _, _, names in os.walk("output") for name in names if name.endswith(".pdf")]
        print("EXPERIMENT", len(df), bool(df["lossless_reconstruction"].all()), bool(plots))
"""

AT_EXIT = """
    import os
    import enb

    class Lengths(enb.Table):
        def column_length(self, index, row):
            return len(os.path.basename(index))

    if __name__ == "__main__":
        os.makedirs("datasets", exist_ok=True)
        for name in ("a.raw", "bb.raw"):
            with open(os.path.join("datasets", name), "wb") as output:
                output.write(bytes(10))
        analysis = enb.Analysis(Lengths(dataset=enb.Dataset("datasets")))
        analysis.plot(enb.analysis.Histogram("length"))
"""


class TestCore(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def run_python(self, *arguments, cwd=None):
        environment = {**os.environ, "PYTHONPATH": REPOSITORY, "MPLBACKEND": "Agg"}
        result = subprocess.run([sys.executable, *arguments], cwd=cwd or self.folder, env=environment, timeout=600,
                                capture_output=True, text=True, errors="replace", check=False)
        self.assertEqual(0, result.returncode, result.stdout[-3000:] + result.stderr[-3000:])
        return result.stdout

    def run_script(self, source):
        with open(os.path.join(self.folder, "script.py"), "w", encoding="utf-8") as script:
            script.write(textwrap.dedent(source))
        return self.run_python("script.py", "--cpu_limit", "2")

    def test_a_table_is_computed_in_parallel_and_read_back(self):
        for _ in range(2):  # computed, and then from what was persisted
            self.assertIn("SQUARES 506", self.run_script(TABLE))

    def test_a_compression_experiment_with_its_plots(self):
        self.assertIn("EXPERIMENT 3 True True", self.run_script(EXPERIMENT))

    def test_what_is_computed_as_the_script_ends(self):
        self.run_script(AT_EXIT)
        self.assertTrue([name for _, _, names in os.walk(os.path.join(self.folder, "output")) for name in names
                         if name.endswith(".pdf")])

    def test_a_new_project_runs_its_stages_and_lists_its_reports(self):
        self.run_python("-m", "enb", "init", "project")
        project = os.path.join(self.folder, "project")
        for stage in ("s0_data.py", "s1_experiment.py"):
            self.run_python(stage, "--cpu_limit", "2", cwd=project)
        self.run_python("-m", "enb", "report", "list", cwd=project)


if __name__ == "__main__":
    unittest.main()
