#!/usr/bin/env python3
"""What each kind of plot draws for each type of cell (numbers, true/false, text, lists, dictionaries, pictures), and
what it refuses."""
__author__ = "Miguel Hernández-Cabronero"

import os
import tempfile
import unittest

import numpy as np
import pandas as pd

import enb
from enb.analysis import (Analysis, Boxplot, CDF, Colormap, Contour, Histogram, Image, InputTypeError, JointTable,
                          Line, MeanBars, Scatter, Surface)


def cells(values):
    """A column whose cells are containers."""
    series = np.empty(len(values), dtype=object)
    for i, value in enumerate(values):
        series[i] = value
    return series


NUMBER_KEYS = [{0: 4, 1: 3, 2: 2}, {0: 6, 1: 5}]
TEXT_KEYS = [{"water": 2, "cloud": 6}, {"water": 4}]
TEXT_VALUES = [{"water": "A", "cloud": "B"}, {"water": "A", "cloud": "A"}, {"water": "B", "cloud": "B"}]
BOOL_VALUES = [{"water": True, "cloud": False}, {"water": True, "cloud": True}]
LISTS = [[1, 2, 3], [3, 4]]


def normal(key):
    """Keys are labels in the tables of the plots: compare them as text."""
    if isinstance(key, tuple):
        return tuple(normal(k) for k in key)
    if isinstance(key, (float, np.floating)):
        return f"{key:g}"
    return str(key)


class PlotInputsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = enb.config.options.plot_dir, enb.config.options.analysis_dir
        enb.config.options.plot_dir = os.path.join(self.tmp.name, "plots")
        enb.config.options.analysis_dir = os.path.join(self.tmp.name, "analysis")

    def tearDown(self):
        enb.config.options.plot_dir, enb.config.options.analysis_dir = self.previous
        self.tmp.cleanup()

    def draw(self, spec, **columns):
        """Draw one plot of a table with the given columns and return its request."""
        analysis = Analysis(df=pd.DataFrame(columns))
        analysis.plot(spec)
        request = analysis.run()[0]
        for path in analysis.figure_paths()[0]:
            self.assertGreater(os.path.getsize(path), 0)
        return request

    def table(self, request):
        """(key, series, value) rows of the plots of cells that are not numbers."""
        return [(normal(row.key), row.series, row.value) for row in request.summary_df.itertuples()]

    def values(self, request):
        """{key or (key, series): value} of the plots of cells that are not numbers."""
        return {normal(row.key if pd.isna(row.series) else (row.key, row.series)): row.value
                for row in request.summary_df.itertuples()}

    def assertValues(self, expected, request):
        expected = {normal(key): value for key, value in expected.items()}
        found = self.values(request)
        self.assertEqual(set(expected), set(found))
        for key, value in expected.items():
            self.assertAlmostEqual(value, found[key], places=6, msg=key)

    def elements(self, request, element_class):
        """The elements of a class in a plot of numbers."""
        column = next(c for c in request.summary_df.columns if "_render-" in c)
        return [element for row in request.summary_df[column] for element in row
                if type(element) is element_class]

    def axis_labels(self, request):
        """(x label, y label) of the first figure of a request, as drawn."""
        axes = []
        for job in request.jobs[:1]:
            job.config.modify_axes = axes.append
            result = job.render()
            self.assertTrue(result.ok, result.traceback)
        figure = axes[0].figure
        text = lambda label: "" if label is None else label.get_text()
        # The global y label is held by an extra transparent axes, which modify_axes does not see
        return (next((a.get_xlabel() for a in figure.axes if a.get_xlabel()), text(figure._supxlabel)),
                next((a.get_ylabel() for a in figure.axes if a.get_ylabel() and not a.get_frame_on()),
                     text(figure._supylabel)))

    def assertRefused(self, spec, message, **columns):
        analysis = Analysis(df=pd.DataFrame(columns))
        analysis.plot(spec)
        with self.assertRaisesRegex(enb.analysis.PlotBatchError, message):
            analysis.run()


