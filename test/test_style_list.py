#!/usr/bin/env python3
"""`enb.Analysis(style=...)` takes one style or a list of styles (composed from left to right)."""
import glob
import os
import shutil
import tempfile
import unittest

import pandas as pd

import enb
from enb.config import options

options.cpu_limit = 2


class TestStyleList(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_style_list_")
        self.saved = (options.plot_dir, options.analysis_dir)
        options.plot_dir = os.path.join(self.tmp, "plots")
        options.analysis_dir = os.path.join(self.tmp, "analysis")

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_one_style_and_a_list_of_styles(self):
        df = pd.DataFrame({"x": [1.0, 2.0, 3.0, 4.0], "y": [2.0, 1.0, 4.0, 3.0], "g": ["a", "a", "b", "b"]})
        for index, style in enumerate(("ggplot", ["ieee", "ggplot"], ("dark_background", "ieee"))):
            with self.subTest(style=style):
                analysis = enb.Analysis(df=df, style=style)
                analysis.plot(enb.analysis.Line("x", "y", group_by="g", name=f"style_{index}"))
                analysis.run()
                found = glob.glob(os.path.join(self.tmp, "plots", "**", f"style_{index}", "*.png"), recursive=True)
                self.assertTrue(found, os.listdir(self.tmp))


if __name__ == '__main__':
    unittest.main()
