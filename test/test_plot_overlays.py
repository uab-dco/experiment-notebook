#!/usr/bin/env python3
"""Tests of what overlays a plot: labeled extra elements in the legend (also with facet_by and in grids), reference
lines whose position depends on the data, `draw_as` (markers, line or both for each group) and the spread bars
(`x_spread`, `y_spread`, `center`, `spread_clip`). The figures are inspected through their matplotlib axes (no image is
opened), by drawing the jobs in the test process.
Run by test_all.py; alone: `cd test && ./test_plot_overlays.py`.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/14"

import os
import pickle
import shutil
import tempfile
import unittest
import unittest.mock

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd
from matplotlib import pyplot as plt

import enb
from enb.analysis.analyzers import _spread
from enb.config import options

import aanalysis_reference_cases as cases

options.cpu_limit = 2
A = enb.analysis


class Env(unittest.TestCase):
    """Temporary plot and analysis directories, the test dataframe (4 codecs, 3 corpora) and ways to draw the figures
    of an analyzer or of a declared plot in this process and get their axes."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_plot_overlays_")
        self.saved = (options.plot_dir, options.analysis_dir, os.getcwd())
        options.plot_dir = os.path.join(self.tmp, "plots")
        options.analysis_dir = os.path.join(self.tmp, "analysis")
        self.df = cases.make_df()
        self.cp = cases.column_to_properties(self.df)
        patcher = unittest.mock.patch.object(enb.logger, "warn")
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self.saved[:2]
        os.chdir(self.saved[2])
        shutil.rmtree(self.tmp, ignore_errors=True)
        plt.close("all")

    def render(self, analyzer, request):
        """Reduce a planned request and draw its figures here. Return (jobs, the axes of each panel or group)."""
        axes = []
        analyzer._queue.remove(request)
        analyzer._normalize_request(request)
        _, jobs = analyzer._reduce_request(request)
        for job in jobs:
            job.config.modify_axes = axes.append
            result = job.render()
            self.assertTrue(result.ok, result.traceback)
        return jobs, axes

    def draw(self, analyzer, df=None, **kwargs):
        """The older interface: options that are attributes of the analyzer are set on it."""
        for name in [k for k in kwargs if hasattr(analyzer, k) and not callable(getattr(analyzer, k))]:
            setattr(analyzer, name, kwargs.pop(name))
        return self.render(analyzer, analyzer.plan(
            full_df=self.df if df is None else df, column_to_properties=self.cp, **kwargs))

    def declared(self, spec, df=None):
        """A plot of enb.Analysis."""
        analysis = enb.Analysis(df=self.df if df is None else df)
        analysis.plot(spec)
        properties = getattr(analysis.experiment, "column_to_properties", None)
        analyzer, request = analysis._plan(spec, spec.target_columns[0], "stem",
                                           analysis._selected(spec, analysis.df), properties)
        return self.render(analyzer, request)

    def line(self, df=None, **kwargs):
        kwargs = dict(dict(target_columns=[("rate", "psnr")], group_by="codec", selected_render_modes=["line"]),
                      **kwargs)
        return self.draw(A.TwoNumericAnalyzer(), df, **kwargs)

    def scatter(self, df=None, **kwargs):
        kwargs = dict(dict(target_columns=[("rate", "psnr")], group_by="codec", selected_render_modes=["scatter"]),
                      **kwargs)
        return self.draw(A.TwoNumericAnalyzer(), df, **kwargs)


CODECS = [f"codec{i}" for i in range(4)]


def legend_texts(legend):
    return [text.get_text() for text in legend.get_texts()]


def lines_by_label(axes):
    return {line.get_label(): line for line in axes.get_lines() if not line.get_label().startswith("_")}


def bar_segments(axes, vertical):
    """The (position, low, high) of every error bar of the axes, vertical or horizontal, sorted."""
    found = []
    for container in axes.containers:
        for collection in getattr(container, "lines", ((), (), ()))[2]:
            for segment in collection.get_segments():
                segment = np.asarray(segment)
                along, across = (1, 0) if vertical else (0, 1)
                if np.isclose(segment[0, across], segment[1, across]) \
                        and not np.isclose(segment[0, along], segment[1, along]):
                    found.append((segment[0, across], segment[0, along], segment[1, along]))
    return sorted(found)