class TestScatter(PlotInputsTest):
    def test_numbers_are_one_point_per_row(self):
        request = self.draw(Scatter("bpp", "psnr"), bpp=[1, 1, 2], psnr=[31, 34, 37])
        points, = self.elements(request, enb.analysis.draw.ScatterData)
        self.assertEqual([(1, 31), (1, 34), (2, 37)], list(zip(points.x_values, points.y_values)))
        self.assertEqual([], self.elements(request, enb.analysis.draw.ErrorLines))

    def test_average_and_deviations_on_request(self):
        request = self.draw(Scatter("bpp", "psnr", show_x_std=True), bpp=[1, 1, 2], psnr=[31, 34, 37])
        self.assertEqual(2, len(self.elements(request, enb.analysis.draw.ScatterData)))
        self.assertEqual(1, len(self.elements(request, enb.analysis.draw.ErrorLines)))

    def test_true_false_rows_on_the_same_spot_are_counted(self):
        request = self.draw(Scatter("method", "ok"), method=["A"] * 12 + ["B"] * 12,
                            ok=[True] * 9 + [False] * 3 + [True] * 4 + [False] * 8)
        found = [(row.key, bool(row.value)) for row in request.summary_df.itertuples()]
        self.assertEqual({("A", True): 9, ("A", False): 3, ("B", True): 4, ("B", False): 8},
                         {spot: found.count(spot) for spot in found})

    def test_text_on_x(self):
        request = self.draw(Scatter("method", "psnr"), method=list("AABB"), psnr=[31, 34, 37, 39])
        self.assertEqual([("A", 31), ("A", 34), ("B", 37), ("B", 39)], [(k, v) for k, _, v in self.table(request)])

    def test_every_value_of_lists_and_dictionaries(self):
        for column, expected in ((LISTS, [(0, 1), (1, 2), (2, 3), (0, 3), (1, 4)]),
                                 (NUMBER_KEYS, [(0, 4), (1, 3), (2, 2), (0, 6), (1, 5)]),
                                 (TEXT_KEYS, [("water", 2), ("cloud", 6), ("water", 4)])):
            request = self.draw(Scatter("values"), values=cells(column))
            self.assertEqual([(normal(k), v) for k, v in expected], [(k, v) for k, _, v in self.table(request)])

    def test_refusals(self):
        self.assertRefused(Scatter("bpp", "method"), "'method' holds text.*only accepted as x", bpp=[1], method=["A"])
        self.assertRefused(Scatter("x", "y"), "holds lists", x=cells(LISTS), y=[1, 2])
        self.assertRefused(Scatter("psnr"), "give two columns", psnr=[31, 34])
        self.assertRefused(Scatter("x", "y"), "holds pictures", x=cells([np.zeros((3, 3))]), y=[1])
        self.assertRefused(Scatter("method", "psnr", fit=True), "fit=True needs two columns of numbers",
                           method=list("AB"), psnr=[1, 2])
        with self.assertRaises(ValueError):
            Scatter("values", fit=True)


