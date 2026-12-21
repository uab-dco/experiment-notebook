#!/usr/bin/env python3
"""A table can own its inputs (dataset=), and enb.Analysis(table) plots a plain table."""
import unittest

import test_all  # noqa: F401
import enb


class Squares(enb.Table):
    def column_square(self, sample, row):
        return sample * sample


class TableInputsTest(unittest.TestCase):
    def test_values_as_dataset(self):
        table = Squares(dataset=range(2, 12), persist=False)
        self.assertEqual(list(table.get_df().square), [i * i for i in range(2, 12)])
        analysis = enb.Analysis(Squares(dataset=range(2, 12), persist=False))
        self.assertEqual(len(analysis.df), 10)

    def test_analysis_after_get_df(self):
        table = Squares(persist=False)
        table.get_df(target_indices=range(5))
        self.assertEqual(list(enb.Analysis(table).df.square), [0, 1, 4, 9, 16])

    def test_a_folder_name_is_not_a_collection(self):
        with self.assertRaises(TypeError):
            Squares(dataset="datasets", persist=False)


if __name__ == "__main__":
    unittest.main()