def two_groups_df(inf_in_a=False, nan_in_a=False):
    """Group a has 10 samples, with known values; group b has 5."""
    a_y = np.array([2.0, 4, 6, 8, 10, 12, 14, 16, 18, 20])
    if inf_in_a:
        a_y[-1] = np.inf
    df = pd.DataFrame(dict(g=["a"] * 10 + ["b"] * 5, x=[*np.arange(1.0, 11.0), 20, 21, 22, 23, 24],
                           y=[*a_y, 1, 2, 3, 4, 5]))
    if nan_in_a:
        df = pd.concat([df, pd.DataFrame(dict(g=["a"], x=[np.nan], y=[np.nan]))], ignore_index=True)
    return df


def quantizer_df():
    """Two families, four quantization steps, six images each; some images are lossless (infinite SQNR)."""
    rng = np.random.default_rng(3)
    rows = []
    for family in ("U", "D"):
        for step in (1, 2, 4, 8):
            for image in range(6):
                rate = 6.0 - np.log2(step) + rng.normal(0, 0.2) + (0.3 if family == "D" else 0)
                sqnr = 6.02 * rate + rng.normal(0, 1)
                if step == 1 and image < 2:
                    sqnr = np.inf
                rows.append(dict(fam=family, step=step, rate=rate, sqnr=sqnr))
    return pd.DataFrame(rows)


class TestExtraElementsInTheLegend(Env):
    def target(self, **kwargs):
        return A.HorizontalLine(40, **dict(dict(label="Target", line_style="--", color="k"), **kwargs))

    def test_after_the_groups(self):
        _, axes = self.line(extra_plds=[self.target(), A.VerticalLine([3, 4], label="v", color="k")])
        self.assertEqual(CODECS + ["Target", "v"], legend_texts(axes[0].get_legend()))

    def test_title_and_inside(self):
        _, axes = self.line(extra_plds=[self.target()])
        axes[0].figure.canvas.draw()
        self.assertGreaterEqual(axes[0].get_legend().get_window_extent().y0, axes[0].get_window_extent().y1 - 1)
        _, axes = self.line(extra_plds=[self.target()], legend_position="lower right")
        axes[0].figure.canvas.draw()
        self.assertEqual(CODECS + ["Target"], legend_texts(axes[0].get_legend()))
        self.assertLessEqual(axes[0].get_legend().get_window_extent().y1, axes[0].get_window_extent().y1)

    def test_show_legend_false_hides_the_groups_only(self):
        _, axes = self.line(extra_plds=[self.target()], show_legend=False)
        self.assertEqual(["Target"], legend_texts(axes[0].get_legend()))

    def test_unlabeled_elements_do_not_change_the_legend(self):
        _, axes = self.line(extra_plds=[A.HorizontalLine([40, 41.5])])
        self.assertEqual(CODECS, legend_texts(axes[0].get_legend()))

    def test_scatter_boxplot_bars_histogram_and_cdf(self):
        reference = lambda: [A.VerticalLine(2.5, label="Ref", color="k")]
        _, axes = self.scatter(extra_plds=reference())
        self.assertEqual(CODECS + ["Ref"], legend_texts(axes[0].get_legend()))
        for mode in ("boxplot", "hbar", "histogram"):
            with self.subTest(mode=mode):
                _, axes = self.draw(A.ScalarNumericAnalyzer(), target_columns=["rate"], group_by="codec",
                                    selected_render_modes=[mode], extra_plds=reference())
                self.assertEqual("Ref", legend_texts(axes[0].get_legend())[0])
                # Groups drawn in subplots of their own list the reference once, in the first one
                self.assertEqual(1, sum(1 for axis in dict.fromkeys(axes) if axis.get_legend() is not None
                                        and "Ref" in legend_texts(axis.get_legend())))
        _, axes = self.draw(A.ScalarNumericAnalyzer(), target_columns=["rate"], group_by="codec",
                            selected_render_modes=["cdf"], extra_plds=reference())
        self.assertEqual([f"{c} (40)" for c in CODECS] + ["Ref"], legend_texts(axes[0].get_legend()))

    def test_one_shared_legend_in_facets(self):
        _, axes = self.line(facet_by="corpus", extra_plds=[self.target()])
        self.assertEqual(CODECS + ["Target"], legend_texts(axes[0].figure.legends[0]))
        self.assertEqual(1, len(axes[0].figure.legends))
        self.assertTrue(all(axis.get_legend() is None for axis in axes))

    def test_facet_legend_each_and_none(self):
        _, axes = self.line(facet_by="corpus", extra_plds=[self.target()], facet_legend="each")
        for axis in axes:
            self.assertEqual(CODECS + ["Target"], legend_texts(axis.get_legend()))
        _, axes = self.line(facet_by="corpus", extra_plds=[self.target()], facet_legend=None)
        self.assertEqual([], axes[0].figure.legends)
        self.assertTrue(all(axis.get_legend() is None for axis in axes))

    def test_grid(self):
        analysis = enb.Analysis(df=self.df)
        legends = []
        keep = A.Custom(lambda axes: legends.append(([legend_texts(l) for l in axes.figure.legends],
                                                     axes.get_legend())))
        analysis.plot(A.Grid([[A.Line("rate", "psnr", group_by="codec", extra=[self.target(), keep]),
                               A.Line("rate", "psnr", group_by="codec")]], name="grid"))
        analysis.run()
        jobs = [analysis._figure_of_cells(spec, transform, analysis._outputs_of(spec, transform)[0], None)
                for spec, transform in analysis.plots]
        legends.clear()
        for job in jobs:
            result = job.render()
            self.assertTrue(result.ok, result.traceback)
        self.assertEqual([([CODECS + ["Target"]], None)], legends)

    def test_groups_of_two_columns(self):
        _, axes = self.line(group_by=["family", "corpus"], extra_plds=[self.target()])
        texts = [legend_texts(artist) for artist in axes[0].get_children()
                 if isinstance(artist, matplotlib.legend.Legend)]
        self.assertEqual(1, sum(t.count("Target") for t in texts))


