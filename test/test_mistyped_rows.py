#!/usr/bin/env python3
"""Tests for the rows with a value of the wrong type for its column: they fail like any other row, and the tables that
take their input from the incomplete table are not computed.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/14"

import dataclasses
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

import numpy as np
import pandas as pd

import test_all  # noqa: F401
import enb
from enb.config import options

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class OneText(enb.Table):
    """The rows in `odd` return text, the others a number."""
    odd = {0}
    delay = 0.02

    def column_x(self, index, row):
        if index in self.odd:
            return f"N/A {index}"
        time.sleep(self.delay)  # the odd ones are always the first to finish
        return index if index % 2 else index / 2


class Numbers(enb.Table):
    def column_y(self, index, row):
        return index


@dataclasses.dataclass
class Point:
    x: int


class Base(unittest.TestCase):
    cpu_limit = 4

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name in ("persistence_dir", "verbose", "cpu_limit", "save_period", "force"):
            self.addCleanup(setattr, options, name, getattr(options, name))
        self.addCleanup(enb.tables.forget_failed_rows)
        enb.tables.forget_failed_rows()
        options.persistence_dir = self.tmp.name
        options.verbose = -1
        options.cpu_limit = self.cpu_limit
        # The pool is made with the number of workers of the moment
        enb.parallel.shutdown_pool()
        self.addCleanup(enb.parallel.shutdown_pool)

    def reasons(self):
        return {row.index: row.reason for row in enb.tables.failed_rows()}

    def stored(self, table):
        return table.get_df(fill=False, all=True)


# These tests change the classes of the tables in this process (mock.patch of `odd`, of compute_one_row), and the workers
# that Windows starts (with spawn) import them again from the file, so they do not see it
@unittest.skipIf(os.name == "nt", "changes made to the classes at run time are not seen by the workers that Windows spawns")
class TestMistypedRows(Base):
    def test_the_odd_row_fails_the_others_are_saved_and_a_rerun_computes_only_it(self):
        df = OneText(index="i").get_df(target_indices=list(range(12)))
        self.assertEqual(list(range(1, 12)), list(df.index))
        self.assertEqual([0], list(self.reasons()))
        for part in ("column 'x'", "found str 'N/A 0'", "expected a number (int or float)", "the most common"):
            self.assertIn(part, self.reasons()[0])
        self.assertEqual(list(range(1, 12)), sorted(self.stored(OneText(index="i")).index))
        created = self.stored(OneText(index="i"))["row_created"].sort_index()

        # A later run computes only that row, which fails again: the type is that of the stored values
        enb.tables.forget_failed_rows()
        with mock.patch.object(OneText, "compute_one_row", autospec=True,
                               side_effect=enb.Table.compute_one_row):
            OneText(index="i").get_df(target_indices=list(range(12)))
        self.assertEqual([0], list(self.reasons()))
        self.assertIn("that of the values already stored", self.reasons()[0])

        enb.tables.forget_failed_rows()
        with mock.patch.object(OneText, "odd", set()):
            df = OneText(index="i").get_df(target_indices=list(range(12)))
        self.assertEqual(12, len(df))
        self.assertFalse(enb.tables.has_failed_rows())
        self.assertEqual(list(created), list(df["row_created"].sort_index())[1:])

    def test_several_chunks(self):
        with mock.patch.object(OneText, "odd", {0, 7}):
            df = OneText(index="i").get_df(target_indices=list(range(12)), chunk_size=3)
        self.assertEqual([1, 2, 3, 4, 5, 6, 8, 9, 10, 11], list(df.index))
        self.assertEqual([0, 7], sorted(self.reasons()))
        self.assertEqual(10, len(self.stored(OneText(index="i"))))

    def test_partial_saves_wait_until_the_type_is_decided(self):
        options.save_period = 0.001
        saved = []
        original = OneText._checkpoint

        def checkpoint(table, computed_df, stored_locs, overwrite=False):
            saved.append(list(computed_df["x"]))
            return original(table, computed_df=computed_df, stored_locs=stored_locs, overwrite=overwrite)

        with mock.patch.object(OneText, "odd", {0, 1, 2}), mock.patch.object(OneText, "_checkpoint", checkpoint), \
                mock.patch.object(OneText, "delay", 0.15):
            df = OneText(index="i", progress_report_period=0.01).get_df(target_indices=list(range(12)), chunk_size=-1)
        self.assertEqual(list(range(3, 12)), list(df.index))
        self.assertEqual([0, 1, 2], sorted(self.reasons()))
        self.assertGreater(len(saved), 1)
        for values in saved:
            self.assertFalse(any(isinstance(v, str) for v in values), saved)
        # The first save waited for enough rows: the three odd ones are not the most common of them
        self.assertGreaterEqual(len(saved[0]), enb.tables._column_types.DECIDE_AFTER_ROWS - 3)
        self.assertEqual(9, sum(map(len, saved)))

    def saved_sizes(self, table_class, rows, **kwargs):
        """The number of rows of each save of a run of `rows` slow rows."""
        options.save_period = 0.001
        saved = []
        original = table_class._checkpoint

        def checkpoint(table, computed_df, stored_locs, overwrite=False):
            saved.append(len(computed_df))
            return original(table, computed_df=computed_df, stored_locs=stored_locs, overwrite=overwrite)

        with mock.patch.object(table_class, "_checkpoint", checkpoint):
            table_class(index="i", progress_report_period=0.01).get_df(
                target_indices=list(range(rows)), chunk_size=-1, **kwargs)
        return saved

    def test_a_new_table_is_saved_long_before_half_of_its_rows_are_done(self):
        class Slow(enb.Table):
            def column_x(self, index, row):
                time.sleep(0.02)
                return index

            def column_name(self, index, row):
                return f"row {index}"

        saved = self.saved_sizes(Slow, 200)
        self.assertEqual(200, sum(saved))
        self.assertLess(saved[0], 50, saved)

    def test_text_stored_without_its_type_does_not_delay_the_saves(self):
        """Persistence written by versions that did not record the types of the columns."""
        class Named(enb.Table):
            def column_name(self, index, row):
                time.sleep(0.02)
                return f"row {index}"

        Named(index="i").get_df(target_indices=list(range(4)))
        store_class = type(Named(index="i")._get_store())
        with mock.patch.object(store_class, "value_types", property(lambda store: {})):
            saved = self.saved_sizes(Named, 200)
        self.assertEqual(196, sum(saved))
        self.assertLess(saved[0], 50, saved)

    def test_a_tie_is_decided_by_the_first_row_in_order(self):
        class Tie(enb.Table):
            def column_x(self, index, row):
                if index == 0:
                    time.sleep(0.2)
                    return 1
                return "one"

        df = Tie(index="i").get_df(target_indices=[0, 1])
        self.assertEqual([0], list(df.index))
        self.assertEqual([1], list(self.reasons()))

    def test_the_stored_type_wins_over_the_most_common_one(self):
        with mock.patch.object(OneText, "odd", set()):
            OneText(index="i").get_df(target_indices=[1, 3])
        with mock.patch.object(OneText, "odd", set(range(4, 10))):
            df = OneText(index="i").get_df(target_indices=list(range(1, 10)))
        self.assertEqual([1, 2, 3], sorted(df.index))
        self.assertEqual(list(range(4, 10)), sorted(self.reasons()))

    def test_overwriting_all_the_stored_rows_can_change_the_type_but_not_a_part(self):
        OneText(index="i").get_df(target_indices=[1, 2, 3])
        with mock.patch.object(OneText, "odd", {1, 2, 3}):
            OneText(index="i").get_df(target_indices=[1, 2], overwrite=True)
            self.assertEqual([1, 2], sorted(self.reasons()))
            enb.tables.forget_failed_rows()
            df = OneText(index="i").get_df(target_indices=[1, 2, 3], overwrite=True)
        self.assertEqual(["N/A 1", "N/A 2", "N/A 3"], list(df["x"]))
        self.assertFalse(enb.tables.has_failed_rows())

    def test_int_and_float_stay_fine(self):
        with mock.patch.object(OneText, "odd", set()):
            df = OneText(index="i").get_df(target_indices=list(range(12)), chunk_size=2)
        self.assertEqual(12, len(df))
        self.assertFalse(enb.tables.has_failed_rows())

    def test_a_column_without_declaration_stored_as_text_keeps_its_type(self):
        class Tuples(enb.Table):
            odd = {3}

            def column_x(self, index, row):
                return [index] if index in self.odd else (index, index)

        Tuples(index="i").get_df(target_indices=list(range(4)))
        self.assertEqual([3], list(self.reasons()))
        # Alone in a later run, the row is still refused: the type of a column stored as text is recorded
        enb.tables.forget_failed_rows()
        df = Tuples(index="i").get_df(target_indices=list(range(5)))
        self.assertEqual([0, 1, 2, 4], list(df.index))
        self.assertEqual([3], list(self.reasons()))
        self.assertIn("expected a tuple", self.reasons()[3])

    def test_a_column_that_is_no_longer_declared_has_no_stored_type(self):
        class Declared(enb.Table):
            @enb.tables.column_function(enb.tables.ColumnProperties("x", has_iterable_values=True))
            def set_x(self, index, row):
                row["x"] = [index]

        class Plain(enb.Table):
            def column_x(self, index, row):
                return index

        path = os.path.join(self.tmp.name, "persistence_Redeclared.csv")
        Declared(index="i", csv_support_path=path).get_df(target_indices=[1, 2])
        Plain(index="i", csv_support_path=path).get_df(target_indices=[3, 4])
        self.assertFalse(enb.tables.has_failed_rows())

    def test_declared_columns(self):
        class Declared(enb.Table):
            @enb.tables.column_function(enb.tables.ColumnProperties("values", has_iterable_values=True))
            def set_values(self, index, row):
                row["values"] = index if index == 0 else [index]

            @enb.tables.column_function(enb.tables.ColumnProperties("mapping", has_dict_values=True))
            def set_mapping(self, index, row):
                row["mapping"] = [index] if index == 1 else {index: index}

            @enb.tables.column_function(enb.tables.ColumnProperties("point", object_class=Point))
            def set_point(self, index, row):
                row["point"] = (index,) if index == 2 else Point(index)

            @enb.tables.column_function(enb.tables.ColumnProperties("number", nan_is_valid=True))
            def set_number(self, index, row):
                row["number"] = "nan" if index == 3 else float("nan")

            @enb.tables.column_function(enb.tables.ColumnProperties("inside", has_dict_values=True))
            def set_inside(self, index, row):
                row["inside"] = {"a": np.arange(2)} if index == 4 else {"a": index}

        df = Declared(index="i").get_df(target_indices=list(range(8)))
        self.assertEqual([5, 6, 7], list(df.index))
        reasons = self.reasons()
        for index, parts in enumerate((("'values'", "has_iterable_values"), ("'mapping'", "a dictionary"),
                                       ("'point'", "a Point", "found tuple"), ("'number'", "nan_is_valid"),
                                       ("'inside'", "cannot be stored"))):
            for part in parts:
                self.assertIn(part, reasons[index])
        self.assertEqual([5, 6, 7], sorted(self.stored(Declared(index="i")).index))

    def test_a_declared_type_is_not_decided_by_the_most_common_one(self):
        class Lists(enb.Table):
            @enb.tables.column_function(enb.tables.ColumnProperties("values", has_iterable_values=True))
            def set_values(self, index, row):
                row["values"] = [index] if index == 0 else str(index)

        df = Lists(index="i").get_df(target_indices=list(range(5)))
        self.assertEqual([0], list(df.index))
        self.assertEqual([1, 2, 3, 4], sorted(self.reasons()))

    def test_one_array_fails_its_row_but_arrays_everywhere_are_an_error(self):
        class OneArray(enb.Table):
            def column_x(self, index, row):
                return np.arange(2) if index == 0 else 1.5

        df = OneArray(index="i").get_df(target_indices=list(range(4)))
        self.assertEqual([1, 2, 3], list(df.index))
        self.assertIn("ndarray", self.reasons()[0])
        # Alone in a later run too: it does not become an error that stops the script
        enb.tables.forget_failed_rows()
        OneArray(index="i").get_df(target_indices=list(range(4)))
        self.assertEqual([0], list(self.reasons()))

        class Arrays(enb.Table):
            def column_x(self, index, row):
                return np.arange(2)

        with self.assertRaises(enb.tables._encoding.ColumnEncodingError):
            Arrays(index="i").get_df(target_indices=list(range(4)))

    def test_an_object_of_another_class_fails_its_row_in_a_chunk_of_its_own(self):
        class Points(enb.Table):
            @enb.tables.column_function(enb.tables.ColumnProperties("point", object_class=Point))
            def set_point(self, index, row):
                row["point"] = (index,) if index == 2 else Point(index)

        df = Points(index="i").get_df(target_indices=list(range(5)), chunk_size=1)
        self.assertEqual([0, 1, 3, 4], list(df.index))
        self.assertEqual([2], list(self.reasons()))
        enb.tables.forget_failed_rows()
        self.assertEqual(4, len(Points(index="i").get_df(target_indices=list(range(5)))))
        self.assertEqual([2], list(self.reasons()))

    def test_a_table_that_is_not_stored(self):
        table = OneText(index="i", persist=False)
        df = table.get_df(target_indices=list(range(8)), chunk_size=3)
        self.assertEqual(list(range(1, 8)), list(df.index))
        self.assertEqual([0], list(self.reasons()))

    def test_a_column_added_later(self):
        class Two(Numbers):
            def column_z(self, index, row):
                return "z" if index == 1 else 0.5

        Numbers(index="i", csv_support_path=os.path.join(self.tmp.name, "persistence_Two.csv")).get_df(
            target_indices=list(range(4)))
        df = Two(index="i").get_df(target_indices=list(range(4)))
        self.assertEqual([0, 2, 3], list(df.index))
        stored = self.stored(Two(index="i"))
        self.assertEqual(4, len(stored))
        self.assertTrue(pd.isna(stored["z"].loc[1]))


class TestMistypedRowsSerial(TestMistypedRows):
    cpu_limit = 1


class TestDependents(Base):
    def incomplete(self):
        df = OneText(index="i").get_df(target_indices=list(range(6)))
        self.assertTrue(enb.tables.has_failed_rows())
        return df

    def assert_not_computed(self, table, df):
        self.assertEqual(0, len(df))
        self.assertIn(type(table).__name__, enb.tables._failures.summary_lines()[-1])
        self.assertFalse(os.path.exists(table.persistence_folder))

    def test_tables_that_take_their_input_from_the_incomplete_one_are_not_computed(self):
        class FromColumn(Numbers):
            pass

        class FromIndex(Numbers):
            pass

        class FromTargets(Numbers):
            pass

        class Further(Numbers):
            pass

        df = self.incomplete()
        table = FromColumn(dataset=df[df["x"] > 0]["x"])
        self.assert_not_computed(table, table.get_df())
        table = FromIndex(dataset=df.index)
        self.assert_not_computed(table, table.get_df())
        table = FromTargets(index="i")
        result = table.get_df(target_indices=df["x"])
        self.assert_not_computed(table, result)
        # The one that takes its input from a table that was not computed is not computed either
        table = Further(index="i")
        self.assert_not_computed(table, table.get_df(target_indices=result["y"]))
        self.assertIsNone(FromColumn(dataset=df["x"]).fill())
        self.assertEqual(0, len(enb.tables.SummaryTable(full_df=df).get_df()))

    def test_load_saved_df_of_an_incomplete_table_is_marked(self):
        class FromSaved(Numbers):
            pass

        class FromKeys(Numbers):
            pass

        self.incomplete()
        saved = OneText(index="i").load_saved_df()
        table = FromSaved(dataset=saved["x"])
        self.assert_not_computed(table, table.get_df())
        # Only the rows that were asked for count: here, one that failed and one that did not
        table = FromKeys(dataset=OneText(index="i").load_saved_df(keys=iter([0, 1]))["x"])
        self.assert_not_computed(table, table.get_df())

    def test_independent_tables_are_computed(self):
        self.incomplete()
        self.assertEqual(6, len(Numbers(dataset=range(6)).get_df()))
        complete = Numbers(dataset=range(6)).get_df()

        class FromComplete(Numbers):
            pass

        self.assertEqual(6, len(FromComplete(dataset=complete["y"]).get_df()))
        # Rows of the incomplete table that are complete in the requested part
        part = OneText(index="i").get_df(target_indices=[1, 2])

        class FromPart(Numbers):
            pass

        self.assertEqual(2, len(FromPart(dataset=part.index).get_df()))
        self.assertIn("Numbers", enb.tables._failures.summary_lines()[-1])

    def test_versions_and_experiments_of_failed_files(self):
        data = os.path.join(self.tmp.name, "datasets")
        os.makedirs(data)
        paths = [os.path.join(data, name) for name in ("a.raw", "b.raw", "c.raw")]
        for path in paths:
            with open(path, "wb") as file:
                file.write(b"1234")

        class Properties(enb.datasets.FilePropertiesTable):
            def column_checked(self, path, row):
                return "yes" if path.endswith("b.raw") else 1

        made = []

        class Copies(enb.datasets.FileVersionTable):
            def version(self, input_path, output_path, row):
                with open(output_path, "wb") as file:
                    file.write(b"1234")

        class Run(enb.Experiment):
            def column_length(self, index, row):
                made.append(index)
                return 1

        class Task(enb.experiments.ExperimentTask):
            pass

        versions = os.path.join(self.tmp.name, "versions")
        table = Copies(version_base_dir=versions, original_base_dir=data,
                       original_properties_table=Properties(base_dir=data))
        df = table.get_df(target_indices=paths)
        self.assertEqual(2, len(df))
        self.assertEqual(["a.raw", "c.raw"], sorted(os.listdir(versions)))

        experiment = Run(tasks=[Task()], dataset_paths=paths, dataset_info_table=Properties(base_dir=data))
        df = experiment.get_df()
        self.assertEqual(2, len(df))

        class Later(enb.Experiment):
            def column_length(self, index, row):
                return 1

        later = Later(tasks=[Task()], dataset_paths=df["file_path"])
        self.assertEqual(0, len(later.get_df()))
        self.assertFalse(os.path.exists(later.persistence_folder))


class TestScripts(unittest.TestCase):
    def test_a_stage_with_a_mistyped_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = """
                import enb

                class Sizes(enb.Table):
                    def column_size(self, index, row):
                        return "unknown" if index == 2 else index

                class Dependent(enb.Table):
                    def column_double(self, index, row):
                        return 2 * index

                class Independent(enb.Table):
                    def column_length(self, index, row):
                        return index

                sizes = Sizes(dataset=range(6)).get_df()
                enb.Analysis(Dependent(dataset=sizes["size"])).plot(enb.analysis.Histogram("double"))
                enb.Analysis(Independent(dataset=range(3))).plot(enb.analysis.Histogram("length"))
                enb.run_stage()
                print("REPORTS", enb.build_report())
                """
            with open(os.path.join(tmp, "s0_a.py"), "w", encoding="utf-8") as file:
                file.write(textwrap.dedent(script))
            result = subprocess.run([sys.executable, "s0_a.py"], cwd=tmp, capture_output=True, text=True,
                                    timeout=300, env=dict(os.environ, PYTHONPATH=ENB_ROOT), check=False)
            output = result.stdout + result.stderr
            self.assertEqual(1, result.returncode, output)
            self.assertIn("1 row(s) failed", output)
            self.assertIn("found str 'unknown'", output)
            self.assertIn("Dependent (from Sizes)", output)
            self.assertIn("REPORTS []", output)
            persisted = os.listdir(os.path.join(tmp, "output", "persistence"))
            self.assertIn("Independent.parquet", persisted)
            self.assertNotIn("Dependent.parquet", persisted)
            self.assertEqual([], [name for _, _, names in os.walk(os.path.join(tmp, "output"))
                                  for name in names if name.endswith(".pdf")])


if __name__ == "__main__":
    unittest.main()