class TestLine(PlotInputsTest):
    def test_true_false_and_text_on_x(self):
        request = self.draw(Line("bpp", "ok"), bpp=[1, 2, 3], ok=[True, False, True])
        self.assertEqual([("1", 1), ("2", 0), ("3", 1)], [(k, v) for k, _, v in self.table(request)])
        request = self.draw(Line("level", "psnr"), level=["low", "mid", "high"], psnr=[31, 36, 39])
        self.assertEqual([("low", 31), ("mid", 36), ("high", 39)], [(k, v) for k, _, v in self.table(request)])

    def test_rows_with_the_same_x_are_averaged(self):
        data = dict(text=["p", "p", "p", "q", "q", "q"], number=[1, 1, 1, 2, 2, 2],
                    ok=[True, True, False, False, False, True], psnr=[1, 2, 6, 3, 4, 5])
        for x, keys in (("text", ["p", "q"]), ("number", [1, 2])):
            for y, means, stds in (("ok", [2 / 3, 1 / 3], None), ("psnr", [3, 4], [7 ** 0.5, 1])):
                with self.subTest(x=x, y=y):
                    if x == "number" and y == "psnr":
                        continue  # two columns of numbers: another analyzer, see test_plot_additions
                    request = self.draw(Line(x, y), **data)
                    line, *bars = next(iter(request.jobs[0].pds_by_group_name.values()))
                    np.testing.assert_allclose(means, line.y_values)
                    self.assertEqual(2, len(line.x_values))
                    self.assertEqual([str(k) for k in keys], [str(k) for k, _, _ in self.table(request)])
                    np.testing.assert_allclose(means, [v for _, _, v in self.table(request)])
                    if stds is None:
                        self.assertEqual([], bars)
                        self.assertEqual("Share of true: Ok", request.jobs[0].global_y_label)
                    else:
                        np.testing.assert_allclose(stds, bars[0].err_pos)
                        self.assertLess(request.jobs[0].config.y_min, 3 - 7 ** 0.5)
                    # Turned off: all the rows are joined
                    request = self.draw(Line(x, y, average_identical_x=False), **data)
                    line, *bars = next(iter(request.jobs[0].pds_by_group_name.values()))
                    self.assertEqual(6, len(line.y_values))
                    self.assertEqual([], bars)

    def test_bars_of_the_averaged_rows(self):
        data = dict(text=["p", "p", "q", "q"], ok=[True, False, True, True], psnr=[1, 3, 5, 9], g=list("aaaa"))
        for spec, count in ((Line("text", "psnr", show_y_std=False), 0), (Line("text", "ok", show_y_std=True), 1),
                            (Line("text", "psnr", group_by="g"), 1)):
            with self.subTest(spec=spec):
                request = self.draw(spec, **data)
                _, *bars = next(iter(request.jobs[0].pds_by_group_name.values()))
                self.assertEqual(count, len(bars))

    def test_options_of_the_bars_and_the_rows(self):
        data = dict(text=["p", "p", "q", "q"], psnr=[1, 3, 5, 9])
        request = self.draw(Line("text", "psnr", secondary_alpha=0.9, secondary_line_width=4,
                                 show_individual_samples=True), **data)
        _, bars, rows = next(iter(request.jobs[0].pds_by_group_name.values()))
        self.assertEqual((0.9, 4), (bars.alpha, bars.line_width))
        self.assertEqual([1, 3, 5, 9], list(rows.y_values))

    def test_average_per_position_or_key(self):
        for column, expected in ((LISTS, {0: 2, 1: 3, 2: 3}), (NUMBER_KEYS, {0: 5, 1: 4, 2: 2}),
                                 (TEXT_KEYS, {"water": 3, "cloud": 6}), (BOOL_VALUES, {"water": 1, "cloud": .5})):
            request = self.draw(Line("values"), values=cells(column))
            found = request.summary_df["values_avg"].iloc[0]
            self.assertEqual(expected, {key: float(value) for key, value in found.items()})

    def test_refusals(self):
        self.assertRefused(Line("psnr"), "give two columns", psnr=[31, 34])
        self.assertRefused(Line("x", "method"), "only accepted as x", x=[1], method=["A"])
        self.assertRefused(Line("values"), "must be numbers or true/false", values=cells([["a"]]))
        self.assertRefused(Line("values", order=[1, 0]), "keys are numbers", values=cells(LISTS))