class TestPositionsFromData(Env):
    @staticmethod
    def positions(axes, label, axis="y"):
        line = [line for line in axes.get_lines() if line.get_label() == label]
        return [getattr(found, f"get_{axis}data")()[0] for found in line]

    def test_function_of_the_data(self):
        _, axes = self.line(extra_plds=[A.HorizontalLine(lambda df: df.psnr.mean(), label="Mean")])
        np.testing.assert_allclose([self.df.psnr.mean()], self.positions(axes[0], "Mean"))

    def test_the_data_are_those_of_the_plot(self):
        spec = A.Line("rate", "psnr", group_by="codec", where="corpus == 'corp1'",
                      extra=A.HorizontalLine(lambda df: df.psnr.mean(), label="Mean"))
        _, axes = self.declared(spec)
        np.testing.assert_allclose([self.df[self.df.corpus == "corp1"].psnr.mean()],
                                   self.positions(axes[0], "Mean"))

    def test_several_positions_and_none(self):
        element = A.VerticalLine([1, lambda df: [2.0, 3.0], lambda df: None, lambda df: np.nan], label="v")
        jobs, axes = self.line(extra_plds=[element])
        self.assertEqual([1.0, 2.0, 3.0], list(jobs[0].extra_plds[0].x_position))
        self.assertEqual(3, len(element.x_position) - 1, "the element given by the user is not changed")

    def test_per_panel_dict_and_function(self):
        extra = [A.HorizontalLine({"corp0": 40, "corp2": 48}, label="Target", color="k"),
                 A.HorizontalLine(lambda df: df.psnr.mean(), label="Mean", line_style=":")]
        _, axes = self.line(facet_by="corpus", extra_plds=extra)
        self.assertEqual([[40], [], [48]], [self.positions(axis, "Target") for axis in axes])
        for corpus, axis in zip(("corp0", "corp1", "corp2"), axes):
            np.testing.assert_allclose([self.df[self.df.corpus == corpus].psnr.mean()], self.positions(axis, "Mean"))
        self.assertEqual(CODECS + ["Target", "Mean"], legend_texts(axes[0].figure.legends[0]))

    def test_facet_boxplot(self):
        _, axes = self.draw(A.ScalarNumericAnalyzer(), target_columns=["rate"], group_by="codec",
                            selected_render_modes=["boxplot"], facet_by="corpus",
                            extra_plds=[A.VerticalLine({"corp0": 2.5, "corp1": 3, "corp2": 3.5}, label="Ref")])
        self.assertEqual([[2.5], [3], [3.5]], [self.positions(axis, "Ref", "x") for axis in axes])

    def test_errors(self):
        with self.assertRaisesRegex(ValueError, "no facet_by"):
            self.line(extra_plds=[A.HorizontalLine({"corp0": 40})])
        with self.assertRaisesRegex(ValueError, "not a number"):
            self.line(extra_plds=[A.HorizontalLine(lambda df: "40")])
        with self.assertRaisesRegex(ValueError, "depends on the data"):
            A.HorizontalLine(lambda df: 1).render(plt.figure().gca())

    def test_the_names_of_files_do_not_depend_on_the_identity_of_the_function(self):
        def paths():
            analysis = enb.Analysis(df=self.df)
            for factor in (1, 2):
                analysis.plot(A.Line("rate", "psnr", extra=A.HorizontalLine(lambda df: df.psnr.mean() * factor)))
            return analysis.figure_paths()

        self.assertEqual(paths(), paths())


