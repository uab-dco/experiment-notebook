#!/usr/bin/env python3
"""Statistics of DictNumericAnalyzer (one value per key, over the rows that have the key) and of HistogramKeyBinner."""
__author__ = "Miguel Hernández-Cabronero"

import math
import statistics
import unittest

import numpy as np
import pandas as pd

from analyzer_stats import AnalyzerStatsTest, INF, NAN, column, elements
import enb
from enb.analysis import DictNumericAnalyzer, HistogramKeyBinner, Line


def by_key(dictionaries):
    """{key: values of the rows that have it}, without the NaN and infinite ones."""
    found = {}
    for dictionary in dictionaries:
        for key, value in dictionary.items():
            if math.isfinite(value):
                found.setdefault(key, []).append(float(value))
    return found


class DictStatsTest(AnalyzerStatsTest):
    def analyze(self, cells, analyzer=None, key_to_x=None, g=None, **kwargs):
        analyzer = analyzer if analyzer is not None else DictNumericAnalyzer()
        df = pd.DataFrame(dict(d=column(cells)))
        if g is not None:
            df["g"] = g
            kwargs["group_by"] = "g"
        return self.reduce(analyzer, df, ["d"], key_to_x=key_to_x, **kwargs)

    def assertKeyStatistics(self, dictionaries, row, positions=None, message=""):
        """The statistics of each key in the table, and the points and deviations of the plot."""
        found = by_key(dictionaries)
        functions = dict(min=min, max=max, avg=statistics.fmean, median=statistics.median,
                         std=lambda values: statistics.stdev(values) if len(values) > 1 else 0)
        for name, function in functions.items():
            self.assertEqual(set(found), set(row[f"d_{name}"]), f"{message} keys of {name}")
            for key, values in found.items():
                self.assertNumber(function(values), row[f"d_{name}"][key], f"{message} {name} of {key!r}")
        keys = sorted(found)
        positions = positions if positions is not None else list(range(len(keys)))
        averages = [statistics.fmean(found[k]) for k in keys]
        for class_name in ("ScatterData", "LineData", "ErrorLines"):
            element, = elements(row["d_render-line"], class_name)
            self.assertNumbers(positions, element.x_values, f"{message} x of {class_name}")
            self.assertNumbers(averages, element.y_values, f"{message} y of {class_name}")
        bars, = elements(row["d_render-line"], "ErrorLines")
        deviations = [functions["std"](found[k]) for k in keys]
        self.assertNumbers(deviations, bars.err_neg, f"{message} deviations")
        self.assertNumbers(deviations, bars.err_pos, f"{message} deviations")

    def test_each_type_and_size(self):
        data = {
            "int": [{"a": 12, "b": 1}, {"a": 16}, {"a": 12, "b": 4}],
            "float": [{"a": 0.5}, {"a": -2.25}, {"a": 7.0}],
            "int and float": [{"a": 1}, {"a": 2.5}],
            "one row": [{"a": 3, "b": 9}],
            "two distinct values": [{"a": 12}, {"a": 16}],
            "constant": [{"a": 7}, {"a": 7}, {"a": 7}],
            "NaN values": [{"a": 1}, {"a": NAN}, {"a": 3}],
            "some empty dictionaries": [{}, {"a": 2}, {}],
            "true and false": [{"a": True}, {"a": False}, {"a": True}],
            "tiny": [{"a": 1e-90}, {"a": 3e-90}],
            "huge": [{"a": 1e90}, {"a": 3e90}],
            "near": [{"a": 1e9}, {"a": 1e9 + 1e-6}],
        }
        for name, cells in data.items():
            with self.subTest(name):
                row = self.analyze(cells)[0].iloc[0]
                self.assertEqual(len(cells), row["group_size"])
                self.assertKeyStatistics(cells, row, message=name)

    def test_infinite_values_are_left_out(self):
        cells = [{"a": 1, "b": INF}, {"a": INF, "b": -INF}, {"a": -INF}, {"a": 3}]
        summary_df, jobs = self.analyze(cells)
        self.assertKeyStatistics(cells, summary_df.iloc[0])
        self.draw(jobs)
        # Without any finite value there is nothing to draw
        summary_df, jobs = self.analyze([{"a": INF}])
        self.assertEqual({}, summary_df.iloc[0]["d_avg"])
        self.assertEqual([], summary_df.iloc[0]["d_render-line"])
        self.draw(jobs)

    def test_empty_cells(self):
        """Rows without a dictionary have no keys, also when the keys are combined."""
        cells = [{"a": 1}, None, NAN, {"a": 4, "b": 2}]
        dictionaries = [{"a": 1}, {"a": 4, "b": 2}]
        row = self.analyze(cells)[0].iloc[0]
        self.assertEqual(4, row["group_size"])
        self.assertKeyStatistics(dictionaries, row)
        analyzer = DictNumericAnalyzer(combine_keys_callable=lambda d: {"all": sum(d.values())})
        row = self.analyze(cells, analyzer=analyzer)[0].iloc[0]
        self.assertKeyStatistics([{"all": 1}, {"all": 6}], row)

    def test_groups_of_different_sizes_and_all(self):
        cells = [{"a": 1, "b": 2}, {"a": 10}, {"a": 3, "b": 8}, {"a": 30}, {"a": 40, "b": 1}]
        g = list("xyxyy")
        summary_df = self.analyze(cells, g=g, show_global=True)[0]
        self.assertEqual(["All", "x", "y"], sorted(summary_df.group_label))
        for _, row in summary_df.iterrows():
            group = [c for c, name in zip(cells, g) if row.group_label in (name, "All")]
            self.assertEqual(len(group), row.group_size)
            keys = sorted(by_key(cells))
            positions = [keys.index(k) for k in sorted(by_key(group))]
            self.assertKeyStatistics(group, row, positions=positions, message=row.group_label)

    def test_reference_group_is_ignored(self):
        summary_df = self.analyze([{"a": 1}, {"a": 3}], g=["x", "y"], reference_group="x")[0]
        for _, row in summary_df.iterrows():
            self.assertKeyStatistics([{"a": 1}] if row.group_label == "x" else [{"a": 3}], row)

    def test_positions_of_the_keys(self):
        cells = [{10: 1, 2: 2}, {2: 4}]
        analyzer = DictNumericAnalyzer()
        analyzer.x_by_key_value = True
        row = self.analyze(cells, analyzer=analyzer)[0].iloc[0]
        self.assertKeyStatistics(cells, row, positions=[2, 10])

        cells = [{"a": 1, "b": 2, "c": 3}]
        row = self.analyze(cells, key_to_x={"a": 30, "c": 10})[0].iloc[0]
        # Keys without a position are left out
        self.assertEqual({"a": 1, "c": 3}, row["d_avg"])
        line, = elements(row["d_render-line"], "LineData")
        self.assertNumbers([30, 10], line.x_values)
        self.assertNumbers([1, 3], line.y_values)

        analyzer = DictNumericAnalyzer()
        analyzer.key_order = ["c", "a"]
        row = self.analyze(cells, analyzer=analyzer)[0].iloc[0]
        line, = elements(row["d_render-line"], "LineData")
        self.assertNumbers([3, 1, 2], line.y_values)

    def test_combined_keys(self):
        def combine(dictionary):
            return {"low": sum(v for k, v in dictionary.items() if k < 10),
                    "high": sum(v for k, v in dictionary.items() if k >= 10)}

        cells = [{1: 1, 2: 2, 11: 3}, {1: 5}]
        row = self.analyze(cells, analyzer=DictNumericAnalyzer(combine_keys_callable=combine))[0].iloc[0]
        self.assertKeyStatistics([combine(c) for c in cells], row)

    def test_declared_line_of_dictionaries(self):
        cells = [None, {1: 2.0, 3: 1}, NAN, {1: 4.0}]
        row = self.declared(Line("d"), pd.DataFrame(dict(d=column(cells))))[0].iloc[0]
        self.assertEqual({1: 3.0, 3: 1.0}, row["d_avg"])
        line, = elements(row["d_render-line"], "LineData")
        self.assertNumbers([3, 1], line.y_values)

    def test_refused_types(self):
        for name, cells in {"text values": [{"a": "x"}, {"a": "y"}], "lists": [[1, 2], [3]],
                            "numbers": [1, 2], "keys of two types": [{1: 1, "a": 2}]}.items():
            with self.subTest(name), \
                    self.assertRaises((enb.tables.ColumnFailedError, AttributeError, TypeError)):
                self.analyze(cells)

    def test_without_any_key_it_fails(self):
        for name, cells in {"no rows": [], "empty dictionaries": [{}, {}]}.items():
            with self.subTest(name), self.assertRaises(IndexError):
                self.analyze(cells)

    def test_key_binner(self):
        """Each bin is the sum of the values of its keys, the last one also has the maximum, and keys outside are
        left out."""
        binner = HistogramKeyBinner(0, 10, 4)
        self.assertEqual(["[0.0,2.50)", "[2.50,5.0)", "[5.0,7.50)", "[7.50,10.0]"], binner.binned_keys)
        values = {0: 1, 2.5: 2, 2.49: 3, 10: 4, 11: 5, -1: 6, 5: 7}
        self.assertEqual([1 + 3, 2, 7, 4], list(binner(values).values()))
        normalized = HistogramKeyBinner(0, 10, 2, normalize=True)({1: 1, 6: 3, 20: 4})
        self.assertNumbers([1 / 8, 3 / 8], normalized.values())

    def test_key_binner_of_narrow_and_empty_ranges(self):
        """No count is lost when the names of the bins need more decimals, or the range is one value."""
        for low, high in ((0, 0.01), (0.001, 0.0011), (1000, 1000.001)):
            with self.subTest(low=low, high=high):
                binner = HistogramKeyBinner(low, high, 10)
                self.assertEqual(10, len(set(binner.binned_keys)))
                binned = binner({low + (i + 0.5) * (high - low) / 10: i + 1 for i in range(10)})
                self.assertEqual(list(range(1, 11)), list(binned.values()))
        self.assertEqual(2, sum(HistogramKeyBinner(5, 5, 3)({5: 2}).values()))
        self.assertEqual(1, sum(HistogramKeyBinner(5, 5, 3, normalize=True)({5: 2}).values()))
        self.assertEqual([0, 0, 0], list(HistogramKeyBinner(0, 6, 3, normalize=True)({}).values()))


if __name__ == "__main__":
    unittest.main()