class TestMeanBars(PlotInputsTest):
    def test_numbers_start_at_zero(self):
        request = self.draw(MeanBars("psnr", group_by="method"), method=list("AAB"), psnr=[31, 34, 37])
        self.assertEqual([32.5, 37], list(request.summary_df["psnr_avg"]))
        self.assertEqual(0, request.jobs[0].config.x_min)

    def test_share_of_true(self):
        request = self.draw(MeanBars("ok", group_by="method"), method=list("AAA"), ok=[True, True, False])
        self.assertAlmostEqual(2 / 3, request.summary_df["ok_avg"].iloc[0])

    def test_one_bar_per_position_or_key(self):
        for column, expected in ((LISTS, {0: 2, 1: 3, 2: 3}), (NUMBER_KEYS, {0: 5, 1: 4, 2: 2}),
                                 (TEXT_KEYS, {"water": 3, "cloud": 6}), (BOOL_VALUES, {"water": 1, "cloud": .5})):
            self.assertValues(expected, self.draw(MeanBars("values"), values=cells(column)))

    def test_refusals(self):
        self.assertRefused(MeanBars("winner"), "holds text", winner=list("AB"))
        self.assertRefused(MeanBars("preview"), "holds pictures", preview=cells([np.zeros((3, 3))]))


class TestBoxplot(PlotInputsTest):
    def test_one_box_per_position_or_key(self):
        for column, keys in (([[1, 5], [2, 6], [3, 7]], (0, 1)),
                             ([{"water": 1, "cloud": 5}, {"water": 2, "cloud": 6}, {"water": 3, "cloud": 7}],
                              ("water", "cloud"))):
            found = self.values(self.draw(Boxplot("values"), values=cells(column)))
            for key, numbers in zip(keys, ((1, 2, 3), (5, 6, 7))):
                self.assertEqual(numbers, tuple(found[normal((key, name))] for name in ("min", "median", "max")))

    def test_refusals(self):
        self.assertRefused(Boxplot("ok"), "holds true/false", ok=[True, False])
        self.assertRefused(Boxplot("winner"), "holds text", winner=list("AB"))


