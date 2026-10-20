#!/usr/bin/env python3
"""Regression tests for bugs found in enb.aanalysis.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import glob
import os
import tempfile
import unittest

import pandas as pd

import enb
import enb.aanalysis


class TestDictNumericEmptyGroups(unittest.TestCase):
    def test_group_with_only_empty_dicts(self):
        """A group whose dicts are all empty raised ValueError (unpacking zip of nothing)
        wrapped in ColumnFailedError."""
        df = pd.DataFrame(dict(g=["a", "a", "b", "b"], d=[{1: 1.}, {1: 2.}, {}, {}]))
        with tempfile.TemporaryDirectory() as tmp_dir:
            analyzer = enb.aanalysis.DictNumericAnalyzer()
            analyzer.get_df(
                full_df=df, target_columns=["d"], group_by="g",
                column_to_properties={"d": enb.atable.ColumnProperties("d", has_dict_values=True)},
                output_plot_dir=tmp_dir)
            self.assertTrue(glob.glob(os.path.join(tmp_dir, "**", "*.pdf"), recursive=True))


if __name__ == "__main__":
    unittest.main()
