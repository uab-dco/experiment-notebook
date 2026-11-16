#!/usr/bin/env python3
"""Tests of enb.aanalysis.write_latex_table (run by test_all.py)."""
import os
import tempfile
import unittest

import pandas as pd

import enb.atable
import enb.aanalysis
from enb.aanalysis import LatexColumn, write_latex_table


class TestLatexTable(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame({
            "dataset": ["b_set", "b_set", "A", "A", "A"],
            "mean": [10.0, 20.0, 1.0, 2.0, 3.5],
            "entropy": [3.14, 5.55, 7.04, 7.06, 9.0],
            "samples": [120000, 120000, 5.0e6, 2.5e7, 3.0e6],
            "bands": [100, 224, 224, 224, 224]})

    def write(self, columns, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_latex_table(self.df, "dataset", columns, os.path.join(tmp, "sub", "t.tex"), **kwargs)
            self.assertTrue(path.endswith("t.tex"))
            with open(path) as handle:
                return handle.read().splitlines()

    def test_same_column_twice_with_different_statistics(self):
        lines = self.write([("mean", "mean", ".1f"), ("entropy", "min", ".1f"), ("entropy", "max", ".1f"),
                            LatexColumn("samples", "range", "sci"), LatexColumn("bands", "range", "d")])
        self.assertEqual(r"\begin{tabular}{lrrrcc}", lines[0])
        self.assertIn(r"\toprule", lines)
        self.assertIn(r"\textbf{Dataset} & \textbf{Mean} & \textbf{Entropy} & \textbf{Entropy} & "
                      r"\textbf{Samples} & \textbf{Bands} \\", lines)
        # Rows sorted ignoring case: "A" before "b_set"
        self.assertEqual(r"A & 2.2 & 7.0 & 9.0 & $3.0\times10^{6}$--$2.5\times10^{7}$ & 224 \\", lines[4])
        self.assertEqual(r"b\_set & 15.0 & 3.1 & 5.5 & $1.2\times10^{5}$ & 100--224 \\", lines[5])
        self.assertEqual(r"\bottomrule", lines[6])
        self.assertEqual(r"\end{tabular}", lines[7])

    def test_headers_group_order_and_labels(self):
        props = {"entropy": enb.atable.ColumnProperties("entropy", label="Entropy (bps)")}
        lines = self.write([LatexColumn("entropy", "min", ".1f", header="Min. entropy"),
                            LatexColumn("entropy", "max", ".1f")],
                           column_to_properties=props, group_name_order=["b_set", "A", "missing"],
                           group_header="Dataset")
        self.assertIn(r"\textbf{Dataset} & \textbf{Min. entropy} & \textbf{Entropy (bps)} \\", lines)
        self.assertTrue(lines[4].startswith(r"b\_set"))
        self.assertEqual(8, len(lines))

    def test_callable_format_and_errors(self):
        lines = self.write([LatexColumn("bands", "sum", lambda v: f"<{v}>")])
        self.assertIn(r"A & <672> \\", lines)
        with self.assertRaises(ValueError):
            self.write([LatexColumn("bands", "mode")])


if __name__ == '__main__':
    unittest.main()
