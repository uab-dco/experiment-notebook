#!/usr/bin/env python3
"""Results stored by enb before the redesign of the row keys must be found without computing anything again.

The code of the last commit before the redesign is taken from git and runs a script that stores tables keyed in all
the usual ways (and, in a second run, adds a column to some); then the same script runs with the current code, which
must compute no row. The test is skipped if
the git history is not available.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/11"

import io
import os
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import unittest

#: Last commit whose code keyed the rows in the old way
OLD_COMMIT = "d09adefd"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SCRIPT = textwrap.dedent(r'''
    import os
    import pathlib
    import pickle
    import sys

    import numpy as np

    import enb

    MODE = os.environ["STAGE"]
    OUTSIDE = os.environ["OUTSIDE"]
    HERE = os.getcwd()
    # The code of OLD_COMMIT has the former module names
    FORMER = hasattr(enb, "atable")
    tables = enb.atable if FORMER else enb.tables
    Table = tables.ATable if FORMER else tables.Table
    experiments = enb.experiment if FORMER else enb.experiments
    datasets = enb.sets if FORMER else enb.datasets
    storage = enb.persistence_store if FORMER else enb.tables._storage
    NEW = hasattr(tables, "Sample")

    # Every row that is computed goes through compute_target_rows, in this process
    computed = []
    original_compute = Table.compute_target_rows


    def counting_compute(self, *args, **kwargs):
        computed.append((type(self).__name__, list(kwargs["target_indices"])))
        return original_compute(self, *args, **kwargs)


    Table.compute_target_rows = counting_compute

    inside = os.path.join(HERE, "datasets", "a.raw")
    outside = os.path.join(OUTSIDE, "o.raw")


    class Plain(Table):
        def column_text(self, sample, row):
            return str(sample)


    class Added(Table):
        """Gets a column in the second run of the old code, which then rewrote the key columns of those rows."""

        def column_text(self, sample, row):
            return str(sample)

        if os.environ["STAGE"] != "write":
            def column_more(self, sample, row):
                return "more"


    class WithDataset(Table):
        def column_size(self, sample, row):
            return os.path.getsize(sample)


    class Pair(Table):
        def column_text(self, sample, row):
            return "|".join(str(v) for v in sample)


    class Exp(experiments.Experiment):
        def column_size(self, sample, row):
            return os.path.getsize(sample[0])


    class Copy(datasets.FileVersionTable):
        def version(self, input_path, output_path, row):
            with open(input_path, "rb") as input_file, open(output_path, "wb") as output_file:
                output_file.write(input_file.read())


    results = {}


    def run(name, table, targets, **kwargs):
        df = table.get_df(target_indices=targets, **kwargs) if targets is not None else table.get_df(**kwargs)
        value_columns = [c for c in df.columns if c in ("text", "size", "size_bytes", "row_created")]
        if isinstance(table, experiments.Experiment):
            # Joined from the file table. The old code left it empty for files named e.g. "./x"
            value_columns.remove("size_bytes")
        results[name] = df[value_columns].astype(str).values.tolist()
        return df


    def csv(name):
        return os.path.join("persistence", f"persistence_{name}.csv")


    plain_cases = {
        "relative": ["datasets/a.raw", "datasets/b.raw"],
        "dot": ["./datasets/a.raw", "datasets//b.raw"],
        "absolute": [inside, os.path.join(HERE, "datasets", "b.raw")],
        "outside": [outside, OUTSIDE],
        "missing": ["./nothing/x", os.path.join(HERE, "nothing", "y"), "just a text", "a/"],
        "deleted": ["./extra/deleted.raw", os.path.join(HERE, "extra", "deleted2.raw")],
        "created": ["./extra/created.raw", os.path.join(HERE, "extra", "created2.raw")],
        "integers": [1, 2, 3],
        "floats": [0.5, float("inf")],
        "numpy_numbers": list(np.arange(3)) + [np.float64(2.5)],
        "numpy_strings": list(np.array(["u", "datasets/a.raw"])),
        "tuples": [(1, 2), ("datasets/a.raw", "x"), ("./datasets/b.raw", inside)],
        "booleans": [True, False],
    }

    for name, targets in plain_cases.items():
        run(f"plain_{name}", Plain(csv_support_path=csv(f"plain_{name}")), targets)
        run(f"added_{name}", Added(csv_support_path=csv(f"added_{name}")), targets)

    run("pairs", Pair(index=["a", "b"], csv_support_path=csv("pairs")),
        [("datasets/a.raw", 1), (inside, np.int64(2)), ("./datasets/b.raw", "task"), (outside, "./datasets/a.raw"),
         (pathlib.Path("datasets/a.raw"), "path object"), (np.str_("n"), np.True_)])

    dataset = enb.Dataset("datasets")
    run("dataset", WithDataset(dataset=dataset), None)
    run("dataset_spellings", WithDataset(dataset=dataset, csv_support_path=csv("dataset_spellings")),
        ["./datasets/a.raw", os.path.join(HERE, "datasets", "b.raw")])
    run("declared_later", WithDataset(dataset=dataset, csv_support_path=csv("declared_later")),
        [inside, "datasets/b.raw"])

    run("files", datasets.FilePropertiesTable(base_dir="datasets"), None)
    run("files_spellings", datasets.FilePropertiesTable(csv_support_path=csv("files_spellings")),
        [inside, "./datasets/b.raw", outside])

    tasks = [experiments.ExperimentTask(dict(q=1)), experiments.ExperimentTask(dict(q=2))]
    run("experiment", Exp(tasks=tasks, dataset_paths=["datasets/a.raw", inside.replace("a.raw", "b.raw")]), None)
    run("experiment_outside", Exp(tasks=tasks, dataset_paths=[outside], csv_experiment_path=csv("exp_outside"),
                                  csv_dataset_path=csv("exp_outside_files")), None)
    run("experiment_subset", Exp(tasks=tasks, dataset_paths=["datasets/a.raw", "datasets/b.raw"],
                                 csv_experiment_path=csv("exp_subset"), csv_dataset_path=csv("exp_subset_files")),
        [inside, "./datasets/b.raw"])

    run("versions", Copy(version_base_dir="versioned", original_base_dir="datasets", version_name="copy",
                         csv_support_path=csv("versions")), None)

    if MODE == "read":
        expected = pickle.load(open("results.pickle", "rb"))
        assert not computed, f"rows were computed again: {computed}"
        assert set(results) == set(expected)
        for name in results:
            old_rows, new_rows = sorted(expected[name]), sorted(results[name])
            assert old_rows == new_rows, (name, old_rows, new_rows)
        # No row is added to any store, nor lost
        stored = {}
        for folder in sorted(os.listdir("persistence")):
            if folder.endswith(".parquet"):
                store = storage.ParquetStore(os.path.join("persistence", folder), "__atable_index")
                stored[folder] = sorted(store.keys())
        assert stored == pickle.load(open("keys.pickle", "rb")), "stored keys changed"
        # The complete tables load, with one index entry per stored row
        for name, targets in plain_cases.items():
            full = Plain(csv_support_path=csv(f"plain_{name}")).get_df(fill=False, all=True)
            assert len(full) == len(targets), (name, full)
        full = Exp(tasks=tasks, dataset_paths=["datasets/a.raw", "datasets/b.raw"]).get_df(fill=False, all=True)
        assert sorted(full.index) == [(p, t.name) for p in ("datasets/a.raw", "datasets/b.raw") for t in tasks]
        assert full["size"].tolist() == full["size_bytes"].tolist()
        print("OK")
    else:
        pickle.dump(results, open("results.pickle", "wb"))
        stored = {}
        for folder in sorted(os.listdir("persistence")):
            if folder.endswith(".parquet"):
                store = storage.ParquetStore(os.path.join("persistence", folder), "__atable_index")
                stored[folder] = sorted(store.keys())
        pickle.dump(stored, open("keys.pickle", "wb"))
        assert computed
        print("OK")
''')


class TestStoresOfPreviousKeys(unittest.TestCase):
    def test_stored_results_are_found_without_computing(self):
        try:
            archive = subprocess.run(["git", "-C", ROOT, "archive", OLD_COMMIT, "enb"],
                                     capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as ex:
            self.skipTest(f"The code of {OLD_COMMIT} is not available: {ex}")

        with tempfile.TemporaryDirectory() as tmp:
            tmp = os.path.realpath(tmp)
            old_code, project, outside = (os.path.join(tmp, name) for name in ("old", "project", "outside"))
            for folder in (old_code, os.path.join(project, "datasets"), os.path.join(project, "extra"), outside):
                os.makedirs(folder)
            with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                tar.extractall(old_code, filter="data")
            for path, contents in ((os.path.join(project, "datasets", "a.raw"), b"a"),
                                   (os.path.join(project, "datasets", "b.raw"), b"bb"),
                                   (os.path.join(outside, "o.raw"), b"ooo"),
                                   (os.path.join(project, "extra", "deleted.raw"), b""),
                                   (os.path.join(project, "extra", "deleted2.raw"), b"")):
                with open(path, "wb") as output_file:
                    output_file.write(contents)
            with open(os.path.join(project, "stage.py"), "w", encoding="utf-8") as script:
                script.write(SCRIPT)

            def run(code, stage):
                environment = dict(os.environ, PYTHONPATH=code, STAGE=stage, OUTSIDE=outside)
                result = subprocess.run([sys.executable, "stage.py", "--cpu_limit", "2"], cwd=project,
                                        env=environment, capture_output=True, text=True, timeout=600)
                self.assertEqual(result.returncode, 0, f"{stage}:\n{result.stdout[-6000:]}\n{result.stderr[-6000:]}")

            run(old_code, "write")
            run(old_code, "add_column")
            # Some of the files named as keys disappear and others appear before the second run
            extra = os.path.join(project, "extra")
            for name in ("deleted.raw", "deleted2.raw"):
                os.remove(os.path.join(extra, name))
            for name in ("created.raw", "created2.raw"):
                with open(os.path.join(extra, name), "wb") as output_file:
                    output_file.write(b"")
            run(ROOT, "read")


if __name__ == '__main__':
    unittest.main()