class TestDrawAs(Env):
    def test_markers_line_and_both(self):
        _, axes = self.line(draw_as={"codec0": "markers", "codec1": "line"})
        lines = lines_by_label(axes[0])
        self.assertEqual("None", lines["codec0"].get_linestyle())
        self.assertNotEqual("None", lines["codec0"].get_marker())
        self.assertEqual("None", lines["codec1"].get_marker())
        self.assertEqual("-", lines["codec1"].get_linestyle())
        for name in ("codec2", "codec3"):
            self.assertEqual("-", lines[name].get_linestyle())
            self.assertNotEqual("None", lines[name].get_marker())
        legend = axes[0].get_legend()
        handles = dict(zip(legend_texts(legend), legend.legend_handles))
        self.assertEqual("None", handles["codec0"].get_linestyle())
        self.assertEqual("None", handles["codec1"].get_marker())

    def test_star_and_vary_line_styles(self):
        _, axes = self.line(draw_as={"codec0": "markers", "*": "line"}, vary_line_styles=True)
        lines = lines_by_label(axes[0])
        self.assertEqual("None", lines["codec0"].get_linestyle())
        self.assertEqual(3, len({lines[c].get_linestyle() for c in CODECS[1:]}))
        self.assertTrue(all(lines[c].get_marker() == "None" for c in CODECS[1:]))

    def test_model_and_simulation(self):
        rate = np.arange(1.0, 6.0)
        df = pd.concat([pd.DataFrame(dict(who="Simulation", r=np.repeat(rate, 3),
                                          s=np.repeat(rate, 3) * 6 + [0.3, -0.3, 0] * 5)),
                        pd.DataFrame(dict(who="Model", r=rate, s=rate * 6))], ignore_index=True)
        _, axes = self.declared(A.Line("r", "s", group_by="who",
                                       draw_as={"Simulation": "markers", "Model": "line"}), df)
        lines = lines_by_label(axes[0])
        # A line averages the rows with the same x, also those of a group drawn with markers only
        np.testing.assert_allclose(rate, lines["Simulation"].get_xdata())
        self.assertEqual("None", lines["Simulation"].get_linestyle())
        self.assertEqual("None", lines["Model"].get_marker())
        self.assertEqual(["Model", "Simulation"], legend_texts(axes[0].get_legend()))

    def test_scatter(self):
        _, axes = self.scatter(draw_as={"codec0": "line", "codec1": "both"})
        lines = lines_by_label(axes[0])
        self.assertEqual(40, len(lines["codec0"].get_xdata()))
        self.assertEqual("None", lines["codec0"].get_marker())
        self.assertEqual(sorted(lines["codec0"].get_xdata()), list(lines["codec0"].get_xdata()))
        self.assertNotEqual("None", lines["codec1"].get_marker())
        self.assertEqual(CODECS, legend_texts(axes[0].get_legend()))
        self.assertEqual({"codec2", "codec3"},
                         {c.get_label() for c in axes[0].collections if c.get_label().startswith("codec")})

    def test_facets_and_groups_of_two_columns(self):
        _, axes = self.line(facet_by="corpus", draw_as={"codec0": "markers"})
        for axis in axes:
            self.assertEqual("None", lines_by_label(axis)["codec0"].get_linestyle())
        for name in ("fam0, corp0", ("fam0", "corp0")):
            _, axes = self.line(group_by=["family", "corpus"], draw_as={name: "line"})
            self.assertEqual(1, len([line for line in axes[0].get_lines()
                                     if len(line.get_xdata()) > 2 and line.get_marker() == "None"]))

    def test_validation(self):
        for value, message in (({"codec0": "marker"}, "Did you mean 'markers'"), ({"codec0": "dots"}, "must be one of"),
                               ("line", "must be a dict")):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, message):
                _spread.parse_draw_as(value)
        with self.assertRaisesRegex(ValueError, "Did you mean 'codec1'"):
            self.line(draw_as={"codex1": "line"})
        with self.assertRaisesRegex(ValueError, "does not exist"):
            self.scatter(draw_as={"nothing": "line"})
        analysis = enb.Analysis(df=self.df)
        with self.assertRaisesRegex(ValueError, "Did you mean 'markers'"):
            analysis.plot(A.Line("rate", "psnr", group_by="codec", draw_as={"codec0": "marker"}))


