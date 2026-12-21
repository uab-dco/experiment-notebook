#!/usr/bin/env python3
"""Tests of the plot features of enb.analysis.Analysis: Grid, Image, x_label and y_label, the linear fit of Scatter,
the note of curves cut by y_max, and the names of the files."""
__author__ = "Miguel Hernández-Cabronero"

import os
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd

import test_all  # pylint: disable=unused-import
import enb
from enb import _stages
from enb.analysis import Boxplot, Grid, Histogram, Image, JointTable, Line, MeanBars, Scatter, _grid, _naming, draw
from enb.config import options


def table() -> pd.DataFrame:
    rows = []
    for corpus in ("a", "b"):
        for k, codec in enumerate(("one", "two")):
            for bpp in (1, 2, 3, 4):
                rows.append(dict(corpus=corpus, codec=codec, bpp=float(bpp), psnr=10.0 * bpp + k,
                                 seconds=bpp * (k + 1) + (bpp % 2) / 2, picture=f"{corpus}.png"))
    return pd.DataFrame(rows)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (options.plot_dir, options.analysis_dir)
        options.plot_dir = os.path.join(self.tmp.name, "plots")
        options.analysis_dir = os.path.join(self.tmp.name, "analysis")
        self.analyses = list(_stages._registry["analyses"])
        _stages._registry["analyses"].clear()
        from PIL import Image as PILImage
        for name, value in (("a", 10), ("b", 200)):
            PILImage.fromarray(np.full((20, 30), value, dtype=np.uint8)).save(
                os.path.join(self.tmp.name, f"{name}.png"))
        self.df = table()
        self.df["picture"] = [os.path.join(self.tmp.name, p) for p in self.df["picture"]]

    def tearDown(self):
        _stages._registry["analyses"][:] = self.analyses
        options.plot_dir, options.analysis_dir = self.saved
        self.tmp.cleanup()

    def analysis(self, *specs, df=None):
        analysis = enb.Analysis(df=self.df if df is None else df)
        for spec in specs:
            analysis.plot(spec)
        return analysis

    def names(self, analysis):
        return [os.path.splitext(os.path.basename(path))[0] for paths in analysis.figure_paths() for path in paths]

    def files(self, folder, extension):
        return sorted(os.path.relpath(os.path.join(base, name), folder).replace(os.sep, "/")
                      for base, _, names in os.walk(folder) for name in names if name.endswith(extension))

    def draw(self, spec):
        """Draw one plot in this process and return its matplotlib figure."""
        from matplotlib import pyplot as plt
        analysis = self.analysis(spec)
        figures = []

        def keep(*_args, **_kwargs):
            figure = plt.gcf()
            figure.canvas.draw()
            figures.append(figure)

        def render_here(analyzers, extra_jobs=(), extra_failures=()):
            self.assertEqual([], list(extra_failures))
            jobs = list(extra_jobs)
            for analyzer in analyzers:
                requests, analyzer._queue = list(analyzer._queue), []
                for request in requests:
                    analyzer._normalize_request(request)
                    jobs.extend(analyzer._reduce_request(request)[1])
            for job in jobs:
                result = job.render()
                self.assertTrue(result.ok, result.traceback)

        with mock.patch.object(draw, "_save_figure", keep), \
                mock.patch.object(enb.analysis, "render_all", render_here):
            analysis.run()
        self.assertEqual(1, len(figures))
        return figures[0]