class TestHistogram(PlotInputsTest):
    def bars(self, request):
        bars, = self.elements(request, enb.analysis.draw.BarData)
        return list(bars.y_values)

    def test_numbers(self):
        request = self.draw(Histogram("psnr", bins=3), psnr=[31, 32, 32, 33, 36, 39])
        np.testing.assert_allclose([4 / 6, 1 / 6, 1 / 6], self.bars(request))

    def test_narrower_last_bar_shows_its_share(self):
        request = self.draw(Histogram("psnr", bin_width=4), psnr=[0, 1, 2, 5, 6, 7, 8, 9, 9, 10])
        np.testing.assert_allclose([.3, .3, .4], self.bars(request))

    def test_counted_values(self):
        self.assertValues({False: 1 / 3, True: 2 / 3}, self.draw(Histogram("ok"), ok=[True, True, False]))
        self.assertValues({"A": .5, "B": .25, "tie": .25},
                          self.draw(Histogram("winner"), winner=["A", "A", "B", "tie"]))
        self.assertValues({0: .25, 1: .375, 2: .375},
                          self.draw(Histogram("errors"), errors=cells([[0, 0, 1], [1, 1, 2, 2, 2]])))

    def test_order_of_labels(self):
        request = self.draw(Histogram("winner", order=["tie", "B", "A"]), winner=["A", "A", "B", "tie"])
        self.assertEqual(["tie", "B", "A"], [row[0] for row in self.table(request)])

    def test_the_y_label_of_a_histogram_of_numbers_says_what_the_bars_are(self):
        data = dict(psnr=[30, 31, 33, 35, 36, 40, 41, 42], g=list("aabbccdd"))
        request = self.draw(Histogram("psnr", group_by="g"), **data)
        label = self.axis_labels(request)[1]
        self.assertTrue(label.startswith("Relative frequency"), label)
        self.assertNotIn("Histogram", label)
        # The average and deviation are named only if they are drawn
        self.assertEqual("average" in label, len(self.elements(request, enb.analysis.draw.ScatterData)) > 0, label)
        request = self.draw(Histogram("psnr", group_by="g", show="sum"), **data)
        self.assertTrue(self.axis_labels(request)[1].startswith("Count"))

    def test_dictionary_of_counts(self):
        counts = cells([{0: 90, 1: 10}, {0: 200, 1: 800}])
        self.assertValues({0: 290 / 1100, 1: 810 / 1100}, self.draw(Histogram("q", mode="counts"), q=counts))

    def test_line_of_dictionaries_labels_its_axes(self):
        from enb.analysis import Line
        request = self.draw(Line("hist", group_by="g"), hist=cells(TEXT_KEYS), g=["a", "b"])
        self.assertEqual(("Key", "Hist"), self.axis_labels(request))
        request = self.draw(Line("hist", group_by="g"), hist=cells(NUMBER_KEYS), g=["a", "b"])
        self.assertEqual(("Key", "Hist"), self.axis_labels(request))
        request = self.draw(Line("hist", group_by="g"), hist=cells(LISTS), g=["a", "b"])
        self.assertEqual(("Position", "Hist"), self.axis_labels(request))
        request = self.draw(Line("hist", group_by="g", x_label="Bin"), hist=cells(NUMBER_KEYS), g=["a", "b"])
        self.assertEqual("Bin", self.axis_labels(request)[0])

    def test_dictionary_of_pairs(self):
        for show, expected in (("frequency", .5), ("mean", 3), ("sum", 6)):
            request = self.draw(Histogram("bits", mode="pairs", show=show), bits=cells(TEXT_KEYS))
            self.assertValues({"water": expected, "cloud": expected}, request)

    def test_shares_within_each_key(self):
        request = self.draw(Histogram("ok", mode="pairs", style="heatmap"), ok=cells(BOOL_VALUES))
        self.assertValues({(False, "water"): 0, (True, "water"): 1, (False, "cloud"): .5, (True, "cloud"): .5},
                          request)
        for style in ("heatmap", "stacked"):
            request = self.draw(Histogram("winner", mode="pairs", style=style), winner=cells(TEXT_VALUES))
            self.assertValues({("A", "water"): 2 / 3, ("B", "water"): 1 / 3, ("A", "cloud"): 1 / 3,
                               ("B", "cloud"): 2 / 3}, request)

    def test_dictionary_of_lists(self):
        column = cells([{"water": [1, 1], "cloud": [2, 3]}, {"water": [2], "cloud": [3]}])
        found = self.values(self.draw(Histogram("errors", mode="pairs"), errors=column))
        expected = {(1, "water"): 2 / 3, (2, "water"): 1 / 3, (2, "cloud"): 1 / 3, (3, "cloud"): 2 / 3}
        for key, value in found.items():
            self.assertAlmostEqual({normal(k): v for k, v in expected.items()}.get(key, 0), value, msg=key)

    def test_dictionary_of_dictionaries(self):
        column = cells([{"water": {"water": 8, "cloud": 2}, "cloud": {"cloud": 10}},
                        {"water": {"water": 10}, "cloud": {"water": 4, "cloud": 6}}])
        found = self.values(self.draw(Histogram("confusion", mode="counts", style="heatmap"), confusion=column))
        for key, value in {("water", "water"): .9, ("cloud", "water"): .1, ("water", "cloud"): .2,
                           ("cloud", "cloud"): .8}.items():
            self.assertAlmostEqual(value, found[normal(key)], msg=key)

    def test_refusals(self):
        self.assertRefused(Histogram("preview"), "holds pictures", preview=cells([np.zeros((3, 3))]))
        self.assertRefused(Histogram("bits"), 'mode="counts".*mode="pairs"', bits=cells(TEXT_KEYS))
        self.assertRefused(Histogram("psnr", mode="pairs"), "only applies to dictionary", psnr=[1, 2])
        self.assertRefused(Histogram("psnr", style="heatmap"), 'style="bars"', psnr=[1, 2])
        self.assertRefused(Histogram("psnr", show="mean"), "needs lists or dictionaries", psnr=[1, 2])

    def test_text_values_per_key_can_be_added(self):
        request = self.draw(Histogram("winner", mode="pairs", show="sum"), winner=cells(TEXT_VALUES))
        self.assertValues({("A", "water"): 2, ("B", "water"): 1, ("A", "cloud"): 1, ("B", "cloud"): 2}, request)


