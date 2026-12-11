#!/usr/bin/env python3
"""Tests of the 3D surfaces (`enb.analysis.Surface`) and contour lines (`enb.analysis.Contour`): a numeric z over two continuous
numeric columns x and y, gridded or scattered, with and without groups. The figures are inspected through the
matplotlib axes (no image is opened), by drawing the jobs in the test process with a function that collects the axes.
Run with `cd test && python -m unittest test_plot_3d`.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/08"

import os
import shutil
import tempfile
import unittest

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd

import enb
from enb.config import options

options.cpu_limit = 2
A = enb.analysis
P = enb.analysis


def profile(x, y):
    return np.exp(-((x - 4) ** 2 + (y - 2) ** 2) / 8)


def scattered_df(count=150, seed=0):
    """Samples of an efficiency profile at random (x, y) positions, for two codecs."""
    rng = np.random.default_rng(seed)
    x, y = rng.uniform(0, 10, count), rng.uniform(0, 5, count)
    codec = np.array(["fast", "slow"])[np.arange(count) % 2]
    return pd.DataFrame(dict(x=x, y=y, codec=codec, eff=profile(x, y) * np.where(codec == "fast", 0.8, 1.0)))


def grid_df():
    """The same profile on a 12 x 8 grid, with 3 repetitions of each node (as one row per file would give)."""
    grid_x, grid_y = np.meshgrid(np.linspace(0, 10, 12), np.linspace(0, 5, 8))
    rows = pd.DataFrame(dict(x=grid_x.ravel(), y=grid_y.ravel()))
    rows["eff"] = profile(rows.x, rows.y)
    return pd.concat([rows.assign(eff=rows.eff + delta) for delta in (-0.01, 0, 0.01)], ignore_index=True)


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_plot_3d_")
        self.saved = (options.plot_dir, options.analysis_dir, os.getcwd())
        options.plot_dir = os.path.join(self.tmp, "plots")
        options.analysis_dir = os.path.join(self.tmp, "analysis")
        self.warnings = []
        self.saved_warn = enb.logger.warn
        enb.logger.warn = lambda message, *args, **kwargs: self.warnings.append(str(message))

    def tearDown(self):
        enb.logger.warn = self.saved_warn
        options.plot_dir, options.analysis_dir = self.saved[:2]
        os.chdir(self.saved[2])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def draw(self, df, mode, columns=("x", "y", "eff"), column_to_properties=None, analyzer=None, **kwargs):
        """Reduce the request and draw its figures here. Return (jobs, axes of each call of `modify_axes`)."""
        axes = []
        analyzer = analyzer if analyzer is not None else A.ScalarNumeric3DAnalyzer()
        for name in [k for k in kwargs if hasattr(analyzer, k) and not callable(getattr(analyzer, k))]:
            setattr(analyzer, name, kwargs.pop(name))
        request = analyzer.plan(full_df=df, target_columns=[tuple(columns)], selected_render_modes=[mode],
                                column_to_properties=column_to_properties, **kwargs)
        analyzer._queue.remove(request)
        analyzer._normalize_request(request)
        _, jobs = analyzer._reduce_request(request)
        for job in jobs:
            job.config.modify_axes = axes.append
            result = job.render()
            self.assertTrue(result.ok, result.traceback)
            self.assertTrue(os.path.isfile(job.output_path))
            self.assertTrue(os.path.isfile(job.output_path[:-3] + "png"))
        return jobs, axes


class TestPlottableData(unittest.TestCase):
    def test_repeated_positions_are_averaged(self):
        pld = P.SurfaceData(x_values=[0, 0, 1, 1, 2], y_values=[0, 0, 1, 1, 5], z_values=[1, 3, 2, 4, 7])
        x, y, z = pld.averaged_points()
        self.assertEqual([(0, 0, 2), (1, 1, 3), (2, 5, 7)], list(zip(x, y, z)))

    def test_non_finite_samples_are_ignored(self):
        pld = P.ContourData(x_values=[0, 1, np.nan, 3], y_values=[0, 1, 2, np.inf], z_values=[1, 2, 3, 4])
        self.assertEqual(2, len(pld.finite_points()[0]))

    def test_grid_is_detected_only_when_complete(self):
        gridded = grid_df()
        pld = P.SurfaceData(gridded.x, gridded.y, gridded.eff)
        x, y, z = pld.grid()
        self.assertEqual((8, 12), z.shape)
        self.assertEqual(12, len(np.unique(x)))
        self.assertAlmostEqual(profile(x[3, 5], y[3, 5]), z[3, 5], places=6)
        scattered = scattered_df()
        self.assertIsNone(P.SurfaceData(scattered.x, scattered.y, scattered.eff).grid())
        # three corners of a square are not a grid
        self.assertIsNone(P.SurfaceData([0, 1, 0], [0, 0, 1], [1, 2, 3]).grid())

    def test_invalid_kind_suggests_a_name(self):
        with self.assertRaisesRegex(ValueError, "Did you mean 'wireframe'"):
            P.SurfaceData([0, 1, 2], [0, 1, 0], [1, 2, 3], kind="wirefram")

    def test_levels(self):
        pld = P.ContourData([0, 1, 2], [0, 1, 0], [0, 5, 10], levels=5)
        levels = pld.level_values()
        self.assertLessEqual(levels[0], 0)
        self.assertGreaterEqual(levels[-1], 10)
        self.assertEqual([1.0, 2.5], P.ContourData([0, 1, 2], [0, 1, 0], [0, 5, 10], levels=[1, 2.5]).level_values())

    def test_collinear_samples_cannot_be_triangulated(self):
        with self.assertRaisesRegex(ValueError, "triangulate"):
            P.ContourData([0, 1, 2, 3], [0, 1, 2, 3], [1, 2, 3, 4]).triangulation()
        with self.assertRaisesRegex(ValueError, "at least 3"):
            P.ContourData([0, 1], [0, 1], [1, 2]).triangulation()

    def test_pickles(self):
        import pickle
        pld = P.ContourData([0, 1, 2], [0, 1, 0], [0, 5, 10], levels=5)
        self.assertEqual(5, pickle.loads(pickle.dumps(pld)).levels)


class TestSurface(Env):
    def test_the_three_kinds_on_scattered_and_gridded_samples(self):
        for name, df in (("scattered", scattered_df()), ("grid", grid_df())):
            for kind in ("surface", "wireframe", "scatter"):
                with self.subTest(samples=name, kind=kind):
                    jobs, axes = self.draw(df, "surface", kind=kind)
                    self.assertEqual(1, len(jobs))
                    self.assertEqual(1, len(axes))
                    self.assertEqual("3d", axes[0].name)
                    self.assertEqual("X", axes[0].get_xlabel())
                    self.assertEqual("Eff", axes[0].get_zlabel())

    def test_view_and_z_limits(self):
        cp = {"eff": enb.tables.ColumnProperties("eff", label="Efficiency", plot_min=-0.5, plot_max=1.5)}
        _, axes = self.draw(scattered_df(), "surface", column_to_properties=cp, elev=60, azim=45)
        self.assertEqual("Efficiency", axes[0].get_zlabel())
        self.assertEqual((-0.5, 1.5), tuple(round(v, 6) for v in axes[0].get_zlim()))
        self.assertEqual((60, 45), (axes[0].elev, axes[0].azim))
        _, axes = self.draw(scattered_df(), "surface", z_min=0.1, z_max=0.9)
        self.assertEqual((0.1, 0.9), tuple(round(v, 6) for v in axes[0].get_zlim()))

    def test_x_and_y_limits(self):
        _, axes = self.draw(scattered_df(), "surface", x_min=1, x_max=9, y_min=0.5, y_max=4)
        self.assertEqual((1, 9), tuple(round(v, 6) for v in axes[0].get_xlim()))
        self.assertEqual((0.5, 4), tuple(round(v, 6) for v in axes[0].get_ylim()))

    def test_groups_share_the_axes_with_a_legend(self):
        jobs, axes = self.draw(scattered_df(), "surface", group_by="codec")
        self.assertEqual(1, len(axes))
        self.assertEqual({"fast", "slow"}, set(jobs[0].pds_by_group_name))
        self.assertEqual({"fast", "slow"}, {t.get_text() for t in axes[0].get_legend().get_texts()})
        # Several groups on one axes: solid colors (no color bar), one per group
        colors = {name: plds[0].color for name, plds in jobs[0].pds_by_group_name.items()}
        self.assertEqual(2, len(set(colors.values())))
        self.assertFalse(any(p.color_by_z for plds in jobs[0].pds_by_group_name.values() for p in plds))

    def test_a_panel_per_group(self):
        _, axes = self.draw(scattered_df(), "surface", group_by="codec", combine_groups=False)
        self.assertEqual(2, len(axes))
        self.assertEqual({"fast", "slow"}, {a.get_title() for a in axes})
        self.assertTrue(all(a.name == "3d" for a in axes))

    def test_single_group_has_a_color_bar(self):
        jobs, axes = self.draw(scattered_df(), "surface")
        self.assertEqual(2, len(axes[0].figure.axes))
        self.assertTrue(jobs[0].pds_by_group_name[next(iter(jobs[0].pds_by_group_name))][0].color_by_z)

    def test_extra_data_and_title(self):
        _, axes = self.draw(scattered_df(), "surface", plot_title="Efficiency")
        self.assertEqual("Efficiency", axes[0].get_title())

    def test_not_enough_samples(self):
        df = pd.DataFrame(dict(x=[0, 1, 2, 3], y=[0, 1, 2, 3], eff=[1, 2, 3, 4], codec=["a", "a", "b", "b"]))
        with self.assertRaisesRegex(ValueError, "nothing to draw"):
            self.draw(df, "surface")
        self.assertTrue(any("triangulate" in w or "at least" in w for w in self.warnings))
        # the same samples are fine as points
        self.draw(df, "surface", kind="scatter")

    def test_a_group_that_cannot_be_drawn_is_skipped(self):
        df = pd.concat([scattered_df(), pd.DataFrame(dict(x=[1, 2], y=[1, 2], codec=["tiny"] * 2, eff=[1, 2]))])
        jobs, axes = self.draw(df, "surface", group_by="codec")
        self.assertEqual({"fast", "slow"}, set(jobs[0].pds_by_group_name))
        self.assertTrue(any("tiny" in w for w in self.warnings))

    def test_non_numeric_column_is_an_error(self):
        df = scattered_df()
        with self.assertRaisesRegex(ValueError, "not numeric"):
            self.draw(df, "surface", columns=("x", "codec", "eff"))

    def test_invalid_kind_value(self):
        with self.assertRaisesRegex(ValueError, "Did you mean 'scatter'"):
            self.draw(scattered_df(), "surface", kind="scater")

    def test_job_is_picklable(self):
        jobs, _ = self.draw(scattered_df(), "surface", group_by="codec")
        job = enb.analysis.PlotJob.from_bytes(jobs[0].to_bytes())
        self.assertEqual(jobs[0].output_path, job.output_path)
        self.assertTrue(job.render().ok)


class TestContour(Env):
    def test_lines_scattered_and_gridded(self):
        for name, df in (("scattered", scattered_df()), ("grid", grid_df())):
            with self.subTest(samples=name):
                _, axes = self.draw(df, "contour")
                self.assertEqual(1, len(axes))
                self.assertEqual("rectilinear", axes[0].name)
                self.assertEqual("X", axes[0].get_xlabel())
                self.assertEqual("Y", axes[0].get_ylabel())
                self.assertGreater(len(axes[0].collections), 0)
                # the level values are written on the lines
                self.assertGreater(len(axes[0].texts), 0)

    def test_levels_list_and_labels_off(self):
        _, axes = self.draw(grid_df(), "contour", levels=[0.2, 0.5, 0.8], label_levels=False)
        self.assertEqual([0.2, 0.5, 0.8], list(axes[0].collections[0].levels))
        self.assertEqual(0, len(axes[0].texts))

    def test_number_of_levels(self):
        _, axes = self.draw(grid_df(), "contour", levels=4)
        self.assertLessEqual(len(axes[0].collections[0].levels), 7)

    def test_filled_has_a_color_bar(self):
        _, axes = self.draw(grid_df(), "contour", filled=True)
        self.assertEqual(2, len(axes[0].figure.axes))

    def test_groups_are_colored_lines_in_one_axes(self):
        jobs, axes = self.draw(scattered_df(), "contour", group_by="codec")
        self.assertEqual(1, len(axes))
        self.assertEqual({"fast", "slow"}, {t.get_text() for t in axes[0].get_legend().get_texts()})

    def test_filled_groups_take_one_panel_each_with_one_color_bar(self):
        _, axes = self.draw(scattered_df(), "contour", group_by="codec", filled=True)
        self.assertEqual(2, len(axes))
        self.assertEqual({"fast", "slow"}, {a.get_title() for a in axes})
        self.assertEqual(3, len(axes[0].figure.axes))  # two panels and the shared color bar

    def test_panels_for_line_groups_on_request(self):
        _, axes = self.draw(scattered_df(), "contour", group_by="codec", combine_groups=False)
        self.assertEqual(2, len(axes))

    def test_two_columns_group_by(self):
        df = scattered_df().assign(corpus=lambda d: np.where(d.x > 5, "c0", "c1"))
        jobs, _ = self.draw(df, "contour", group_by=["codec", "corpus"])
        self.assertEqual(4, len(jobs[0].pds_by_group_name))

    def test_z_limits_set_the_levels(self):
        cp = {"eff": enb.tables.ColumnProperties("eff", plot_min=0, plot_max=2)}
        jobs, _ = self.draw(grid_df(), "contour", column_to_properties=cp, filled=True)
        pld = next(iter(jobs[0].pds_by_group_name.values()))[0]
        self.assertEqual((0, 2), pld.z_range())

    def test_show_points_and_extra(self):
        before = self.draw(scattered_df(), "contour")[1][0]
        extra = self.draw(scattered_df(), "contour", show_points=True,
                          extra_plds=[P.HorizontalLine(0.5)])[1][0]
        self.assertGreater(len(extra.lines), len(before.lines))

    def test_label_format(self):
        _, axes = self.draw(grid_df(), "contour", label_format="{:.2f}", levels=[0.5])
        self.assertTrue(all(t.get_text() == "0.50" for t in axes[0].texts))


class TestDeclarative(Env):
    def test_specs(self):
        spec = enb.analysis.Surface("x", "y", "eff", group_by="codec", kind="wireframe")
        self.assertEqual(("ScalarNumeric3DAnalyzer", "surface"), (spec.analyzer_name, spec.render_mode))
        self.assertEqual([("x", "y", "eff")], spec.target_columns)
        spec = enb.analysis.Contour("x", "y", "eff", filled=True, levels=6)
        self.assertEqual(("ScalarNumeric3DAnalyzer", "contour"), (spec.analyzer_name, spec.render_mode))
        self.assertEqual([], spec.unknown_options())
        with self.assertRaises(ValueError):
            enb.analysis.Surface("x", "y")
        with self.assertRaises(ValueError):
            enb.analysis.Contour("x", "y", "eff", "other")

    def test_options_are_known_and_typos_suggest_a_name(self):
        for option in ("kind", "elev", "azim", "z_min", "z_max", "alpha", "levels", "filled", "label_levels",
                       "label_format", "show_points", "color_map", "combine_groups", "plot_title", "fig_width"):
            self.assertIn(option, enb.analysis.known_plot_options("ScalarNumeric3DAnalyzer"))
        analysis = enb.Analysis(df=scattered_df())
        analysis.done = True
        with self.assertRaisesRegex(ValueError, "Did you mean 'filled'"):
            analysis.plot(enb.analysis.Contour("x", "y", "eff", fillled=True))
        with self.assertRaisesRegex(ValueError, "Did you mean 'elev'"):
            analysis.plot(enb.analysis.Surface("x", "y", "eff", elevv=30))
        with self.assertRaisesRegex(ValueError, "not a column"):
            analysis.plot(enb.analysis.Surface("x", "y", "efficiency"))

    def test_analysis_draws_both_kinds_and_other_plots(self):
        df = scattered_df()
        analysis = enb.Analysis(df=df)
        analysis.plot(enb.analysis.Surface("x", "y", "eff", group_by="codec", elev=20, azim=-30))
        analysis.plot(enb.analysis.Contour("x", "y", "eff", levels=5))
        analysis.plot(enb.analysis.Contour("x", "y", "eff", filled=True, show_points=True, name="filled"))
        analysis.plot(enb.analysis.Surface("x", "y", "eff", kind="wireframe", name="wire"))
        analysis.plot(enb.analysis.Colormap("x", "y", "eff", name="colormap"))
        analysis.plot(enb.analysis.Scatter("x", "eff", group_by="codec"))
        paths = analysis.figure_paths()
        analysis.run()
        self.assertEqual(6, len(paths))
        for (pdf_path,) in paths:
            self.assertTrue(os.path.isfile(pdf_path), pdf_path)
            self.assertTrue(os.path.isfile(pdf_path[:-3] + "png"), pdf_path)
        self.assertEqual(len(paths), len({p[0] for p in paths}))


class TestExistingKindsAreUnaffected(Env):
    def test_colormap_analyzer_is_unchanged(self):
        self.assertEqual({"colormap"}, set(A.ScalarNumeric2DAnalyzer.valid_render_modes))
        self.assertEqual({"surface", "contour"}, set(A.ScalarNumeric3DAnalyzer.valid_render_modes))
        analyzer = A.ScalarNumeric2DAnalyzer()
        df = scattered_df()
        analyzer.get_df(full_df=df, target_columns=[("x", "y", "eff")], output_plot_dir=self.tmp)
        self.assertTrue(os.path.isfile(os.path.join(
            self.tmp, "ScalarNumeric2DAnalyzer-columns_x__y__eff-colormap.pdf")))

    def test_two_dimensional_figures_do_not_take_the_3d_path(self):
        from matplotlib import pyplot as plt
        df = scattered_df()
        analyzer = A.TwoNumericAnalyzer()
        analyzer.get_df(full_df=df, target_columns=[("x", "eff")], group_by="codec", output_plot_dir=self.tmp,
                        selected_render_modes=["scatter"])
        self.assertTrue(os.path.isfile(os.path.join(
            self.tmp, "TwoNumericAnalyzer-columns_x__eff-scatter-groupby__codec.pdf")))
        plt.close("all")

    def test_the_default_modes_of_the_3d_analyzer_draw_both(self):
        analyzer = A.ScalarNumeric3DAnalyzer()
        analyzer.get_df(full_df=scattered_df(), target_columns=[("x", "y", "eff")], output_plot_dir=self.tmp)
        names = sorted(os.listdir(self.tmp))
        self.assertIn("ScalarNumeric3DAnalyzer-columns_x__y__eff-surface.pdf", names)
        self.assertIn("ScalarNumeric3DAnalyzer-columns_x__y__eff-contour.pdf", names)


if __name__ == "__main__":
    unittest.main()
