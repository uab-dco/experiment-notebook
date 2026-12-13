#!/usr/bin/env python3
"""Tables whose csv_support_path means "no persistence" (None, "", os.devnull) compute and return their rows
and store nothing; other unusual paths (existing empty file, new directory) work as ordinary persistence."""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import os
import tempfile
import unittest

import enb
from enb.config import options
from test_atable_persistence import SquareTask, SizeExperiment, make_raw_images
from test_experiment_sets_bugs import WriteXVersionTable


class Squares(enb.Table):
    def column_square(self, index, row):
        return index * index


class TestNoPersistence(unittest.TestCase):
    def check_table(self, path):
        if True:
            for chunk_size in (3, None, -1):
                df = Squares(index="i", csv_support_path=path).get_df(target_indices=list(range(10)),
                                                                      chunk_size=chunk_size)
                self.assertEqual(list(df["square"]), [i * i for i in range(10)])
            table = Squares(index="i", csv_support_path=path)
            self.assertFalse(table.export_csv())
            table._sync_persistence()
            table.remove_persistence() if path else None

    def test_devnull_empty_and_persist_false(self):
        # A path of None means "the default path" (tables persist automatically): see test_declarative
        for path in (os.devnull, ""):
            with self.subTest(path=path):
                self.check_table(path)
        with self.subTest(persist=False):
            table = Squares(index="i", persist=False)
            self.assertIsNone(table.persistence_folder)
            self.assertEqual(list(table.get_df(target_indices=list(range(5)))["square"]), [i * i for i in range(5)])
            self.assertFalse(table.export_csv())
        self.assertTrue(os.path.exists(os.devnull) and os.path.getsize(os.devnull) == 0)

    def test_rows_computed_once_in_several_chunks(self):
        """Without persistence, the rows of all the chunks are joined at the end: none is computed again."""
        computed = []
        original = enb.Table.compute_target_rows

        def counting(table, *args, **kwargs):
            computed.append(len(kwargs["target_indices"]))
            return original(table, *args, **kwargs)

        enb.Table.compute_target_rows = counting
        try:
            for chunk_size in (3, 4):
                computed.clear()
                df = Squares(index="i", persist=False).get_df(target_indices=list(range(10)), chunk_size=chunk_size)
                self.assertEqual(list(df.index), list(range(10)))
                self.assertEqual(list(df["square"]), [i * i for i in range(10)])
                self.assertEqual(sum(computed), 10, computed)
        finally:
            enb.Table.compute_target_rows = original

    def test_existing_empty_file_and_new_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = os.path.join(tmp, "empty.csv")
            open(empty, "w").close()
            for path in (empty, os.path.join(tmp, "new", "sub", "persistence_Squares.csv")):
                df = Squares(index="i", csv_support_path=path).get_df(target_indices=list(range(10)), chunk_size=4)
                self.assertEqual(list(df["square"]), [i * i for i in range(10)])
                df = Squares(index="i", csv_support_path=path).get_df(target_indices=list(range(12)), chunk_size=4)
                self.assertEqual(len(df), 12)
                Squares(index="i", csv_support_path=path).export_csv()
                self.assertEqual(len(enb.tables.table.pd.read_csv(path)), 12)

    def test_experiment_with_devnull(self):
        original = options.persistence_dir, options.reuse_row_context
        try:
            options.reuse_row_context = True
            with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as persistence_dir:
                options.persistence_dir = persistence_dir
                paths = make_raw_images(data_dir, 4)
                exp = SizeExperiment(tasks=[SquareTask(1), SquareTask(2)], dataset_paths=paths,
                                     csv_experiment_path=os.devnull, csv_dataset_path=os.devnull)
                df = exp.get_df(chunk_size=3)
                self.assertEqual(len(df), 8)
                self.assertEqual((df["scaled_size"] == df["size_bytes"] * df["param_dict"].apply(lambda d: d["k"])).all(),
                                 True)
                self.assertEqual(os.listdir(persistence_dir), [])
        finally:
            options.persistence_dir, options.reuse_row_context = original

    def test_file_version_table_with_devnull(self):
        original = options.reuse_row_context, options.persistence_dir
        try:
            options.reuse_row_context = True
            with tempfile.TemporaryDirectory() as tmp:
                options.persistence_dir = os.path.join(tmp, "persistence")
                data_dir = os.path.join(tmp, "data")
                os.makedirs(data_dir)
                paths = make_raw_images(data_dir, 5)
                table = WriteXVersionTable(version_base_dir=os.path.join(tmp, "versioned"),
                                           original_base_dir=data_dir, csv_support_path=os.devnull)
                df = table.get_df(target_indices=[enb.tables.get_canonical_path(p) for p in paths])
                self.assertEqual(len(df), 5)
                self.assertEqual(sorted(os.listdir(os.path.join(tmp, "versioned"))), sorted(os.path.basename(p) for p in paths))
        finally:
            options.reuse_row_context, options.persistence_dir = original


if __name__ == "__main__":
    unittest.main()