class TestSpreadStatistics(unittest.TestCase):
    def test_center_and_ends(self):
        values = np.arange(1.0, 12.0)
        self.assertEqual((6.0, 1.0, 11.0), _spread.center_and_ends(values, ("minmax",), "mean"))
        self.assertEqual((6.0, np.quantile(values, 0.25), np.quantile(values, 0.75)),
                         _spread.center_and_ends(values, _spread.parse_spread("iqr", "x"), "mean"))
        center, low, high = _spread.center_and_ends(values, ("std",), "mean")
        self.assertAlmostEqual(np.std(values, ddof=1), high - center)
        self.assertEqual((2.0, None, None), _spread.center_and_ends([1.0, 2.0, 12.0], None, "median"))
        self.assertEqual((0.1, 0.1, 0.1), _spread.center_and_ends([0.1] * 3, ("minmax",), "mean"))

    def test_nan_and_infinities(self):
        clean = [1.0, 2.0, 3.0, 4.0]
        for spread in (("minmax",), _spread.parse_spread("iqr", "x")):
            self.assertEqual(_spread.center_and_ends(clean, spread, "mean"),
                             _spread.center_and_ends(clean + [np.nan], spread, "mean"))
        self.assertEqual((2.5, 1.0, np.inf), _spread.center_and_ends(clean + [np.inf], ("minmax",), "mean"))
        self.assertEqual((2.5, -np.inf, 4.0), _spread.center_and_ends([-np.inf] + clean, ("minmax",), "median"))
        self.assertEqual((2.0, 1.75, np.inf),
                         _spread.center_and_ends([1.0, 2.0, 3.0, np.inf], ("quantiles", 0.25, 0.9), "mean"))
        center, low, _ = _spread.center_and_ends([np.nan], ("minmax",), "mean")
        self.assertTrue(np.isnan(center) and np.isnan(low))

    def test_options_are_checked(self):
        for value, message in (("minmx", "Did you mean 'minmax'"), ((0.9, 0.1), "quantiles must satisfy"),
                               ((0.1, 0.5, 0.9), "not valid"), (0.5, "not valid"), ("std", "show_x_std")):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, message):
                _spread.parse_spread(value, "x_spread")
        self.assertEqual(("quantiles", 0.0, 1.0), _spread.parse_spread([0, 1], "x_spread"))
        with self.assertRaisesRegex(ValueError, "Did you mean 'median'"):
            _spread.parse_center("medain")
        self.assertEqual((None, 70.0), _spread.parse_spread_clip(70))
        self.assertEqual((0.0, 70.0), _spread.parse_spread_clip((0, 70)))
        for value in ("a", float("inf"), (1, 2, 3)):
            with self.assertRaises(ValueError):
                _spread.parse_spread_clip(value)