class TestNames(Base):
    def test_names_say_what_is_plotted(self):
        analysis = self.analysis(
            Line("bpp", "psnr", group_by="codec"), Scatter("bpp", "seconds"), Boxplot("psnr", "seconds"),
            Histogram("psnr", group_by="codec"), Image("picture"),
            Grid([[Line("bpp", "psnr", group_by="codec"), Image("picture")]]))
        self.assertEqual(["line_psnr_vs_bpp_by_codec", "scatter_seconds_vs_bpp", "boxplot_psnr", "boxplot_seconds",
                          "histogram_psnr_by_codec", "image_picture", "grid_psnr_picture_vs_bpp_by_codec"],
                         self.names(analysis))

    def test_what_differs_is_added_only_to_plots_that_would_collide(self):
        analysis = self.analysis(
            Line("bpp", "psnr"), Line("bpp", "psnr", where="corpus == 'a'"), Line("bpp", "psnr", y_max=20),
            Line("bpp", "psnr", facet_by="corpus"), Scatter("bpp", "psnr", where="psnr > 5"))
        self.assertEqual(["line_psnr_vs_bpp", "line_psnr_vs_bpp_where_corpus_eq_a", "line_psnr_vs_bpp_y_max_20",
                          "line_psnr_vs_bpp_per_corpus", "scatter_psnr_vs_bpp"], self.names(analysis))

    def test_names_do_not_depend_on_the_order_of_the_declarations(self):
        specs = [Line("bpp", "psnr"), Line("bpp", "psnr", where="corpus == 'a'", y_max=20),
                 Line("bpp", "psnr", where=lambda df: df[df.bpp > 1]),
                 Line("bpp", "psnr", where=lambda df: df[df.bpp > 2]), Line("bpp", "psnr", y_label="PSNR")]
        forwards = self.names(self.analysis(*specs))
        _stages._registry["analyses"].clear()
        backwards = self.names(self.analysis(*reversed(specs)))
        self.assertEqual(forwards, backwards[::-1])
        self.assertEqual(len(specs), len(set(forwards)), forwards)
        self.assertEqual("line_psnr_vs_bpp", forwards[0])
        # Lambdas cannot be said in words: a hash of what they do, not a counter
        self.assertRegex(forwards[2], r"^line_psnr_vs_bpp_[0-9a-f]{6}$")

    def test_two_analyses_never_write_the_same_file(self):
        first = self.analysis(Line("bpp", "psnr"), Line("bpp", "seconds", name="mine"))
        second = self.analysis(Line("bpp", "psnr"), Line("bpp", "psnr", name="mine"),
                               df=self.df[self.df.bpp > 1])
        names = self.names(first) + self.names(second)
        self.assertEqual(4, len(set(names)), names)
        self.assertTrue(all(n.startswith(("line_psnr_vs_bpp_", "mine")) for n in names), names)

    def test_the_same_declaration_twice_is_the_same_file(self):
        analysis = self.analysis(Line("bpp", "psnr"), Line("bpp", "psnr"))
        self.assertEqual(["line_psnr_vs_bpp"] * 2, self.names(analysis))

    def test_name_sets_the_file_name(self):
        analysis = self.analysis(Line("bpp", "psnr", name="rate.pdf"), Boxplot("psnr", "seconds", name="spread"))
        self.assertEqual(["rate", "spread_psnr", "spread_seconds"], self.names(analysis))
        with self.assertRaisesRegex(ValueError, "name='rate'"):
            analysis.plot(Line("bpp", "seconds", name="rate"))
        with self.assertRaisesRegex(ValueError, "file name"):
            Line("bpp", "psnr", name="a/b")

    def test_long_names_are_cut(self):
        output = _naming.Output(folder="f", base="x" * 300, identity="i")
        _naming.assign([output])
        self.assertEqual(_naming.MAX_LENGTH, len(output.stem))

    def test_files_and_tables_follow_the_names_and_nothing_is_overwritten(self):
        analysis = self.analysis(Scatter("bpp", "psnr", group_by="codec"),
                                 Boxplot("psnr", where="corpus == 'a'"), Boxplot("psnr"))
        analysis.run()
        stems = ["boxplot_psnr", "boxplot_psnr_where_corpus_eq_a", "scatter_psnr_vs_bpp_by_codec"]
        self.assertEqual([f"{s}.pdf" for s in stems], self.files(options.plot_dir, ".pdf"))
        self.assertEqual([f"{s}.png" for s in stems], self.files(options.plot_dir, ".png"))
        self.assertEqual([f"{s}.csv" for s in stems], self.files(options.analysis_dir, ".csv"))
        # A plot declared after the first run does not take a file that was written
        analysis.plot(Boxplot("psnr", where=lambda df: df))
        analysis.run()
        self.assertEqual(4, len(self.files(options.plot_dir, ".pdf")))
        names = self.names(analysis)
        self.assertEqual([stems[2], stems[1], stems[0]], names[:3])
        self.assertRegex(names[3], r"^boxplot_psnr_[0-9a-f]{6}$")

    def test_adding_files_to_a_dataset_does_not_rename_plots(self):
        from enb.analysis.plots import _inputs_of

        class Source:
            def __init__(self, dataset):
                self.dataset = dataset

        folder = os.path.join(self.tmp.name, "data")
        os.makedirs(os.path.join(folder, "x"))
        whole = enb.Dataset(folder)
        cohort = enb.Dataset(folder, cohorts={"x": "x/*"})["x"]
        before = _inputs_of(Source(whole)), _inputs_of(Source(cohort))
        with open(os.path.join(folder, "x", "new.raw"), "wb") as file:
            file.write(b"1")
        self.assertEqual(before, (_inputs_of(Source(whole)), _inputs_of(Source(cohort))))
        self.assertNotEqual(before[0], before[1])

    def test_analyzer_names_do_not_change(self):
        path = enb.analysis.TwoNumericAnalyzer().get_output_pdf_path(
            column_selection=("bpp", "psnr"), group_by="codec", reference_group=None,
            output_plot_dir="x", render_mode="line")
        self.assertIn("TwoNumeric", os.path.basename(path))