class TestCDF(PlotInputsTest):
    def test_lists_and_counts(self):
        request = self.draw(CDF("errors"), errors=cells([[0, 0, 1], [1, 2]]))
        self.assertValues({0: .4, 1: .8, 2: 1}, request)
        request = self.draw(CDF("q", mode="counts"), q=cells([{0: 90, 1: 10}, {0: 200, 1: 800}]))
        self.assertValues({0: 290 / 1100, 1: 1}, request)

    def test_refusals(self):
        self.assertRefused(CDF("preview"), "holds pictures", preview=cells([np.zeros((3, 3))]))
        self.assertRefused(CDF("ok"), "holds true/false", ok=[True, False])


class TestSeveralColumns(PlotInputsTest):
    def test_colormap_of_dictionaries(self):
        column = cells([{(0, 0): 4, (0, 1): 6, (1, 0): 2, (1, 1): 3}, {(0, 0): 6, (0, 1): 6, (1, 0): 4, (1, 1): 5}])
        request = self.draw(Colormap("bits"), bits=column)
        self.assertValues({(0, 0): 5, (0, 1): 6, (1, 0): 3, (1, 1): 4}, request)
        self.assertRefused(Colormap("bits"), "keys", bits=cells(TEXT_KEYS))

    def test_joint_table(self):
        request = self.draw(JointTable("method", "set", "ok"), method=list("AAB"), set=["s1"] * 3,
                            ok=[True, False, True])
        self.assertEqual({("A", "s1"): .5, ("B", "s1"): 1},
                         dict(request.summary_df["method_set_ok_avg"].iloc[0]))

    def test_numbers_only(self):
        for plot in (Colormap, Surface, Contour):
            self.assertRefused(plot("x", "y", "z"), "'z' holds text", x=[0, 1], y=[0, 1], z=list("ab"))

    def test_picture(self):
        analysis = Analysis(df=pd.DataFrame({"preview": cells([np.arange(12.0).reshape(3, 4)])}))
        analysis.plot(Image("preview"))
        analysis.run()
        self.assertGreater(os.path.getsize(analysis.figure_paths()[0][0]), 0)

    def test_empty_table_is_one_clear_error_for_every_plot(self):
        columns = dict(a=[], b=[], c=[])
        for spec in (Scatter("a", "b"), Line("a", "b"), Histogram("a"), Boxplot("a"), MeanBars("a"), CDF("a"),
                     Colormap("a", "b", "c"), Surface("a", "b", "c"), Contour("a", "b", "c"),
                     JointTable("a", "b", "c"), Scatter("a", "b", group_by="c"), Scatter("a", "b", facet_by="c")):
            with self.subTest(spec=repr(spec)):
                self.assertRefused(spec, f"{type(spec).__name__} has nothing to plot: the table has no rows",
                                   **columns)

    def test_a_selection_without_rows_is_one_clear_error(self):
        self.assertRefused(Scatter("a", "b", where="a > 10"), r"Scatter has nothing to plot: where='a > 10' selects no row",
                           a=[1, 2], b=[3, 4])
        self.assertRefused(Boxplot("a", where=lambda df: df[df.a > 10]), "Boxplot has nothing to plot: where=",
                           a=[1, 2])

    def test_the_other_plots_are_drawn_when_one_has_no_rows(self):
        analysis = Analysis(df=pd.DataFrame(dict(a=[1, 2, 3], b=[3, 4, 6])))
        analysis.plot(Scatter("a", "b", where="a > 10"))
        analysis.plot(Scatter("b", "a"))
        with self.assertRaisesRegex(enb.analysis.PlotBatchError, "(?s)1 plot.*failed.*has nothing to plot"):
            analysis.run()
        (empty,), (drawn,) = analysis.figure_paths()
        self.assertFalse(os.path.exists(empty))
        self.assertGreater(os.path.getsize(drawn), 0)

    def test_the_error_is_a_value_error(self):
        self.assertTrue(issubclass(InputTypeError, ValueError))


if __name__ == "__main__":
    unittest.main()
