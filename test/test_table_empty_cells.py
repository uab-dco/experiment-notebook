#!/usr/bin/env python3
"""The table of two categorical columns (enb.Table) with combinations of categories that have no data."""
import glob
import os
import shutil
import tempfile
import unittest

import pandas as pd

import enb
from enb.config import options

options.cpu_limit = 2


class TestTableEmptyCells(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_table_empty_")
        self.saved = (options.plot_dir, options.analysis_dir)
        options.plot_dir = os.path.join(self.tmp, "plots")
        options.analysis_dir = os.path.join(self.tmp, "analysis")

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_filtered_categories_with_empty_combinations(self):
        # Africa only occurs with Red, which is not shown: its row has no data at all
        df = pd.DataFrame({"Color": ["Green", "Blue", "Red"] * 6, "Origin": ["Europe", "America", "Africa"] * 6,
                           "Price": [float(i) for i in range(18)]})
        for highlight in ("low", "high"):
            for kwargs in (dict(highlight_best_row=highlight), dict(highlight_best_column=highlight)):
                with self.subTest(**kwargs):
                    analysis = enb.Analysis(df=df)
                    analysis.done = True
                    analysis.plot(enb.analysis.JointTable("Color", "Origin", "Price", x_header_list=["Green", "Blue"],
                                            y_header_list=["Europe", "America", "Africa"], show_global_row=False,
                                            show_global_column=True, name=f"t_{list(kwargs)[0]}_{highlight}", **kwargs))
                    analysis.run()
                    pdfs = glob.glob(os.path.join(self.tmp, "plots", "**", "*.pdf"), recursive=True)
                    self.assertTrue(any(f"t_{list(kwargs)[0]}_{highlight}" in p for p in pdfs), pdfs)
        tex = glob.glob(os.path.join(self.tmp, "analysis", "**", "*.tex"), recursive=True)
        self.assertTrue(tex)
        text = open(tex[0], encoding="utf-8").read()
        self.assertIn("Africa", text)

    def test_global_row_with_a_category_without_data(self):
        df = pd.DataFrame({"Color": ["Green", "Blue", "Red"] * 6, "Origin": ["Europe", "America", "Africa"] * 6,
                           "Price": [float(i) for i in range(18)]})
        analysis = enb.Analysis(df=df)
        analysis.done = True
        analysis.plot(enb.analysis.JointTable("Color", "Origin", "Price", x_header_list=["Green", "Blue"],
                                y_header_list=["Europe"], show_global_row=True, show_global_column=True,
                                highlight_best_row="low", name="globals"))
        analysis.run()


if __name__ == '__main__':
    unittest.main()
