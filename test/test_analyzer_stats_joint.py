#!/usr/bin/env python3
"""Statistics of ScalarNumericJointAnalyzer (a table of a numeric column by two categories): each cell, the "All"
row and column, the text of the table and the stored CSV and LaTeX tables."""
__author__ = "Miguel Hernández-Cabronero"

import glob
import math
import os
import unittest

import numpy as np
import pandas as pd

from analyzer_stats import AnalyzerStatsTest, INF, NAN, STATISTICS, elements, expected_statistics
import enb
from enb.analysis import JointTable, ScalarNumericJointAnalyzer


def cells_of(columns, rows, values, x_headers=None, y_headers=None, show_global_row=True, show_global_column=True):
    """{(column category, row category): values} of the cells of the table, None being the "All" one."""
    found = {}
    for x, y, value in zip(columns, rows, values):
        if not math.isfinite(value):
            continue
        x, y = str(x), str(y)
        in_x = x_headers is None or x in x_headers
        in_y = y_headers is None or y in y_headers
        if in_x and in_y:
            found.setdefault((x, y), []).append(value)
        if in_x and show_global_column:  # the "All" column averages over the columns
            found.setdefault((None, y), []).append(value)
        if in_y and show_global_row:
            found.setdefault((x, None), []).append(value)
        if in_x and in_y and show_global_row and show_global_column:
            found.setdefault((None, None), []).append(value)
    return found


