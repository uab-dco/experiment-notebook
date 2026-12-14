#!/usr/bin/env python3
"""Corner cases of the analyzers and summary tables: names of groups, categories and keys that are empty or look special,
missing values and very few rows. The numbers are compared with values computed without enb.
"""
__author__ = "Miguel Hernández-Cabronero"

import glob
import unittest

import numpy as np
import pandas as pd

from analyzer_stats import INF, NAN, AnalyzerStatsTest, column, elements, expected_statistics
import enb
from enb.analysis import (CDF, Boxplot, DictNumericAnalyzer, Histogram, Line, MeanBars, ScalarNumeric2DAnalyzer,
                          HistogramKeyBinner, LatexColumn,
                          ScalarNumeric3DAnalyzer, ScalarNumericAnalyzer, ScalarNumericJointAnalyzer, Scatter,
                          TwoNumericAnalyzer, write_latex_table)


class UnusualNamesInLegendsTest(AnalyzerStatsTest):
    """matplotlib leaves labels that are empty or start with "_" out of the legends, and warns if none is left."""

    NAMES = (["", "a"], ["_a", "b"], ["_a", "_b"], [""])

    def frame(self, names):
        return pd.DataFrame(dict(g=names * 2, x=range(2 * len(names)), y=range(2 * len(names))))

    def assertOneEntryPerName(self, names, jobs, message):
        legends = self.legend_texts(jobs)
        self.assertEqual(1, len(legends), f"{message}: {legends}")
        self.assertEqual(sorted(names), sorted(text.strip() for text in legends[0]), message)

    def test_scatter_and_line(self):
        for names in self.NAMES:
            for mode in ("scatter", "line"):
                _, jobs = self.reduce(TwoNumericAnalyzer(), self.frame(names), [("x", "y")], group_by="g",
                                      show_count=False, selected_render_modes=[mode])
                self.assertOneEntryPerName(names, jobs, f"{names} {mode}")

    def test_cdf(self):
        for names in self.NAMES:
            _, jobs = self.reduce(ScalarNumericAnalyzer(), self.frame(names), ["x"], group_by="g", show_count=False,
                                  selected_render_modes=["cdf"])
            self.assertOneEntryPerName(names, jobs, str(names))

    def test_dictionaries_drawn_together(self):
        for names in self.NAMES:
            df = pd.DataFrame(dict(g=names, d=column([{"k": 1.0, "j": 2.0} for _ in names])))
            _, jobs = self.reduce(DictNumericAnalyzer(), df, ["d"], group_by="g", show_count=False,
                                  combine_groups=True)
            self.assertOneEntryPerName(names, jobs, str(names))

    def test_surfaces_and_contours(self):
        for names in self.NAMES[:3]:
            df = pd.DataFrame(dict(g=[n for n in names for _ in range(4)], x=[0, 1, 0, 1] * 2, y=[0, 0, 1, 1] * 2,
                                   z=range(8)))
            for mode in ("surface", "contour"):
                _, jobs = self.reduce(ScalarNumeric3DAnalyzer(), df, [("x", "y", "z")], group_by="g", show_count=False,
                                      selected_render_modes=[mode], combine_groups=True)
                self.assertOneEntryPerName(names, jobs, f"{names} {mode}")

    def test_declared_plots(self):
        for names in (["", "a"], ["_a", "_b"]):
            df = pd.DataFrame(dict(v=names, x=["p", "q"], y=[1, 2], lists=column([[1], [2]]),
                                   keys=column([{name: 1.0} for name in names])))
            for spec in (Histogram("v", style="stacked"), Line("x", "y", group_by="v", show_count=False),
                         Scatter("x", "y", group_by="v", show_count=False),
                         CDF("lists", group_by="v", show_count=False),
                         Histogram("lists", group_by="v", show_count=False),
                         Histogram("keys", mode="pairs", show="sum", style="stacked")):
                _, jobs = self.declared(spec, df)
                texts = [text.strip() for legend in self.legend_texts(jobs) for text in legend]
                for name in names:
                    self.assertIn(name, texts, f"{names} {spec!r}")

