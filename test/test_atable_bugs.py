#!/usr/bin/env python3
"""Regression tests for bugs found in enb.atable.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import os
import tempfile
import unittest

import numpy as np
import pandas as pd

import enb
import enb.atable as atable
from enb.config import options


class QuietErrors:
    """Context manager that hides the expected column error logs."""

    def __enter__(self):
        self.old_verbose = options.verbose
        options.verbose = -1

    def __exit__(self, *args):
        options.verbose = self.old_verbose


class TestColumnFunctionClassmethod(unittest.TestCase):
    def test_classmethod_decorator_adds_columns(self):
        """ATable.column_function used to raise TypeError for any argument."""

        class T(atable.ATable):
            def column_a(self, index, row):
                return 1

        @T.column_function("b", label="B label")
        def set_b(self, index, row):
            row["b"] = row["a"] + 1

        @T.column_function(atable.ColumnProperties("c"), "d")
        def set_cd(self, index, row):
            row["c"] = 3
            return None

        # Assignment through the return value, like column_ methods
        @T.column_function("e")
        def set_e(self, index, row):
            return 5

        self.assertIs(set_b.__name__, "set_b")
        self.assertEqual(T.column_to_properties["b"].label, "B label")
        with QuietErrors():
            with self.assertRaises(atable.ColumnFailedError):
                # d is never set
                T(index="i").get_df(target_indices=["x"])
        del T.column_to_properties["d"]
        df = T(index="i").get_df(target_indices=["x", "y"])
        self.assertEqual(list(df["b"]), [2, 2])
        self.assertEqual(list(df["c"]), [3, 3])
        self.assertEqual(list(df["e"]), [5, 5])


if __name__ == '__main__':
    unittest.main()
