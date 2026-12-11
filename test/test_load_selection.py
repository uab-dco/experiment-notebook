#!/usr/bin/env python3
"""Table.load_saved_df with chosen rows (`keys`) and columns (`columns`)."""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/11"

import os
import unittest
from unittest import mock

import pyarrow.parquet

import enb
from enb.config import options
from test_row_keys import ProjectCase


class Numbers(enb.Table):
    def column_square(self, sample, row):
        return int(sample) ** 2

    def column_text(self, sample, row):
        return f"number {sample}"

    @enb.tables.column_function(enb.tables.ColumnProperties("digits", has_dict_values=True))
    def set_digits(self, sample, row):
        row[_column_name] = {digit: 1 for digit in str(sample)}


class Pairs(enb.Table):
    def column_description(self, sample, row):
        return f"{sample.name}|{sample.number}"


class TestSelection(ProjectCase):
    def setUp(self):
        super().setUp()
        self._block_rows = options.persistence_block_rows
        options.persistence_block_rows = 4

    def tearDown(self):
        options.persistence_block_rows = self._block_rows
        super().tearDown()

    def test_rows_and_columns(self):
        Numbers().get_df(target_indices=list(range(20)))
        read = []
        real_read_table = pyarrow.parquet.read_table

        def read_table(path, *args, **kwargs):
            read.append((os.path.basename(path), kwargs.get("columns")))
            return real_read_table(path, *args, **kwargs)

        table = Numbers()
        enb.tables._storage.forget_store(table.persistence_folder)
        with mock.patch.object(enb.tables._storage.pq, "read_table", read_table):
            df = table.load_saved_df(keys=[13, 2, 999, 13], columns=["square"])
        self.assertEqual(list(df.index), [13, 2])
        self.assertEqual(list(df.columns), ["index", "square"])
        self.assertEqual(list(df["square"]), [169, 4])
        # The keys of the 5 blocks are read, then only the two blocks with the requested rows, only those columns
        self.assertTrue(all(columns for _, columns in read), read)
        self.assertEqual(len([c for _, c in read if len(c) > 1]), 2, read)
        self.assertEqual({tuple(c[1:]) for _, c in read if len(c) > 1}, {("index", "square")})

    def test_only_columns_or_only_rows(self):
        Numbers().get_df(target_indices=[1, 2, 3])
        df = Numbers().load_saved_df(columns=["digits", "index"])
        self.assertEqual(list(df.columns), ["digits", "index"])
        self.assertEqual(df["digits"].iloc[1], {"2": 1})
        df = Numbers().load_saved_df(keys=[3])
        self.assertEqual(df["text"].tolist(), ["number 3"])
        self.assertEqual(list(df.columns), Numbers().indices_and_columns)
        self.assertEqual(len(Numbers().load_saved_df(keys=[])), 0)
        self.assertEqual(len(Numbers().load_saved_df(keys=(n for n in (1, 2)))), 2)

    def test_several_key_fields_and_paths(self):
        table = Pairs(index=["name", "number"], path_fields="name")
        table.get_df(target_indices=[("datasets/a.raw", 1), ("datasets/b.raw", 2)])
        df = Pairs(index=["name", "number"], path_fields="name").load_saved_df(
            keys=[(os.path.abspath("datasets/b.raw"), 2)], columns=["description"])
        self.assertEqual(df.index.tolist(), [("datasets/b.raw", 2)])
        self.assertEqual(df.loc[("datasets/b.raw", 2), "description"], "datasets/b.raw|2")

    def test_nothing_stored_and_errors(self):
        df = Numbers().load_saved_df(keys=[1], columns=["square"])
        self.assertEqual((len(df), list(df.columns)), (0, ["index", "square"]))
        with self.assertRaises(KeyError):
            Numbers().load_saved_df(columns=["nope"])
        with self.assertRaises(TypeError):
            Numbers().load_saved_df(keys="1")


if __name__ == "__main__":
    unittest.main()
