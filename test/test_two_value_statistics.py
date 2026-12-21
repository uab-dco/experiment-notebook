#!/usr/bin/env python3
"""Statistics of a group with exactly two distinct values."""
import unittest

import pandas as pd

import test_all  # noqa: F401
import enb


class TwoValueStatisticsTest(unittest.TestCase):
    def test_two_distinct_values_are_not_constant(self):
        df = pd.DataFrame(dict(value=[30.0, 40.0, 30.0, 40.0]))
        result = enb.analysis.ScalarNumericAnalyzer().get_df(full_df=df, target_columns=["value"])
        row = result.iloc[0]
        self.assertEqual((row["value_min"], row["value_max"], row["value_avg"], row["value_median"]), (30, 40, 35, 35))
        self.assertGreater(row["value_std"], 5)


if __name__ == "__main__":
    unittest.main()
