#!/usr/bin/env python3
"""Tests for the rows that fail (the others are computed and saved, no plots are made and the script fails) and for
those lost with the machine or process computing them (they are computed again).
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

import errno
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import pandas as pd

from test_all import options
import enb
import enb.parallel._ray as ray_module
import enb.tables._failures as failures
from main_guard import guard

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Fails(enb.Table):
    """The rows whose index is in `bad` fail."""
    bad = {2, 5}

    def column_double(self, index, row):
        if index in self.bad:
            raise ValueError(f"cannot double {index}")
        return 2 * index


class TestFailedRows(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(enb.tables.forget_failed_rows)
        self.addCleanup(setattr, options, "verbose", options.verbose)
        options.verbose = -1
        self.path = os.path.join(self.tmp.name, "persistence_Fails.csv")

    def table(self, cls=Fails):
        return cls(index="i", csv_support_path=self.path)

    def test_the_other_rows_of_every_chunk_are_computed_and_saved(self):
        df = self.table().get_df(target_indices=list(range(8)), chunk_size=3)
        self.assertEqual([0, 1, 3, 4, 6, 7], list(df.index))
        self.assertEqual([0, 2, 6, 8, 12, 14], list(df["double"]))
        self.assertEqual([2, 5], sorted(row.index for row in enb.tables.failed_rows()))
        self.assertIn("ValueError('cannot double 2')", enb.tables.failed_rows()[0].reason)
        self.assertEqual(6, len(self.table().get_df(fill=False, all=True)))

        # Within the same run, they are not tried again
        with mock.patch.object(Fails, "bad", set()):
            self.assertEqual(6, len(self.table().get_df(target_indices=list(range(8)))))
        # The next one computes only them
        enb.tables.forget_failed_rows()
        stored = self.table().get_df(fill=False, all=True)["row_created"]
        with mock.patch.object(Fails, "bad", set()):
            df = self.table().get_df(target_indices=list(range(8)))
        self.assertEqual(list(range(0, 16, 2)), list(df.loc[list(range(8)), "double"]))
        self.assertEqual(list(stored), list(df.loc[[0, 1, 3, 4, 6, 7], "row_created"]))
        self.assertFalse(enb.tables.has_failed_rows())

    def test_a_failed_overwrite_keeps_the_stored_row_out_of_the_results(self):
        with mock.patch.object(Fails, "bad", set()):
            self.table().get_df(target_indices=list(range(4)))
        df = self.table().get_df(target_indices=list(range(4)), overwrite=True)
        self.assertEqual([0, 1, 3], list(df.index))
        self.assertEqual(4, len(self.table().get_df(fill=False, all=True)))

    def test_no_summaries_nor_plots_once_a_row_failed(self):
        self.table().get_df(target_indices=list(range(4)))
        full_df = pd.DataFrame(dict(x=[1.0, 2.0, 3.0]))
        plot_dir = os.path.join(self.tmp.name, "plots")
        self.assertEqual(0, len(enb.analysis.ScalarNumericAnalyzer().get_df(
            full_df=full_df, target_columns=["x"], output_plot_dir=plot_dir)))
        analyzer = enb.analysis.ScalarNumericAnalyzer()
        analyzer.plan(full_df=full_df, target_columns=["x"], output_plot_dir=plot_dir)
        self.assertEqual([], analyzer.render())
        self.assertFalse(os.path.exists(plot_dir))
        self.assertEqual(0, len(enb.tables.SummaryTable(full_df=full_df).get_df()))
        self.assertEqual([], enb.build_report(project_root=self.tmp.name))


class HalfWritten(enb.datasets.FileVersionTable):
    def version(self, input_path, output_path, row):
        with open(output_path, "wb") as output_file:
            output_file.write(b"half")
        raise ValueError("cannot go on")


class TestVersionedFiles(unittest.TestCase):
    def test_what_a_failed_version_half_wrote_is_removed(self):
        self.addCleanup(enb.tables.forget_failed_rows)
        self.addCleanup(setattr, options, "verbose", options.verbose)
        options.verbose = -1
        with tempfile.TemporaryDirectory() as tmp:
            original = os.path.join(tmp, "original")
            os.makedirs(original)
            with open(os.path.join(original, "a.raw"), "wb") as file:
                file.write(b"data")
            table = HalfWritten(version_base_dir=os.path.join(tmp, "versioned"), version_name="half",
                                original_base_dir=original, csv_support_path=os.path.join(tmp, "half.csv"))
            self.assertEqual(0, len(table.get_df(target_indices=[os.path.join(original, "a.raw")])))
            self.assertEqual([], os.listdir(os.path.join(tmp, "versioned")))


class TestScripts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.tmp.name, "datasets"))
        for name, size in (("a.raw", 30), ("bad.raw", 40), ("c.raw", 50)):
            with open(os.path.join(self.tmp.name, "datasets", name), "wb") as file:
                file.write(os.urandom(size))

    def run_script(self, text, *args):
        with open(os.path.join(self.tmp.name, "s0_a.py"), "w", encoding="utf-8") as file:
            file.write(guard(text))
        result = subprocess.run([sys.executable, "s0_a.py", *args], cwd=self.tmp.name, capture_output=True,
                                text=True, timeout=300, env=dict(os.environ, PYTHONPATH=ENB_ROOT), check=False)
        return result.returncode, result.stdout + result.stderr

    def plots(self):
        return [name for _, _, names in os.walk(os.path.join(self.tmp.name, "output")) for name in names
                if name.endswith(".pdf")]

    SCRIPT = """
        import os, enb

        class Sizes(enb.Table):
            def column_size(self, index, row):
                if "bad" in index and os.environ.get("BREAK", "1") == "1":
                    raise ValueError("unreadable")
                return os.path.getsize(index)

        class Names(enb.Table):
            def column_length(self, index, row):
                return len(os.path.basename(index))

        data = enb.Dataset("datasets")
        enb.Analysis(Sizes(dataset=data)).plot(enb.analysis.Histogram("size"))
        enb.Analysis(Names(dataset=data)).plot(enb.analysis.Histogram("length"))
        """

    def test_the_stage_ends_with_the_list_and_a_failure_and_a_rerun_completes_it(self):
        status, output = self.run_script(self.SCRIPT)
        self.assertEqual(1, status, output)
        self.assertIn("1 row(s) failed", output)
        self.assertIn("Sizes 'datasets/bad.raw'", output)
        self.assertEqual([], self.plots())
        # the other table was computed
        self.assertTrue(os.path.isdir(os.path.join(self.tmp.name, "output", "persistence", "Names.parquet")), output)
        with mock.patch.dict(os.environ, BREAK="0"):
            status, output = self.run_script(self.SCRIPT)
        self.assertEqual(0, status, output)
        self.assertEqual(2, len(self.plots()), output)

    def test_an_experiment_computes_the_rows_of_the_other_files(self):
        status, output = self.run_script("""
            import os, enb

            class Properties(enb.datasets.FilePropertiesTable):
                def column_checked(self, index, row):
                    assert "bad" not in index, "unreadable"
                    return True

            class Task(enb.experiments.ExperimentTask):
                pass

            class Run(enb.Experiment):
                def column_size(self, index, row):
                    path, task = index
                    return os.path.getsize(path)

            experiment = Run(tasks=[Task()], dataset=enb.Dataset("datasets"), dataset_info_table=Properties)
            df = experiment.get_df()
            print("GOT", sorted(os.path.basename(p) for p in df["file_path"]))
            """)
        self.assertIn("GOT ['a.raw', 'c.raw']", output)
        self.assertEqual(1, status, output)
        self.assertIn("2 row(s) failed", output)

    def test_a_row_whose_worker_dies_is_computed_again(self):
        status, output = self.run_script("""
            import os, signal, enb

            class Dies(enb.Table):
                def column_size(self, index, row):
                    if "bad" in index and not os.path.exists("died"):
                        open("died", "w").close()
                        os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))
                    return os.path.getsize(index)

            df = Dies(dataset=enb.Dataset("datasets")).get_df()
            print("GOT", list(df["size"]))
            """)
        self.assertIn("GOT [30, 40, 50]", output)
        self.assertEqual(0, status, output)
        self.assertIn("computed again", output)

    def test_a_row_lost_more_than_3_times_fails(self):
        status, output = self.run_script("""
            import os, signal, enb

            class Dies(enb.Table):
                def column_size(self, index, row):
                    if "bad" in index:
                        with open("times", "a") as times:
                            times.write("x")
                        os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))
                    return os.path.getsize(index)

            df = Dies(dataset=enb.Dataset("datasets")).get_df()
            print("GOT", list(df["size"]))
            """, "--cpu_limit=2")
        self.assertIn("GOT [30, 50]", output)
        self.assertEqual(1, status, output)
        self.assertIn("lost 4 times", output)
        with open(os.path.join(self.tmp.name, "times")) as times:
            self.assertEqual("xxxx", times.read())

    def test_a_death_is_seen_after_a_failed_row_and_no_worker_records_are_left(self):
        # The results of a failed row used to replace the record of which tasks run where
        os.makedirs(os.path.join(self.tmp.name, "tmp"))
        status, output = self.run_script("""
            import os, signal, enb

            class Raises(enb.Table):
                def column_size(self, index, row):
                    if "bad" in index:
                        raise ValueError("unreadable")
                    return os.path.getsize(index)

            class Dies(enb.Table):
                def column_length(self, index, row):
                    if "bad" in index and not os.path.exists("died"):
                        open("died", "w").close()
                        os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))
                    return len(os.path.basename(index))

            data = enb.Dataset("datasets")
            Raises(dataset=data).get_df()
            print("GOT", list(Dies(dataset=data).get_df()["length"]))
            """, "--base_tmp_dir=tmp")
        self.assertIn("GOT [5, 7, 5]", output)
        self.assertEqual(1, status, output)
        self.assertEqual([], os.listdir(os.path.join(self.tmp.name, "tmp")))


class FakeRay:
    """The exceptions of ray that tell what happened to a task."""

    class exceptions:
        class RayError(Exception):
            pass

        class RayTaskError(RayError):
            def __init__(self, cause):
                super().__init__(cause)
                self.cause = cause

        class NodeDiedError(RayError):
            pass

        class WorkerCrashedError(RayError):
            pass

        class TaskCancelledError(RayError):
            pass

        class TaskUnschedulableError(RayError):
            pass


class TestLoss(unittest.TestCase):
    def test_what_ray_tells(self):
        errors = FakeRay.exceptions
        with mock.patch.object(ray_module, "_ray_present", True), \
                mock.patch.object(ray_module, "ray", FakeRay, create=True):
            for error, lost in ((errors.NodeDiedError(), True), (errors.WorkerCrashedError(), True),
                                (errors.TaskCancelledError(), False), (ValueError("x"), False),
                                (errors.RayTaskError(ValueError("x")), False),
                                (errors.RayTaskError(OSError(errno.ENOTCONN, "Transport endpoint is not connected")), True)):
                self.assertEqual(lost, enb.parallel.is_lost_error(error), error)
        self.assertTrue(enb.parallel.is_lost_error(enb.parallel.WorkerLostError()))

    def test_losses_count_for_12_hours(self):
        self.addCleanup(enb.tables.forget_failed_rows)
        table = enb.Table(index="i", persist=False)
        self.assertEqual([1, 2, 3], [failures.note_loss(table, "a", now) for now in (0, 10, 20)])
        self.assertEqual(1, failures.note_loss(table, "b", 20))
        self.assertEqual(4, failures.note_loss(table, "a", 30))
        self.assertEqual(1, failures.note_loss(table, "a", 30 + failures.LOSS_WINDOW_SECONDS))


if __name__ == "__main__":
    unittest.main()