class TestErrorLines(unittest.TestCase):
    """The bars may miss their point (negative lengths) and go to infinity."""

    def tearDown(self):
        plt.close("all")

    def draw(self, x, y, low, high, vertical=True, **kwargs):
        axes = plt.figure().gca()
        centers = np.array(y if vertical else x, dtype=float)
        bars = A.ErrorLines(x_values=x, y_values=y, err_neg_values=list(centers - low),
                            err_pos_values=list(high - centers), vertical=vertical, marker_size=0, **kwargs)
        bars.render(axes)
        axes.set_xlim(0, 10)
        axes.set_ylim(0, 10)
        bars.finish(axes, [])
        return axes, bars

    def test_plain_and_missing_the_point(self):
        axes, _ = self.draw([1, 2], [5, 5], np.array([3, 6]), np.array([8, 9]))
        self.assertEqual([(1, 3, 8), (2, 6, 9)], bar_segments(axes, True))
        axes, _ = self.draw([5], [2], np.array([6]), np.array([9]), vertical=False)
        self.assertEqual([(2, 6, 9)], bar_segments(axes, False))

    def test_clipped_infinite_end(self):
        axes, bars = self.draw([1], [5], np.array([3]), np.array([np.inf]), clip_high=7)
        self.assertEqual([(1, 3, 7)], bar_segments(axes, True))
        self.assertEqual(0, len(axes.texts))
        self.assertEqual((7, 7), bars.clipped_extent())

    def test_open_ends_have_arrows_to_the_edges(self):
        axes, bars = self.draw([1, 2], [5, 5], np.array([3, -np.inf]), np.array([np.inf, 8]))
        self.assertEqual([((1, 10), (1, 5)), ((2, 0), (2, 5))],
                         sorted((text.xy, text.xyann) for text in axes.texts))
        self.assertEqual([(1, 3, 5), (2, 5, 8)], bar_segments(axes, True))
        self.assertIsNone(bars.clipped_extent())
        self.assertIsNone(pickle.loads(pickle.dumps(bars)).clip_high)


class TestScatterSpread(Env):
    def draw_scatter(self, df, **kwargs):
        return self.scatter(df, **dict(dict(target_columns=[("x", "y")], group_by="g",
                                            show_individual_samples=False), **kwargs))

    def test_minmax_around_the_mean(self):
        df = two_groups_df(nan_in_a=True)
        jobs, axes = self.draw_scatter(df, x_spread="minmax", y_spread="minmax")
        a = df[df.g == "a"]
        (_, y_low, y_high), = [s for s in bar_segments(axes[0], True) if np.isclose(s[0], a.x.mean())]
        self.assertEqual((2, 20), (y_low, y_high))
        (_, x_low, x_high), = [s for s in bar_segments(axes[0], False) if np.isclose(s[0], a.y.mean())]
        self.assertEqual((1, 10), (x_low, x_high))
        point = jobs[0].pds_by_group_name["a"][0]
        np.testing.assert_allclose([a.x.mean(), a.y.mean()], [point.x_values[0], point.y_values[0]])

    def test_median_and_quantiles(self):
        df = pd.DataFrame(dict(g="a", x=[1.0, 2, 3, 4, 100], y=[1.0, 2, 3, 4, 50]))
        jobs, axes = self.draw_scatter(df, y_spread=(0.25, 0.75), center="median")
        point = jobs[0].pds_by_group_name["a"][0]
        self.assertEqual(([3.0], [3.0]), (list(point.x_values), list(point.y_values)))
        self.assertEqual([(3.0, 2.0, 4.0)], bar_segments(axes[0], True))
        # The other axis keeps the bar of one standard deviation, around the median
        (_, low, high), = bar_segments(axes[0], False)
        self.assertAlmostEqual(3, (low + high) / 2)
        self.assertAlmostEqual(df.x.std(), (high - low) / 2)

    def test_declared_scatter(self):
        df = two_groups_df()
        jobs, _ = self.declared(A.Scatter("x", "y", group_by="g"), df)
        self.assertEqual([A.ScatterData], [type(p) for p in jobs[0].pds_by_group_name["a"]])
        jobs, axes = self.declared(A.Scatter("x", "y", group_by="g", y_spread="minmax"), df)
        self.assertEqual([A.ScatterData, A.ScatterData, A.ErrorLines],
                         [type(p) for p in jobs[0].pds_by_group_name["a"]])
        self.assertEqual([], bar_segments(axes[0], False))
        jobs, _ = self.declared(A.Scatter("x", "y", group_by="g", center="median"), df)
        self.assertEqual(3.0 + 2.5, jobs[0].pds_by_group_name["a"][0].x_values[0])

    def test_infinite_samples(self):
        df = two_groups_df(inf_in_a=True)
        jobs, axes = self.draw_scatter(df, y_spread="minmax", spread_clip=30)
        (_, low, high), = [s for s in bar_segments(axes[0], True) if np.isclose(s[0], 5.5)]
        self.assertEqual((2.0, 30.0), (low, high))
        self.assertAlmostEqual(df[df.g == "a"].y.replace(np.inf, np.nan).mean(),
                               jobs[0].pds_by_group_name["a"][0].y_values[0])
        self.assertEqual(0, len(axes[0].texts))
        self.assertGreater(axes[0].get_ylim()[1], 30)
        _, axes = self.draw_scatter(df, y_spread="minmax")
        self.assertEqual(1, len(axes[0].texts))
        self.assertEqual(max(axes[0].get_ylim()), axes[0].texts[0].xy[1])

    def test_facets(self):
        _, axes = self.scatter(facet_by="corpus", y_spread="minmax", x_spread="iqr", show_individual_samples=False)
        for axis in axes:
            self.assertEqual(4, len(bar_segments(axis, True)))
            self.assertEqual(4, len(bar_segments(axis, False)))