class EmptyNameBaselineTest(AnalyzerStatsTest):
    """A baseline group (or category) whose name is the empty string is a baseline like any other."""

    #: The values of the baseline "" and of the group "a"
    BASE, OTHER = (1.0, 2.0, 6.0), (4.0, 9.0, 11.0)

    def setUp(self):
        super().setUp()
        self.df = pd.DataFrame(dict(g=[""] * 3 + ["a"] * 3, v=self.BASE + self.OTHER, w=self.BASE + self.OTHER))
        base = expected_statistics(self.BASE)["avg"]
        self.differences = {"": [v - base for v in self.BASE], "a": [v - base for v in self.OTHER]}

    def test_scalar_plots(self):
        for mode in ("histogram", "hbar", "boxplot", "cdf"):
            for shown in (True, False):
                analyzer = ScalarNumericAnalyzer()
                analyzer.show_reference_group = shown
                summary, jobs = self.reduce(analyzer, self.df, ["v"], group_by="g", reference_group="",
                                            selected_render_modes=[mode])
                for _, row in summary.iterrows():
                    self.assertStatistics(self.differences[row.group_label], row, "v", mode)
                job, = jobs
                self.assertIn("-referencegroup__.", job.output_path, mode)
                pds = job.pds_by_group_name
                if mode == "hbar":  # horizontal bars never have a row for the baseline
                    self.assertEqual(["a"], sorted(pds), mode)
                lines = {name: len([line for line in elements(plds, "VerticalLine") if line.x_values == [0]])
                         for name, plds in pds.items()}
                if "" in lines:
                    self.assertEqual(1 if shown else 0, lines[""], f"{mode} {shown}")
                self.assertEqual(1, lines["a"], f"{mode} {shown}")
                self.draw(jobs)

    def test_scatter(self):
        summary, jobs = self.reduce(TwoNumericAnalyzer(), self.df, [("v", "w")], group_by="g", reference_group="",
                                    selected_render_modes=["scatter"], show_count=False)
        for _, row in summary.iterrows():
            self.assertStatistics(self.differences[row.group_label], row, "w")
        kwargs = jobs[0].render_kwargs()
        self.assertEqual("V difference vs. ", kwargs["global_x_label"])
        self.assertEqual("W difference vs. ", kwargs["global_y_label"])
        self.assertIn("-referencegroup__.", jobs[0].output_path)
        everything = self.differences[""] + self.differences["a"]
        self.assertLessEqual(kwargs["x_min"], min(everything))
        self.assertGreaterEqual(kwargs["x_max"], max(everything))

    def test_the_limits_of_the_column_are_not_applied_to_the_differences(self):
        properties = {name: enb.tables.ColumnProperties(name, plot_min=0, plot_max=20) for name in ("v", "w")}
        _, jobs = self.reduce(TwoNumericAnalyzer(), self.df, [("v", "w")], group_by="g", reference_group="",
                              selected_render_modes=["scatter"], column_to_properties=properties)
        kwargs = jobs[0].render_kwargs()
        self.assertLess(kwargs["x_min"], 0)
        self.assertLess(kwargs["y_min"], 0)

    def test_the_baseline_column_of_a_joint_table_can_be_hidden(self):
        df = pd.DataFrame(dict(c=["", "", "b", "b"], r=["p", "q"] * 2, v=[1.0, 2, 4, 8]))
        analyzer = ScalarNumericJointAnalyzer()
        analyzer.show_reference_group = False
        _, jobs = self.reduce(analyzer, df, [("c", "r", "v")], reference_group="")
        table, = elements(jobs[0].pds_by_group_name["All"], "TableData")
        self.assertNotIn("", table.x_values)
        self.assertIn("b", table.x_values)

class EmptyNameCategoryTableTest(AnalyzerStatsTest):
    """The empty string is a category of a joint table, and its CSV and LaTeX headers say so (not "All")."""

    def test_headers_of_the_stored_tables(self):
        enb.config.options.analysis_dir = f"{self.tmp.name}/analysis"
        df = pd.DataFrame(dict(c=["", "", "b", "b"], r=["", "q", "", "q"], v=[1.0, 2, 4, 8]))
        analyzer = ScalarNumericJointAnalyzer()
        analyzer.show_global_row = analyzer.show_global_column = True
        self.reduce(analyzer, df, [("c", "r", "v")])
        with open(glob.glob(f"{self.tmp.name}/analysis/**/*-table.csv", recursive=True)[0]) as handle:
            lines = handle.read().split("## Statistic: avg\n")[1].splitlines()
        self.assertEqual([",,b,All", ",1.000,4.000,2.500", "q,2.000,8.000,5.000", "All,1.500,6.000,3.750"],
                         lines[1:5])
        with open(glob.glob(f"{self.tmp.name}/analysis/**/*-table.tex", recursive=True)[0]) as handle:
            table = handle.read().split("% Statistic: avg\n")[1].split(r"\end{tabular}")[0]
        rows = [[cell.strip() for cell in line.rstrip(" \\").split("&")] for line in table.splitlines() if "&" in line]
        self.assertEqual([["", r"\textbf{}", r"\textbf{b}", r"\textbf{All}"], r"\textbf{}"],
                         [rows[0], rows[1][0]])
        self.assertEqual([r"\textbf{}", r"\textbf{q}", r"\textbf{All}"], [row[0] for row in rows[1:]])

