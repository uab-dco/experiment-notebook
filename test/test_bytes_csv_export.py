#!/usr/bin/env python3
"""Columns of plain bytes are exported to CSV as the Python literal of the bytes."""
import ast
import os
import shutil
import tempfile
import unittest

import pandas as pd

import test_all
import enb
from enb.config import options

options.cpu_limit = 2


class TestBytesCsvExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_bytes_csv_")
        self.saved = options.persistence_dir
        options.persistence_dir = self.tmp

    def tearDown(self):
        options.persistence_dir = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_bytes_column(self):
        class BytesTable(enb.Table):
            def column_blob(self, sample, row):
                return bytes([sample % 256]) * 3

        table = BytesTable(dataset=range(4))
        df = table.get_df()
        self.assertTrue(table.export_csv(force=True))
        csv = pd.read_csv(table.csv_support_path, dtype=str)
        cells = [ast.literal_eval(c) for c in csv["blob"]]
        self.assertEqual(cells, list(df["blob"]))
        self.assertEqual(cells[2], b"\x02\x02\x02")

    def test_bytes_with_other_columns(self):
        class MixedTable(enb.Table):
            def column_blob(self, sample, row):
                return b"\x00\xff" + bytes([sample])

            def column_square(self, sample, row):
                return sample * sample

            def column_values(self, sample, row):
                return [sample, b"x"]

            @enb.tables.column_function(enb.tables.ColumnProperties("label"))
            def set_label(self, sample, row):
                row["label"] = f"s{sample}"

        table = MixedTable(dataset=range(3))
        df = table.get_df()
        table.export_csv(force=True)
        csv = pd.read_csv(table.csv_support_path, dtype=str)
        self.assertEqual([ast.literal_eval(c) for c in csv["blob"]], list(df["blob"]))
        self.assertEqual([int(c) for c in csv["square"]], [0, 1, 4])
        self.assertEqual([ast.literal_eval(c) for c in csv["values"]], [[0, b"x"], [1, b"x"], [2, b"x"]])
        self.assertEqual(list(csv["label"]), ["s0", "s1", "s2"])


if __name__ == '__main__':
    unittest.main()