class TestSpecs(Base):
    def test_grid_arguments(self):
        for rows in ([], [Line("bpp", "psnr")], [[]], [["psnr"]], [[Grid([[Line("bpp", "psnr")]])]]):
            with self.assertRaises(TypeError):
                Grid(rows)
        with self.assertRaises(TypeError):
            Grid([[Line("bpp", "psnr")]], fig_width=3)  # pylint: disable=unexpected-keyword-arg

    def test_what_a_grid_cell_cannot_be(self):
        for spec, message in (
                (JointTable("bpp", "psnr", "seconds"), "table"),
                (Boxplot("psnr", "seconds"), "one plot"),
                (Line("bpp", "psnr", name="x"), "name the Grid"),
                (Line("bpp", "psnr", facet_by="corpus"), "facet_by"),
                (Line("bpp", "psnr", fig_width=3), "whole figure"),
                (Line("bpp", "psnr", y_mix=3), "y_mix"),
                (Line("bpp", "psnrr"), "psnrr")):
            with self.assertRaisesRegex(ValueError, message):
                self.analysis(Grid([[spec]]))

    def test_image_arguments(self):
        with self.assertRaisesRegex(ValueError, "group_by"):
            self.analysis(Image("picture", group_by="codec"))
        with self.assertRaisesRegex(ValueError, "not a column"):
            self.analysis(Image("pictur"))

    def test_only_scatter_has_fit(self):
        with self.assertRaisesRegex(ValueError, "fit"):
            self.analysis(Line("bpp", "psnr", fit=True))