class TestScatterWithoutFiniteValues(Env):
    def test_the_group_without_a_point_is_named(self):
        df = pd.DataFrame(dict(g=list("aabb"), x=[1.0, 2.0, 3.0, 4.0], y=[np.inf, np.inf, 1.0, 2.0]))
        with unittest.mock.patch.object(enb.logger, "warn") as warn:
            self.declared(A.Scatter("x", "y", group_by="g", y_spread="minmax"), df)
        self.assertTrue(any("'a' has no finite value" in str(call.args[0]) for call in warn.call_args_list))


class TestLineSpread(Env):
    def spec(self, **kwargs):
        return A.Line("rate", "sqnr", group_by="fam", **kwargs)

    def test_points_of_a_target_parameter(self):
        df = quantizer_df()
        jobs, axes = self.declared(self.spec(target_param="step", x_spread="minmax", y_spread="iqr"), df)
        line = jobs[0].pds_by_group_name["U"][0]
        subsets = sorted((s for _, s in df[df.fam == "U"].groupby("step")), key=lambda s: s.rate.mean())
        np.testing.assert_allclose([s.rate.mean() for s in subsets], line.x_values)
        np.testing.assert_allclose([s.sqnr.replace(np.inf, np.nan).mean() for s in subsets], line.y_values)
        horizontal = bar_segments(axes[0], False)
        self.assertEqual(8, len(horizontal))
        step8 = df[(df.fam == "U") & (df.step == 8)]
        (_, low, high), = [s for s in horizontal if np.isclose(s[0], step8.sqnr.mean())]
        np.testing.assert_allclose([step8.rate.min(), step8.rate.max()], [low, high])
        (_, low, high), = [s for s in bar_segments(axes[0], True) if np.isclose(s[0], step8.rate.mean())]
        np.testing.assert_allclose(np.quantile(step8.sqnr, [0.25, 0.75]), [low, high])

    def test_table_of_the_targets(self):
        analysis = enb.Analysis(df=quantizer_df())
        analysis.plot(self.spec(target_param="step", y_spread="minmax", center="median"))
        analysis.run()
        paths = [os.path.join(root, f) for root, _, files in os.walk(options.analysis_dir) for f in files
                 if f.endswith(".csv")]
        self.assertEqual(1, len(paths))
        table = pd.read_csv(paths[0])
        self.assertIn("sqnr_median", table.columns)
        self.assertIn("sqnr_low", table.columns)
        self.assertNotIn("rate_low", table.columns)

    def test_infinite_values_clipped_or_to_the_edge(self):
        _, axes = self.declared(self.spec(target_param="step", y_spread="minmax", spread_clip=80), quantizer_df())
        self.assertIn(80.0, [s[2] for s in bar_segments(axes[0], True)])
        self.assertEqual(0, len(axes[0].texts))
        self.assertGreater(axes[0].get_ylim()[1], 80)
        _, axes = self.declared(self.spec(target_param="step", y_spread="minmax"), quantizer_df())
        self.assertEqual(2, len(axes[0].texts))

    def test_rows_with_the_same_x(self):
        df = pd.DataFrame(dict(g="a", x=[1.0, 1, 1, 2, 2, 2, 3], y=[1.0, 2, 30, 2, 6, 7, 1]))
        for draw in (lambda: self.declared(A.Line("x", "y", group_by="g", y_spread="minmax", center="median"), df),
                     lambda: self.line(df, target_columns=[("x", "y")], group_by="g", y_spread="minmax",
                                       center="median", show_individual_samples=False)):
            jobs, axes = draw()
            line = jobs[0].pds_by_group_name["a"][0]
            self.assertEqual([1.0, 2.0, 3.0], list(line.x_values))
            self.assertEqual([2.0, 6.0, 1.0], list(line.y_values))
            # the point of x=3 has a single row, so no bar
            self.assertEqual([(1, 1, 30), (2, 2, 7)], [tuple(s) for s in bar_segments(axes[0], True)])

    def test_task_families(self):
        families = [enb.experiments.TaskFamily(label="F")]
        for name in ("t2", "t1"):
            families[0].add_task(name)
        df = pd.DataFrame(dict(task_name=["t2", "t2", "t1", "t1"], x=[4.0, 6, 1, 3], y=[1.0, 3, 2, 8]))
        jobs, axes = self.declared(A.Line("x", "y", group_by=families, x_spread="minmax", y_spread="minmax"), df)
        line = jobs[0].pds_by_group_name["F"][0]
        self.assertEqual([5.0, 2.0], list(line.x_values), "the points are in the order of the tasks")
        self.assertEqual([2.0, 5.0], list(line.y_values))
        self.assertEqual([(2.0, 4.0, 6.0), (5.0, 1.0, 3.0)], [tuple(s) for s in bar_segments(axes[0], False)])

    def test_defaults_are_unchanged(self):
        df = quantizer_df()
        jobs, _ = self.line(df, target_columns=[("rate", "sqnr")], group_by="fam")
        self.assertEqual([A.LineData], [type(p) for p in jobs[0].pds_by_group_name["U"]])
        sample = df[df.fam == "U"].sort_values(["rate", "sqnr"])
        np.testing.assert_allclose(sample.rate.values, jobs[0].pds_by_group_name["U"][0].x_values)

    def test_declaration_errors(self):
        analysis = enb.Analysis(df=quantizer_df())
        for spec, message in (
                (self.spec(x_spread="minmax"), "x_spread needs targets= or target_param="),
                (self.spec(y_spread="minmx"), "Did you mean 'minmax'"),
                (self.spec(center="medain"), "Did you mean 'median'"),
                (self.spec(y_spread="std"), "show_y_std"),
                (self.spec(spread_clip=3), "'spread_clip' has no effect"),
                (self.spec(y_spread="iqr", average_identical_x=False), "'y_spread' has no effect"),
                (A.Scatter("rate", "sqnr", spread_clip="big"), "spread_clip"),
                (A.Scatter("rate", "sqnr", y_spread="iqr", show_y_std=True), "both choose the bar of y"),
                (A.Scatter("rate", "sqnr", draw_as={"a": "dots"}), "draw_as"),
                (A.Boxplot("rate", y_spread="minmax"), "unknown option 'y_spread'"),
                (A.Line("rate", "sqnr", spread_by="step"), "unknown option 'spread_by'")):
            with self.subTest(spec=spec, message=message), self.assertRaisesRegex(ValueError, message):
                analysis.plot(spec)
        with self.assertRaisesRegex(ValueError, "x_spread in a line needs targets"):
            self.line(x_spread="minmax")

    def test_text_columns_refuse_the_options(self):
        with self.assertRaisesRegex(A.InputTypeError, "type of its values"):
            self.declared(A.Line("corpus", "psnr", group_by="codec", draw_as={"codec0": "line"}))


class TestEverythingTogether(Env):
    def test_analysis_draws_in_one_run(self):
        analysis = enb.Analysis(df=self.df, style="ieee")
        reference = A.HorizontalLine(44, label="Target", line_style="--", color="k")
        analysis.plot(A.Line("rate", "psnr", group_by="codec", extra=reference, name="refs"))
        analysis.plot(A.Line("rate", "psnr", group_by="codec", draw_as={"codec0": "markers", "*": "line"},
                             target_param="corpus", y_spread="minmax", x_spread="iqr", name="spread"))
        analysis.plot(A.Scatter("rate", "psnr", group_by="codec", y_spread="iqr", x_spread=(0.1, 0.9),
                                center="median", name="scatter"))
        analysis.plot(A.Line("rate", "psnr", group_by="codec", facet_by="corpus",
                             extra=A.HorizontalLine({"corp0": 40, "corp1": 42, "corp2": 44}, label="T"),
                             name="facets"))
        analysis.run()
        names = sorted(f for _, _, files in os.walk(options.plot_dir) for f in files if f.endswith(".png"))
        self.assertEqual(["facets.png", "refs.png", "scatter.png", "spread.png"], names)


if __name__ == "__main__":
    unittest.main()