class JointStatsTest(AnalyzerStatsTest):
    def analyze(self, columns, rows, values, g=None, **kwargs):
        df = pd.DataFrame(dict(c=columns, r=rows, v=values))
        if g is not None:
            df["g"] = g
            kwargs["group_by"] = "g"
        return self.reduce(ScalarNumericJointAnalyzer(), df, [("c", "r", "v")], **kwargs)

    def assertCells(self, expected, row, message=""):
        for statistic in STATISTICS:
            found = row[f"c_r_v_{statistic}"]
            self.assertEqual(set(expected), set(found), f"{message} cells of {statistic}")
            for key, values in expected.items():
                self.assertNumber(expected_statistics(values)[statistic], found[key],
                                  f"{message} {statistic} of {key}")

    def assertTable(self, expected, row, x_categories, y_categories, message=""):
        """The text of the table: the average of each cell, empty without data."""
        table, = elements(row["('c', 'r', 'v')_render-table"], "TableData")
        self.assertEqual(x_categories, list(table.x_values), message)
        self.assertEqual(y_categories, list(table.y_values), message)
        text = [[f"{expected_statistics(expected[key])['avg']:.3f}" if key in expected else ""
                 for key in ((None if x == "All" else x, None if y == "All" else y) for x in x_categories)]
                for y in y_categories]
        self.assertEqual(text, [list(line) for line in table.cell_text], message)

    COLUMNS = list("AABBAAB")
    ROWS = list("pqpqpqp")

    def test_each_type_of_value(self):
        data = {
            "int": [1, 2, 3, 4, 5, 6, 8],
            "float": [1.5, -2.0, 3.25, 4.0, 5.0, 0.5, 8.0],
            "int and float": pd.Series([1, 2.5, 3, 4, 5, 6, 8], dtype=object),
            "constant": [7] * 7,
            "two distinct values": [12, 12, 16, 12, 16, 12, 12],
            "NaN and infinite": [1.5, NAN, 3.0, INF, 5.0, 6.0, -INF],
        }
        for name, values in data.items():
            with self.subTest(name):
                summary_df, jobs = self.analyze(self.COLUMNS, self.ROWS, values, show_global_row=True,
                                                show_global_column=True)
                row = summary_df.iloc[0]
                expected = cells_of(self.COLUMNS, self.ROWS, values)
                self.assertCells(expected, row, name)
                self.assertTable(expected, row, ["A", "B", "All"], ["p", "q", "All"], name)
                self.draw(jobs)

    def test_without_the_global_row_and_column(self):
        values = [1, 2, 3, 4, 5, 6, 8]
        row = self.analyze(self.COLUMNS, self.ROWS, values)[0].iloc[0]
        expected = cells_of(self.COLUMNS, self.ROWS, values, show_global_row=False, show_global_column=False)
        self.assertCells(expected, row)
        self.assertTable(expected, row, ["A", "B"], ["p", "q"])

    def test_one_row(self):
        row = self.analyze(["A"], ["p"], [3], show_global_row=True, show_global_column=True)[0].iloc[0]
        self.assertCells(cells_of(["A"], ["p"], [3]), row)
        self.assertTable(cells_of(["A"], ["p"], [3]), row, ["A"], ["p"])

    def test_without_finite_values_the_table_is_empty(self):
        row = self.analyze(["A"], ["p"], [NAN])[0].iloc[0]
        self.assertCells({}, row)
        self.assertTable({}, row, ["A"], ["p"])

    def test_groups(self):
        values, g = [1, 2, 3, 4, 5, 6, 8], list("mmmmnnn")
        summary_df = self.analyze(self.COLUMNS, self.ROWS, values, g=g)[0]
        for _, row in summary_df.iterrows():
            indices = [i for i in range(len(g)) if g[i] == row.group_label]
            expected = cells_of(*([column[i] for i in indices] for column in (self.COLUMNS, self.ROWS, values)),
                                show_global_row=False, show_global_column=False)
            self.assertEqual(len(indices), row.group_size)
            self.assertCells(expected, row, row.group_label)

    def test_reference_category(self):
        """The mean of the reference column (row) is subtracted from every row (column)."""
        values = [1.0, 2, 3, 4, 5, 6, 8]
        for reference in ("A", "p"):
            with self.subTest(reference):
                row = self.analyze(self.COLUMNS, self.ROWS, values, reference_group=reference)[0].iloc[0]
                keys = list(zip(self.COLUMNS, self.ROWS))
                if reference == "A":
                    base = {y: np.mean([v for v, k in zip(values, keys) if k == ("A", y)]) for y in "pq"}
                    differences = [v - base[y] for v, (_, y) in zip(values, keys)]
                else:
                    base = {x: np.mean([v for v, k in zip(values, keys) if k == (x, "p")]) for x in "AB"}
                    differences = [v - base[x] for v, (x, _) in zip(values, keys)]
                expected = cells_of(self.COLUMNS, self.ROWS, differences, show_global_row=False,
                                    show_global_column=False)
                self.assertCells(expected, row, reference)

    def test_categories_of_numbers(self):
        values = [1.0, 2, 3, 4, 5, 6, 8]
        data = {
            "integer rows": (self.COLUMNS, [1, 2, 1, 2, 1, 2, 1]),
            "integer columns": ([1, 1, 2, 2, 1, 1, 2], self.ROWS),
            "float rows": (self.COLUMNS, [0.5, 1.0, 0.5, 1.0, 0.5, 1.0, 0.5]),
            "integer and float columns": (pd.Series([1, 1, 2.5, 2.5, 1, 1, 2.5], dtype=object), self.ROWS),
        }
        for name, (columns, rows) in data.items():
            with self.subTest(name):
                expected = cells_of(columns, rows, values)
                x_categories = sorted({str(x) for x in columns}) + ["All"]
                y_categories = sorted({str(y) for y in rows}) + ["All"]
                row = self.analyze(columns, rows, values, show_global_row=True, show_global_column=True)[0].iloc[0]
                self.assertCells(expected, row, name)
                self.assertTable(expected, row, x_categories, y_categories, name)

    def test_reference_category_of_numbers(self):
        values = [1.0, 2, 3, 4, 5, 6, 8]
        columns, rows = [1, 1, 2, 2, 1, 1, 2], [3, 4, 3, 4, 3, 4, 3]
        for reference in (1, "1"):
            with self.subTest(reference=reference):
                row = self.analyze(columns, rows, values, reference_group=reference)[0].iloc[0]
                base = {3: (1 + 5) / 2, 4: (2 + 6) / 2}
                expected = cells_of(columns, rows, [v - base[y] for v, y in zip(values, rows)],
                                    show_global_row=False, show_global_column=False)
                self.assertCells(expected, row)
                table, = elements(row["('c', 'r', 'v')_render-table"], "TableData")
                self.assertEqual(["2"], list(table.x_values))

    def test_reference_category_of_integer_values(self):
        values = [1, 2, 3, 4, 5, 6, 8]
        row = self.analyze(self.COLUMNS, self.ROWS, values, reference_group="A")[0].iloc[0]
        base = {"p": (1 + 5) / 2, "q": (2 + 6) / 2}
        differences = [v - base[y] for v, y in zip(values, self.ROWS)]
        self.assertCells(cells_of(self.COLUMNS, self.ROWS, differences, show_global_row=False,
                                  show_global_column=False), row)

    def test_cells_without_reference_are_empty(self):
        columns, rows, values = list("AABB"), list("ppqp"), [1.0, 3.0, 10.0, 5.0]
        row = self.analyze(columns, rows, values, reference_group="A")[0].iloc[0]
        # The row q has no value of A to be compared with
        self.assertCells({("A", "p"): [-1, 1], ("B", "p"): [3]}, row)
        table, = elements(row["('c', 'r', 'v')_render-table"], "TableData")
        self.assertEqual([["3.000"], [""]], [list(line) for line in table.cell_text])

    def test_unknown_reference_category_is_ignored(self):
        values = [1, 2, 3, 4, 5, 6, 8]
        row = self.analyze(self.COLUMNS, self.ROWS, values, reference_group="z")[0].iloc[0]
        self.assertCells(cells_of(self.COLUMNS, self.ROWS, values, show_global_row=False,
                                  show_global_column=False), row)

    def test_header_lists(self):
        """The "All" cells are those of the categories in the lists."""
        columns, rows, values = list("AABBCCC"), list("pqpqrrr"), [1, 2, 3, 4, 5, 6, 8]
        for headers in (dict(x_header_list=["A", "B"]), dict(y_header_list=["p", "q"]),
                        dict(x_header_list=["A", "C"], y_header_list=["r", "p"])):
            with self.subTest(**{k: str(v) for k, v in headers.items()}):
                row = self.analyze(columns, rows, values, show_global_row=True, show_global_column=True,
                                   **headers)[0].iloc[0]
                expected = cells_of(columns, rows, values, x_headers=headers.get("x_header_list"),
                                    y_headers=headers.get("y_header_list"))
                # The "All" column (row) of the categories that are not shown is in the table of numbers too
                found = row["c_r_v_avg"]
                for key, cell_values in expected.items():
                    self.assertNumber(expected_statistics(cell_values)["avg"], found[key], str(key))
        row = self.analyze(columns, rows, values, x_header_list=["B", "A"])[0].iloc[0]
        table, = elements(row["('c', 'r', 'v')_render-table"], "TableData")
        self.assertEqual(["B", "A"], list(table.x_values))
        with self.assertRaises(ValueError):
            self.analyze(columns, rows, values, x_header_list=["Z"])

    def test_stored_tables(self):
        enb.config.options.analysis_dir = os.path.join(self.tmp.name, "analysis")
        values = [1, 2, 3, 4, 5, 6, 8]
        ScalarNumericJointAnalyzer().get_df(pd.DataFrame(dict(c=self.COLUMNS, r=self.ROWS, v=values)),
                                            [("c", "r", "v")], show_global_row=True, show_global_column=True)
        csv_path, = glob.glob(os.path.join(enb.config.options.analysis_dir, "**", "*.csv"), recursive=True)
        expected = cells_of(self.COLUMNS, self.ROWS, values)
        with open(csv_path) as csv_file:
            blocks = csv_file.read().split("## Statistic: ")[1:]
        self.assertEqual(sorted(STATISTICS), sorted(block.split("\n")[0] for block in blocks))
        for block in blocks:
            statistic, _, header, *lines = [line for line in block.split("\n") if line]
            self.assertEqual(",A,B,All", header)
            self.assertEqual(["p", "q", "All"], [line.split(",")[0] for line in lines])
            for line in lines:
                y, *texts = line.split(",")
                for x, text in zip(["A", "B", None], texts):
                    number = expected_statistics(expected[x, None if y == "All" else y])[statistic]
                    self.assertEqual(f"{number:d}" if statistic == "count" else f"{number:.3f}", text,
                                     f"{statistic} {x} {y}")

        with open(csv_path[:-4] + ".tex") as latex_file:
            tables = latex_file.read().split("\\begin{tabular}")[1:]
        self.assertEqual(6, len(tables))
        for statistic, table in zip(["avg", "count", "min", "max", "std", "median"], tables):
            lines = [line.rstrip("\\ ") for line in table.split("\n") if "&" in line]
            rows = [[text.strip() for text in line.split("&")] for line in lines[1:]]
            self.assertEqual(["\\textbf{p}", "\\textbf{q}", "\\textbf{All}"], [row[0] for row in rows])
            for (_, *texts), y in zip(rows, ["p", "q", None]):
                for x, text in zip(["A", "B", None], texts):
                    number = expected_statistics(expected[x, y])[statistic]
                    self.assertEqual(f"{number:d}" if statistic == "count" else f"{number:.3f}", text,
                                     f"{statistic} {x} {y}")

    def test_declared_table_of_true_false(self):
        """enb.Analysis takes true as 1 and false as 0, and leaves empty cells out."""
        df = pd.DataFrame(dict(a=["x", "x", "y", "y"], b=["p"] * 4,
                               v=pd.Series([True, False, True, None], dtype=object)))
        row = self.declared(JointTable("a", "b", "v"), df)[0].iloc[0]
        self.assertEqual({("x", "p"): 0.5, ("y", "p"): 1.0}, row["a_b_v_avg"])
        self.assertEqual({("x", "p"): 2, ("y", "p"): 1}, row["a_b_v_count"])

    def test_refused_types(self):
        for name, values in {"text": ["a", "b"], "true and false": [True, False]}.items():
            with self.subTest(name), self.assertRaises((enb.tables.ColumnFailedError, TypeError)):
                self.analyze(["A", "A"], ["p", "p"], values)
        with self.assertRaises(ValueError):
            self.analyze([], [], [])


if __name__ == "__main__":
    unittest.main()