class TestFigures(Base):
    def test_stacked_cells_with_the_same_x_axis_stay_together(self):
        figure = self.draw(Grid([
            [Line("bpp", "psnr", group_by="codec"), Boxplot("seconds", group_by="codec")],
            [Scatter("bpp", "seconds", group_by="codec"), Image("picture")]]))
        top, _, bottom, picture = figure.axes[:4]
        self.assertEqual(top.get_xlim(), bottom.get_xlim())
        self.assertEqual(list(top.get_xticks()), list(bottom.get_xticks()))
        # The labels that the other column needs between its rows do not separate these two
        gap = (top.get_position().y0 - bottom.get_position().y1) * figure.get_figheight()
        self.assertLess(gap, 0.2)
        self.assertGreater(picture.get_position().height, 0)

    def test_grid_shares_labels_axes_and_legend(self):
        figure = self.draw(Grid([
            [Line("bpp", "psnr", group_by="codec", where="corpus == 'a'"),
             Line("bpp", "psnr", group_by="codec", where="corpus == 'b' and bpp < 3")],
            [Line("bpp", "seconds", group_by="codec"), Image("picture", where="corpus == 'b'")]]))
        top_left, top_right, bottom_left, picture = figure.axes[:4]
        self.assertEqual(top_left.get_xlim(), bottom_left.get_xlim())
        self.assertEqual(top_left.get_ylim(), top_right.get_ylim())
        self.assertEqual(1, len(figure.legends))
        self.assertEqual(["one", "two"], [t.get_text() for t in figure.legends[0].get_texts()])
        self.assertTrue(all(axes.get_legend() is None for axes in figure.axes))
        labels = [t.get_text() for t in figure.texts] + [
            text for axes in figure.axes for text in (axes.get_xlabel(), axes.get_ylabel()) if text]
        self.assertEqual(1, labels.count("PSNR"), labels)
        self.assertEqual(1, len(picture.get_images()))
        self.assertEqual(200, int(np.asarray(picture.get_images()[0].get_array()).max()))

    def test_grid_labels(self):
        figure = self.draw(Grid([[Line("bpp", "psnr"), Line("bpp", "seconds")]],
                                x_label="Rate", y_label="Everything"))
        labels = [t.get_text() for t in figure.texts] + [
            text for axes in figure.axes for text in (axes.get_xlabel(), axes.get_ylabel()) if text]
        self.assertEqual(["Everything", "Rate"], sorted(labels))

    def test_labels_of_a_single_plot(self):
        for spec in (Scatter("bpp", "psnr", x_label="Rate", y_label="Quality"),
                     Line("bpp", "psnr", x_label="Rate", y_label="Quality"),
                     Boxplot("psnr", x_label="Rate", y_label="Quality"),
                     Histogram("psnr", x_label="Rate", y_label="Quality"),
                     MeanBars("psnr", group_by="codec", x_label="Rate", y_label="Quality")):
            _stages._registry["analyses"].clear()
            figure = self.draw(spec)
            labels = [t.get_text() for t in figure.texts] + [
                text for axes in figure.axes for text in (axes.get_xlabel(), axes.get_ylabel()) if text]
            self.assertIn("Rate", labels, spec)
            self.assertIn("Quality", labels, spec)

    def test_image_from_arrays_and_raw_files(self):
        array = np.zeros((6, 4, 3), dtype=np.uint8)  # [x, y, z], as in enb
        array[5, 0] = (255, 0, 0)
        image = _grid.read_image(array)
        self.assertEqual((4, 6, 3), image.shape)
        self.assertEqual([255, 0, 0], list(image[0, 5]))
        self.assertEqual((4, 6), _grid.read_image(array[:, :, 0].tolist()).shape)
        path = os.path.join(self.tmp.name, "picture-u16be-1x4x6.raw")
        np.arange(24, dtype=">u2").tofile(path)
        self.assertEqual((4, 6), _grid.read_image(path).shape)
        for wrong in (np.zeros(5), np.zeros((4, 4, 7)), 3):
            with self.assertRaises(ValueError):
                _grid.read_image(wrong)

    def test_a_missing_image_fails_and_the_other_figures_are_drawn(self):
        analysis = self.analysis(Image("picture", where="bpp > 100"), Line("bpp", "psnr"))
        with self.assertRaisesRegex(enb.analysis.PlotBatchError, "selects no row"):
            analysis.run()
        self.assertEqual(["line_psnr_vs_bpp.pdf"], self.files(options.plot_dir, ".pdf"))

    def test_image_and_grid_files(self):
        analysis = self.analysis(Image("picture"), Grid([[Histogram("psnr"), Image("picture")]], name="both"))
        analysis.run()
        self.assertEqual(["both.pdf", "image_picture.pdf"], self.files(options.plot_dir, ".pdf"))
        self.assertEqual(["both/histogram_psnr.csv"], self.files(options.analysis_dir, ".csv"))
        reported = analysis.report_plots()
        self.assertEqual([[], ["histogram_psnr.tex"]],
                         [[os.path.basename(t["tex"]) for t in plot["tables"]] for plot in reported])
        self.assertTrue(all(os.path.exists(t["tex"]) for plot in reported for t in plot["tables"]))

    def test_the_tables_of_a_plot_of_several_columns_are_told_apart_like_its_figures(self):
        """A reference picks one of them by its column (`stage:name/psnr@table`), so each has its own id and title."""
        reported = self.analysis(Histogram("psnr", "bpp", name="both")).report_plots()[0]
        self.assertEqual(["psnr", "bpp"], [f["id"] for f in reported["figures"]])
        self.assertEqual(["psnr", "bpp"], [t["id"] for t in reported["tables"]])
        self.assertEqual(["both: psnr (table)", "both: bpp (table)"], [t["title"] for t in reported["tables"]])
        single = self.analysis(Histogram("psnr", name="one")).report_plots()[-1]
        self.assertEqual([("", "one (table)")], [(t["id"], t["title"]) for t in single["tables"]])

    def test_fit_draws_the_line_and_r_goes_in_the_legend(self):
        r = np.corrcoef(self.df.bpp, self.df.seconds)[0, 1]
        figure = self.draw(Scatter("bpp", "seconds", fit=True))
        self.assertEqual([], [t.get_text() for t in figure.axes[0].texts])
        self.assertIsNone(figure.axes[0].get_legend())
        _stages._registry["analyses"].clear()
        figure = self.draw(Scatter("bpp", "seconds", fit=True, show_r=True))
        self.assertEqual([f"r = {r:.3f}"], [t.get_text() for t in figure.axes[0].get_legend().get_texts()])
        _stages._registry["analyses"].clear()
        figure = self.draw(Scatter("bpp", "seconds", group_by="codec", fit=True, show_r=True))
        texts = [t.get_text() for t in figure.axes[0].get_legend().get_texts()]
        self.assertEqual(["one", "two"], [t.split(" (r = ")[0] for t in texts])
        self.assertTrue(all(" (r = " in t for t in texts))
        with self.assertRaisesRegex(ValueError, "fit=True"):
            Scatter("bpp", "seconds", show_r=True)

    def test_r_in_a_grid(self):
        fit = dict(group_by="codec", fit=True, show_r=True)
        figure = self.draw(Grid([[Scatter("bpp", "seconds", **fit), Line("bpp", "psnr", group_by="codec")]]))
        self.assertTrue(all(" (r = " in t.get_text() for t in figure.legends[0].get_texts()))
        _stages._registry["analyses"].clear()
        figure = self.draw(Grid([[Scatter("bpp", "seconds", **fit), Scatter("bpp", "psnr", **fit)]]))
        self.assertEqual(["one", "two"], [t.get_text() for t in figure.legends[0].get_texts()])
        for axes in figure.axes[:2]:
            self.assertTrue(all(": r = " in t.get_text() for t in axes.get_legend().get_texts()))

    def test_fit_without_two_different_x(self):
        figure = self.draw(Scatter("bpp", "seconds", where="bpp == 2", fit=True))
        self.assertEqual([], [t.get_text() for t in figure.axes[0].texts])

    def test_note_of_the_curves_cut_by_y_max(self):
        note = [enb.analysis.Callout(at="clipped")]
        figure = self.draw(Line("bpp", "psnr", group_by="codec", y_max=25))
        self.assertEqual([], [t.get_text() for t in figure.axes[0].texts], "no note unless asked for")
        _stages._registry["analyses"].clear()
        figure = self.draw(Line("bpp", "psnr", group_by="codec", y_max=25, extra=note))
        self.assertEqual(["\u2191 40", "\u2191 41"], sorted(t.get_text() for t in figure.axes[0].texts))
        for spec in (Line("bpp", "psnr", group_by="codec", extra=note), Line("bpp", "psnr", y_max=100, extra=note)):
            _stages._registry["analyses"].clear()
            self.assertEqual([], [t.get_text() for t in self.draw(spec).axes[0].texts], spec)
        _stages._registry["analyses"].clear()
        figure = self.draw(Grid([[Line("bpp", "psnr", y_max=25, extra=note), Line("bpp", "psnr", extra=note)]]))
        self.assertEqual([1, 0], [len(axes.texts) for axes in figure.axes[:2]])


if __name__ == '__main__':
    unittest.main()
