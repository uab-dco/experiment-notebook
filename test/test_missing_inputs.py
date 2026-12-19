#!/usr/bin/env python3
"""Tests for the rows that read a file that the node computing them lacks (enb.tables._failures.InputMissing):
the node does not make them fail, and the head computes them. No ray is used: fakes replace the node checks.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/19"

import contextlib
import os
import tempfile
import unittest
from unittest import mock

import enb
import enb.parallel._ray
import enb.tables._failures as failures
import enb.tables.table


class Reader(enb.tables.Table):
    """A table with a column that reads a file that does not exist, and one that does not."""

    def column_square(self, index, row):
        return int(index) ** 2

    def column_content(self, index, row):
        with open("/nonexistent/enb_missing_input.dat", "rb") as handle:
            return handle.read()


class WrongValue(Reader):
    def column_content(self, index, row):
        raise ValueError("unrelated")


class TestMissingFileOf(unittest.TestCase):
    def test_a_bare_missing_file(self):
        error = FileNotFoundError(2, "No such file or directory", "/data/a.raw")
        self.assertEqual("/data/a.raw", failures.missing_file_of(error))

    def test_a_missing_file_without_name(self):
        self.assertIn("gone", failures.missing_file_of(FileNotFoundError("gone")))

    def test_a_missing_file_that_made_a_column_fail(self):
        inner = FileNotFoundError(2, "No such file or directory", "/data/b.raw")
        error = enb.tables.table.ColumnFailedError(ex=inner)
        self.assertEqual("/data/b.raw", failures.missing_file_of(error))

    def test_other_exceptions(self):
        self.assertIsNone(failures.missing_file_of(ValueError("x")))
        self.assertIsNone(failures.missing_file_of(PermissionError(13, "denied", "/data/c.raw")))
        self.assertIsNone(failures.missing_file_of(enb.tables.table.ColumnFailedError(ex=ValueError("x"))))
        self.assertIsNone(failures.missing_file_of(enb.tables.table.ColumnFailedError()))

    def test_input_missing_is_a_lost_row(self):
        self.assertTrue(issubclass(failures.InputMissing, failures.RowLost))


def remote_node(is_remote=True):
    """As in a worker of another node (the project folder of the node is not part of what is tested)."""
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(enb.parallel._ray, "is_remote_node", return_value=is_remote))
    stack.enter_context(mock.patch.object(enb.parallel._ray, "chdir_project_root"))
    return stack


def compute_row(table, columns=("content",)):
    df = enb.tables.table.pd.DataFrame(columns=list(table.column_to_properties))
    return enb.tables.table.parallel_compute_one_row(
        atable_instance=table, filtered_df=df, index=3, loc="3",
        column_fun_tuples=[(c, table.column_to_properties[c].fun) for c in columns], overwrite=None)


class TestComputeOneRow(unittest.TestCase):
    def test_a_remote_node_without_the_file_returns_input_missing(self):
        table = Reader(index="index", persist=False)
        with remote_node():
            result = compute_row(table)
        self.assertIsInstance(result, failures.InputMissing)
        self.assertIn("enb_missing_input.dat", str(result))

    def test_the_head_or_a_local_process_keeps_the_failure(self):
        table = Reader(index="index", persist=False)
        with remote_node(False):
            result = compute_row(table)
        self.assertNotIsInstance(result, failures.InputMissing)
        self.assertIsInstance(result, enb.tables.table.ColumnFailedError)
        self.assertIsInstance(result.ex, FileNotFoundError)

    def test_other_failures_of_a_remote_node_are_kept(self):
        table = WrongValue(index="index", persist=False)
        with remote_node():
            result = compute_row(table)
        self.assertNotIsInstance(result, failures.InputMissing)
        self.assertIsInstance(result, enb.tables.table.ColumnFailedError)

    def test_a_row_that_can_be_read_is_computed_in_a_remote_node(self):
        table = Reader(index="index", persist=False)
        with remote_node():
            row = compute_row(table, columns=("square",))
        self.assertEqual(9, row["square"])


class FlagReader(enb.tables.Table):
    """Its column fails with a missing file in the first node that computes it (see TestRestartInTheHead)."""

    def column_square(self, index, row):
        return int(index) ** 2

    def column_content(self, index, row):
        if os.path.exists(os.environ["ENB_TEST_FLAG"]):
            return "read in the head"
        raise FileNotFoundError(2, "No such file or directory", "/data/lacking.raw")


class TestRestartInTheHead(unittest.TestCase):
    """The loop of `Table.compute_target_rows` that sends the rows to the head. It only runs with the starters of ray
    (not those of the local pool): the local pool is made to use them, and the first node that computes the row is
    the only one that lacks the file."""

    def test_a_row_of_a_node_that_lacks_a_file_is_computed_again_in_the_head(self):
        with tempfile.TemporaryDirectory() as folder:
            flag = os.path.join(folder, "head")
            calls = []

            def is_remote_node():
                # remote only the first time: the row is then computed again, "in the head"
                if os.path.exists(flag):
                    return False
                open(flag, "w").close()
                return True

            with mock.patch.dict(os.environ, {"ENB_TEST_FLAG": flag}), \
                    mock.patch.object(enb.parallel._ray, "is_remote_node", is_remote_node), \
                    mock.patch.object(enb.parallel._ray, "chdir_project_root", lambda: None), \
                    mock.patch.object(enb.parallel._ray, "head_node_id", lambda: "head"), \
                    mock.patch.object(enb.tables.table, "_serialize_row_context_once", lambda: False), \
                    mock.patch.object(enb.logger, "warn", lambda msg, **kw: calls.append(str(msg))):
                table = FlagReader(index="index", persist=False)
                df = table.get_df(target_indices=["1"])
        self.assertTrue(any("read files that the node computing them lacks" in c and "lacks /data/lacking.raw" in c
                            for c in calls), calls)
        self.assertEqual("read in the head", df.loc["1", "content"])


if __name__ == '__main__':
    unittest.main()
