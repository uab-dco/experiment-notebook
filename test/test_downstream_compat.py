#!/usr/bin/env python3
"""Cases found in user projects: CSV cells with numpy scalar reprs, and a line plot without finite values."""
import ast
import unittest

import test_all  # noqa: F401
from enb import column_encoding


class CompatTest(unittest.TestCase):
    def test_numpy_scalar_reprs_are_read(self):
        text = "{np.uint16(2): np.float64(0.5), np.int64(3): np.float64(nan), 4: np.True_}"
        value = column_encoding._csv_literal(text)
        self.assertEqual(value[2], 0.5)
        self.assertNotEqual(value[3], value[3])
        self.assertIs(value[4], True)

    def test_other_calls_are_still_rejected(self):
        for text in ("{1: __import__('os')}", "np.load('x')", "{1: np.float64(open('x'))}"):
            with self.assertRaises((ValueError, SyntaxError)):
                column_encoding._csv_literal(text)
        self.assertEqual(column_encoding._csv_literal("{1: 'a'}"), ast.literal_eval("{1: 'a'}"))


if __name__ == "__main__":
    unittest.main()