class ColormapWithoutPositionsTest(AnalyzerStatsTest):
    """A colormap without any sample that has a finite x and y is empty, it does not fail."""

    def test_no_finite_x_or_y(self):
        cases = {"no rows": [], "x all nan": [(NAN, 1.0, 2.0)], "y all nan": [(1.0, NAN, 2.0), (2.0, NAN, 3.0)],
                 "x only infinite": [(INF, 1.0, 2.0), (-INF, 2.0, 3.0)], "all nan": [(NAN, NAN, NAN)] * 3,
                 "no row has both": [(NAN, 1.0, 2.0), (1.0, NAN, 3.0)]}
        for name, rows in cases.items():
            df = pd.DataFrame(rows, columns=["x", "y", "z"], dtype=float)
            _, jobs = self.reduce(ScalarNumeric2DAnalyzer(), df, [("x", "y", "z")])
            matrix, = elements(jobs[0].pds_by_group_name["All"], "MatrixData")
            self.assertTrue(np.all(np.isnan(np.asarray(matrix.matrix_values, dtype=float))), name)
            self.draw(jobs)

class CellValuesWithoutDataTest(AnalyzerStatsTest):
    """Plots of lists and dictionaries without any value, and of rows none of which has a group."""

    def assertRefused(self, spec, cells):
        with self.assertRaisesRegex(ValueError, "there is no value to plot", msg=f"{spec!r} {cells}"):
            self.declared(spec, pd.DataFrame(dict(v=column(cells))))

    def test_lists_and_dictionaries_without_values(self):
        for cells in ([[]], [[], []], [[NAN]], [[NAN, NAN], [NAN]], [{}], [{"a": None}, {"a": NAN}]):
            for spec in (MeanBars("v"), Boxplot("v")):
                self.assertRefused(spec, cells)

    def test_boxplot_of_only_infinite_values(self):
        summary, jobs = self.declared(Boxplot("v"), pd.DataFrame(dict(v=column([[INF], [-INF]]))))
        self.assertEqual(0, len(jobs[0].pds_by_group_name["All"]))
        self.draw(jobs)

    def test_no_row_has_a_group(self):
        g = column([None, None])
        lists = pd.DataFrame(dict(v=column([[1], [2]]), g=g))
        texts = pd.DataFrame(dict(v=["a", "b"], g=g))
        dictionaries = pd.DataFrame(dict(v=column([{"a": 1}, {"b": 2}]), g=g))
        for spec, df in ((MeanBars("v", group_by="g"), lists), (Boxplot("v", group_by="g"), lists),
                         (Histogram("v", group_by="g"), lists), (CDF("v", group_by="g"), lists),
                         (Histogram("v", group_by="g"), texts), (Histogram("v", group_by="g", style="stacked"), texts),
                         (Histogram("v", group_by="g", style="heatmap"), texts),
                         (Histogram("v", group_by="g", mode="counts"), dictionaries)):
            _, jobs = self.declared(spec, df)
            self.assertEqual({}, jobs[0].pds_by_group_name, repr(spec))
            self.draw(jobs)

class EmptyKeyTest(AnalyzerStatsTest):
    """The empty string is a key of a dictionary like any other, also in the table of the plot."""

    def test_an_empty_key_that_is_a_series(self):
        pairs = pd.DataFrame(dict(v=column([{"": "x", "a": "y"}, {"": "x", "a": "x"}])))
        summary, _ = self.declared(Histogram("v", mode="pairs", show="sum"), pairs)
        self.assertEqual({("x", ""): 2, ("y", ""): 0, ("x", "a"): 1, ("y", "a"): 1},
                         {(row.key, row.series): row.value for row in summary.itertuples()})
        nested = pd.DataFrame(dict(v=column([{"": {"": 2, "a": 1}}, {"": {"a": 4}, "a": {"": 8}}])))
        summary, _ = self.declared(Histogram("v", mode="counts", show="sum", style="heatmap"), nested)
        self.assertEqual({("", ""): 2, ("a", ""): 5, ("", "a"): 8, ("a", "a"): 0},
                         {(row.key, row.series): row.value for row in summary.itertuples()})

class DefaultColumnsWithoutRowsTest(AnalyzerStatsTest):
    """Without target_columns, the numeric columns are analyzed, also if there are no rows."""

    def test_no_rows(self):
        df = pd.DataFrame(dict(name=pd.Series([], dtype=str), v=pd.Series([], dtype=float),
                               flag=pd.Series([], dtype=bool), n=pd.Series([], dtype=int)))
        summary, jobs = self.reduce(ScalarNumericAnalyzer(), df, None, selected_render_modes=["hbar"])
        row, = [row for _, row in summary.iterrows()]
        for name in ("v", "n"):
            self.assertStatistics([], row, name)
        self.assertEqual(["n", "v"], sorted(c[:-len("_avg")] for c in summary.columns if c.endswith("_avg")))
        self.assertEqual(2, len(jobs))

    def test_no_numeric_column(self):
        with self.assertRaisesRegex(ValueError, "numeric columns"):
            self.reduce(ScalarNumericAnalyzer(), pd.DataFrame(dict(name=pd.Series([], dtype=str))), None)

class JointTableWithoutRowsTest(AnalyzerStatsTest):
    def test_it_says_that_there_is_nothing_to_tabulate(self):
        df = pd.DataFrame(dict(c=pd.Series([], dtype=str), r=pd.Series([], dtype=str), v=pd.Series([], dtype=float)))
        for analysis_dir in ("", f"{self.tmp.name}/analysis"):
            enb.config.options.analysis_dir = analysis_dir
            with self.assertRaisesRegex(ValueError, "no category to tabulate"):
                self.reduce(ScalarNumericJointAnalyzer(), df, [("c", "r", "v")])

class BinnerWithoutFiniteKeysOrValuesTest(unittest.TestCase):
    def test_missing_values_are_not_added_and_keys_that_are_not_finite_are_outside_the_range(self):
        data = {1: 1.0, 2: NAN, 3: None, NAN: 3, INF: 1, -INF: 1, 7: 3}
        self.assertEqual([1, 3], list(HistogramKeyBinner(0, 10, 2)(data).values()))
        # As other keys outside the range, they are part of the total of the relative frequencies
        self.assertEqual([1 / 9, 3 / 9], list(HistogramKeyBinner(0, 10, 2, normalize=True)(data).values()))

    def test_nothing_to_add(self):
        for data in ({}, {1: NAN}, {NAN: NAN}, {1: None}):
            for normalize in (False, True):
                self.assertEqual([0, 0], list(HistogramKeyBinner(0, 10, 2, normalize)(data).values()), data)

class LatexValuesThatAreNotNumbersTest(AnalyzerStatsTest):
    """Statistics that are NaN or infinite (e.g. the deviation of one value) can be written in every format."""

    def row(self, values, statistic, fmt):
        path = f"{self.tmp.name}/t.tex"
        write_latex_table(pd.DataFrame(dict(g="a", v=values)), "g", [LatexColumn("v", statistic, fmt)], path)
        with open(path) as handle:
            return handle.read().splitlines()[4]

    def test_nan_and_infinity(self):
        cases = (([2.0], "std", "nan"), ([NAN, NAN], "mean", "nan"), ([INF, 1.0], "max", "inf"),
                 ([-INF, 1.0], "min", "-inf"), ([NAN], "range", "nan"), ([-INF, INF], "range", "-inf--inf"),
                 (pd.array([None, None], dtype="Int64"), "max", "<NA>"),
                 (pd.array([2], dtype="float32"), "std", "nan"))
        for values, statistic, expected in cases:
            for fmt in ("sci", "sci:3", "d", ".2f"):
                self.assertEqual(f"a & {expected} " + r"\\", self.row(values, statistic, fmt),
                                 f"{values} {statistic} {fmt}")

class LineOfOnlyInfiniteValuesTest(AnalyzerStatsTest):
    """Infinite values are left out: a Line of lists or dictionaries with no other value is drawn empty."""

    def test_it_draws(self):
        for cells in ([[INF], [-INF]], [{"a": INF}], [[INF, -INF]]):
            summary, jobs = self.declared(Line("v"), pd.DataFrame(dict(v=column(cells))))
            self.assertEqual({}, summary.iloc[0]["v_avg"])
            self.assertEqual([], jobs[0].pds_by_group_name["All"])
            self.draw(jobs)

class JointTableWithoutValuesTest(AnalyzerStatsTest):
    """Without any finite value, all the cells of a joint table are empty, also the one of all rows and columns."""

    def test_the_global_cell_is_empty(self):
        enb.config.options.analysis_dir = f"{self.tmp.name}/analysis"
        analyzer = ScalarNumericJointAnalyzer()
        analyzer.show_global_row = analyzer.show_global_column = True
        df = pd.DataFrame(dict(c=["p", "q"] * 2, r=["r", "r", "s", "s"], v=[NAN, INF, -INF, NAN]))
        summary, jobs = self.reduce(analyzer, df, [("c", "r", "v")])
        for name in ("avg", "count", "min", "max", "std", "median"):
            self.assertEqual({}, summary.iloc[0][f"c_r_v_{name}"], name)
        table, = elements(jobs[0].pds_by_group_name["All"], "TableData")
        self.assertEqual([[""] * 3] * 3, table.cell_text)
        with open(glob.glob(f"{self.tmp.name}/analysis/**/*-table.csv", recursive=True)[0]) as handle:
            lines = handle.read().split("## Statistic: avg\n")[1].splitlines()
        self.assertEqual([",p,q,All", "r,,,", "s,,,", "All,,,"], lines[1:5])
        self.draw(jobs)


if __name__ == "__main__":
    unittest.main()
