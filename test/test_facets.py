#!/usr/bin/env python3
"""Tests of the facets (`facet_by`: a grid of panels, one per value of a column) of enb.analysis analyzers and of the
declarative plot specs. The figures are inspected through the matplotlib axes (no image is opened), by drawing the
jobs in the test process with a function that collects the axes.
Run with `cd test && python -m unittest test_facets`.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/08"

import glob
import json
import os
import re
import shutil
import tempfile
import unittest
import warnings

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd

import enb
from enb.config import options

import aanalysis_reference_cases as cases

options.cpu_limit = 4
A = enb.analysis


def pdf_body(path):
    """The content (streams) of a PDF, without the info dictionary (dates) and the cross reference table."""
    with open(path, "rb") as pdf_file:
        return re.findall(rb"stream\r?\n(.*?)endstream", pdf_file.read(), flags=re.S)


class Env(unittest.TestCase):
    """Temporary plot and analysis directories, the test dataframe (4 codecs, 3 corpora) and a way to draw the
    figures of an analyzer in this process and get their axes."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_facets_")
        self.saved = (options.plot_dir, options.analysis_dir, os.getcwd())
        options.plot_dir = os.path.join(self.tmp, "plots")
        options.analysis_dir = os.path.join(self.tmp, "analysis")
        self.df = cases.make_df()
        self.cp = cases.column_to_properties(self.df)
        self.warnings = []
        self.saved_warn = enb.logger.warn
        enb.logger.warn = lambda message, *args, **kwargs: self.warnings.append(str(message))

    def tearDown(self):
        enb.logger.warn = self.saved_warn
        options.plot_dir, options.analysis_dir = self.saved[:2]
        os.chdir(self.saved[2])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def draw(self, analyzer, df=None, **kwargs):
        """Reduce the request and draw its figures here. Return (summary, jobs, axes of the first figure, with
        the axes of each call of `modify`)."""
        axes = []
        request = analyzer.plan(full_df=self.df if df is None else df, column_to_properties=self.cp,
                                style_list=["ieee"], **kwargs)
        analyzer._queue.remove(request)
        analyzer._normalize_request(request)
        summary, jobs = analyzer._reduce_request(request)
        for job in jobs:
            job.config.modify_axes = axes.append
            result = job.render()
            self.assertTrue(result.ok, result.traceback)
        return summary, jobs, axes

    def line(self, **kwargs):
        kwargs = dict(dict(target_columns=[("rate", "psnr")], group_by="codec", selected_render_modes=["line"],
                           facet_by="corpus"), **kwargs)
        return self.draw(A.TwoNumericAnalyzer(), **kwargs)

    def boxplot(self, **kwargs):
        kwargs = dict(dict(target_columns=["rate"], group_by="codec", selected_render_modes=["boxplot"],
                           facet_by="corpus"), **kwargs)
        analyzer = A.ScalarNumericAnalyzer()
        analyzer.show_global = False
        return self.draw(analyzer, **kwargs)


def grid_shape(axes):
    return axes[0].get_subplotspec().get_gridspec().get_geometry()


def series_colors(axes):
    """Group label -> set of the colors that the panels use for it (from the labeled artists)."""
    colors = {}
    for axis in axes:
        for line in axis.get_lines():
            if not line.get_label().startswith("_"):
                colors.setdefault(line.get_label(), set()).add(line.get_color())
    return colors


class TestLineFacets(Env):
    def test_grid_titles_legend_and_sharing(self):
        summary, jobs, axes = self.line(fig_width=7.16)
        self.assertEqual(1, len(jobs))
        self.assertTrue(os.path.basename(jobs[0].output_path).endswith("-facetby__corpus.pdf"))
        self.assertEqual(3, len(axes))
        self.assertEqual((1, 3), grid_shape(axes)[:2])
        self.assertEqual(["(a) corpus = corp0", "(b) corpus = corp1", "(c) corpus = corp2"],
                         [axis.get_title() for axis in axes])
        figure = axes[0].figure
        self.assertAlmostEqual(7.16, figure.get_size_inches()[0])
        # One legend for the whole figure, with one entry per group, and none in the panels
        self.assertEqual(1, len(figure.legends))
        self.assertEqual([f"codec{i}" for i in range(4)], [t.get_text() for t in figure.legends[0].get_texts()])
        self.assertTrue(all(axis.get_legend() is None for axis in axes))
        # Shared axes: same limits, tick labels only in the first column (y) and the last row (x)
        self.assertEqual(1, len({axis.get_xlim() for axis in axes}))
        self.assertEqual(1, len({axis.get_ylim() for axis in axes}))
        self.assertTrue(axes[0].yaxis.get_tick_params()["labelleft"])
        self.assertFalse(axes[1].yaxis.get_tick_params()["labelleft"])
        self.assertTrue(all(axis.xaxis.get_tick_params()["labelbottom"] for axis in axes))
        # The summary has all the panels
        self.assertEqual(12, len(summary))
        self.assertEqual({"corp0", "corp1", "corp2"}, set(summary["facet_value"]))
        self.assertEqual([], self.warnings)

    def test_the_same_group_has_the_same_color_and_marker_in_every_panel(self):
        _, _, axes = self.line()
        colors = series_colors(axes)
        self.assertEqual({f"codec{i}" for i in range(4)}, set(colors))
        self.assertTrue(all(len(c) == 1 for c in colors.values()), colors)
        self.assertEqual(4, len({next(iter(c)) for c in colors.values()}))
        markers = {}
        for axis in axes:
            for line in axis.get_lines():
                markers.setdefault(line.get_label(), set()).add(line.get_marker())
        self.assertTrue(all(len(m) == 1 for m in markers.values()), markers)

    def test_the_default_height_grows_with_the_number_of_rows(self):
        _, _, one_row = self.line(fig_width=7.16)
        _, _, two_rows = self.line(fig_width=7.16, facet_columns=2)
        self.assertGreater(two_rows[0].figure.get_size_inches()[1], one_row[0].figure.get_size_inches()[1])
        _, _, fixed = self.line(fig_width=7.16, fig_height=2.0)
        self.assertAlmostEqual(2.0, fixed[0].figure.get_size_inches()[1])

    def test_the_default_panels_are_three_quarters_as_tall_as_wide(self):
        for kwargs in (dict(fig_width=7.16), dict(fig_width=7.16, facet_columns=2), dict()):
            _, _, axes = self.line(**kwargs)
            width, height = axes[0].figure.get_size_inches()
            box = axes[0].get_position()
            self.assertAlmostEqual(0.75, (box.height * height) / (box.width * width), delta=0.03, msg=str(kwargs))
        # An explicit height is respected exactly, whatever the shape of the panels
        _, _, fixed = self.line(fig_width=7.16, fig_height=2.0)
        self.assertEqual((7.16, 2.0), tuple(fixed[0].figure.get_size_inches()))

    def test_facet_columns_and_the_unused_cells(self):
        _, _, axes = self.line(facet_columns=2)
        self.assertEqual(3, len(axes))
        self.assertEqual((2, 2), grid_shape(axes)[:2])
        self.assertEqual(3, len(axes[0].figure.axes))  # the fourth cell does not exist
        # The panel above the empty cell is the last of its column: it keeps the x tick labels
        self.assertTrue(axes[1].xaxis.get_tick_params()["labelbottom"])
        self.assertFalse(axes[0].xaxis.get_tick_params()["labelbottom"])
        _, _, column = self.line(facet_columns=1)
        self.assertEqual((3, 1), grid_shape(column)[:2])

    def test_each_legend_does_not_collapse_the_panels(self):
        """A legend inside each panel is larger than the panel: it must not take space from the constrained layout
        (the panels collapsed, which is a warning that matplotlib only shows, and enb makes an error: the test
        makes sure of it, whichever runner and filters are active)."""
        with warnings.catch_warnings():
            warnings.simplefilter("error", UserWarning)
            _, _, each = self.line(facet_legend="each")
        figure = each[0].figure
        figure.canvas.draw()
        for axis in each:
            self.assertGreater(axis.get_window_extent().width, 0.2 * figure.bbox.width / len(each))

    def test_legend_titles_and_order_options(self):
        _, _, each = self.line(facet_legend="each")
        self.assertEqual(0, len(each[0].figure.legends))
        self.assertTrue(all(axis.get_legend() is not None for axis in each))
        _, _, none = self.line(facet_legend=None)
        self.assertEqual(0, len(none[0].figure.legends))
        self.assertTrue(all(axis.get_legend() is None for axis in none))
        _, _, hidden = self.line(show_legend=False)
        self.assertEqual(0, len(hidden[0].figure.legends))
        _, _, plain = self.line(panel_labels=False)
        self.assertEqual(["", "", ""], [axis.get_title() for axis in plain])
        _, _, formatted = self.line(panel_labels="{letter}. {value}")
        self.assertEqual(["a. corp0", "b. corp1", "c. corp2"], [axis.get_title() for axis in formatted])
        _, _, function = self.line(panel_labels=lambda value: value.upper())
        self.assertEqual(["CORP0", "CORP1", "CORP2"], [axis.get_title() for axis in function])
        _, _, ordered = self.line(facet_order=["corp2", "corp0"])
        self.assertEqual(["(a) corpus = corp2", "(b) corpus = corp0", "(c) corpus = corp1"],
                         [axis.get_title() for axis in ordered])

    def test_axes_are_not_shared_when_asked(self):
        _, _, axes = self.line(share_x=False, share_y=False)
        self.assertGreater(len({axis.get_ylim() for axis in axes}), 1)
        self.assertTrue(all(axis.yaxis.get_tick_params()["labelleft"] for axis in axes))
        self.assertTrue(all(axis.xaxis.get_tick_params()["labelbottom"] for axis in axes))

    def test_modify_is_called_once_per_panel_and_extra_is_drawn_in_each(self):
        extra = enb.analysis.HorizontalLine(41.0)
        _, _, axes = self.line(extra_plds=[extra])
        self.assertEqual(3, len(axes))
        for axis in axes:
            self.assertTrue(any(list(line.get_ydata()) == [41.0, 41.0] for line in axis.get_lines()))

    def test_the_figure_is_a_plot_request_of_the_batch_api(self):
        analyzer = A.TwoNumericAnalyzer()
        common = dict(full_df=self.df, target_columns=[("rate", "psnr")], group_by="codec", column_to_properties=self.cp,
                      selected_render_modes=["line"])
        faceted = analyzer.plan(facet_by="corpus", **common)
        plain = analyzer.plan(**common)
        A.render_all([analyzer])
        self.assertEqual(1, len(faceted.results))
        self.assertTrue(faceted.results[0].ok and plain.results[0].ok)
        self.assertNotEqual(faceted.output_paths, plain.output_paths)
        for request in (faceted, plain):
            self.assertTrue(os.path.isfile(request.output_paths[0]))
            self.assertTrue(os.path.isfile(request.output_paths[0][:-3] + "png"))
        # get_df is plan + render
        summary = A.TwoNumericAnalyzer().get_df(facet_by="corpus", **common)
        self.assertEqual(12, len(summary))
        # The analysis tables of each panel have their own folder
        self.assertEqual(3, len(glob.glob(os.path.join(options.analysis_dir, "facet__corpus__*"))))

    def test_workers_reduce_the_facets_from_the_shared_dataframe(self):
        analyzer = A.TwoNumericAnalyzer()
        analyzer.serial_summary = False
        request = analyzer.plan(full_df=self.df, target_columns=[("rate", "psnr")], group_by="codec",
                                column_to_properties=self.cp, selected_render_modes=["line"], facet_by="corpus")
        analyzer.render()
        self.assertTrue(request.results[0].ok, request.results[0].error)
        self.assertTrue(os.path.isfile(request.results[0].output_path))

    def test_the_job_is_picklable(self):
        _, jobs, _ = self.line()
        job = A.PlotJob.from_bytes(jobs[0].to_bytes())
        self.assertEqual(["corp0", "corp1", "corp2"], list(job.pds_by_panel))
        self.assertEqual("corpus", job.facet_column)
        self.assertEqual(b"P", jobs[0].to_bytes()[:1])

    def test_where_style_selection_changes_the_panels(self):
        df = self.df[self.df.corpus != "corp1"]
        _, _, axes = self.line(df=df)
        self.assertEqual(["(a) corpus = corp0", "(b) corpus = corp2"], [axis.get_title() for axis in axes])

    def test_a_group_missing_in_a_panel_keeps_its_color(self):
        df = self.df[~((self.df.corpus == "corp1") & (self.df.codec == "codec1"))]
        _, _, axes = self.line(df=df)
        colors = series_colors(axes)
        self.assertEqual(4, len(colors))
        self.assertTrue(all(len(c) == 1 for c in colors.values()), colors)
        self.assertEqual(4, len(axes[0].figure.legends[0].get_texts()))


class TestBoxplotAndOtherKinds(Env):
    def test_boxplot_grid(self):
        _, jobs, axes = self.boxplot(fig_width=7.16, facet_columns=2)
        self.assertEqual(3, len(axes))
        self.assertEqual((2, 2), grid_shape(axes)[:2])
        self.assertEqual(["(a) corpus = corp0", "(b) corpus = corp1", "(c) corpus = corp2"],
                         [axis.get_title() for axis in axes])
        self.assertEqual(0, len(axes[0].figure.legends))
        # The first group is at the top
        self.assertEqual(["codec3", "codec2", "codec1", "codec0"],
                         [t.get_text() for t in axes[0].get_yticklabels()])
        self.assertEqual(1, len({axis.get_xlim() for axis in axes}))
        self.assertEqual(1, len({axis.get_ylim() for axis in axes}))
        self.assertFalse(axes[1].yaxis.get_tick_params()["labelleft"])
        self.assertEqual("boxplot", jobs[0].render_mode)

    def test_boxplot_with_a_missing_group_keeps_the_rows(self):
        df = self.df[~((self.df.corpus == "corp1") & (self.df.codec == "codec1"))]
        _, jobs, axes = self.boxplot(df=df)
        self.assertEqual(4, len(axes[0].get_yticks()))
        positions = {name: {tuple(pld.y_values) for panel in jobs[0].pds_by_panel.values()
                            for pld in panel.get(name, []) if not isinstance(pld, enb.analysis.VerticalLine)}
                     for name in jobs[0].group_name_order}
        self.assertTrue(all(len(p) == 1 for p in positions.values()), positions)

    def test_boxplot_with_a_baseline(self):
        _, _, axes = self.boxplot(reference_group="codec0")
        self.assertEqual(3, len(axes))
        # the baseline is shown by default, at zero
        self.assertEqual(["codec3", "codec2", "codec1", "codec0"], [t.get_text() for t in axes[0].get_yticklabels()])

    def test_scatter_histogram_and_dict_line(self):
        _, _, axes = self.draw(A.TwoNumericAnalyzer(), target_columns=[("rate", "psnr")], group_by="codec",
                               selected_render_modes=["scatter"], facet_by="corpus")
        self.assertEqual(3, len(axes))
        self.assertEqual(4, len(axes[0].figure.legends[0].get_texts()))
        analyzer = A.ScalarNumericAnalyzer()
        analyzer.show_global = False
        _, _, axes = self.draw(analyzer, target_columns=["rate"], group_by="codec",
                               selected_render_modes=["histogram"], facet_by="corpus")
        self.assertEqual(3, len(axes))
        self.assertEqual(1, len({axis.get_xlim() for axis in axes}))
        self.assertEqual(4, len(axes[0].figure.legends[0].get_texts()))
        analyzer = A.DictNumericAnalyzer()
        analyzer.show_global = False
        _, _, axes = self.draw(analyzer, target_columns=["d"], group_by="codec", key_to_x=dict(a=1, b=2, c=3),
                               facet_by="corpus")
        self.assertEqual(3, len(axes))
        self.assertEqual(4, len(axes[0].figure.legends[0].get_texts()))

    def test_all_the_panels_use_the_same_histogram_bins(self):
        analyzer = A.ScalarNumericAnalyzer()
        _, jobs, _ = self.draw(analyzer, target_columns=["rate"], group_by="codec", show_global=False,
                               selected_render_modes=["histogram"], facet_by="corpus")
        edges = set()
        for panel in jobs[0].pds_by_panel.values():
            for plds in panel.values():
                for pld in plds:
                    if isinstance(pld, enb.analysis.BarData):
                        edges.add(round(float(pld.extra_kwargs["width"]), 9))
        self.assertEqual(1, len(edges))


class TestErrorsAndCompatibility(Env):
    def test_a_missing_column_lists_the_available_ones(self):
        with self.assertRaises(ValueError) as context:
            self.line(facet_by="corpuss")
        message = str(context.exception)
        self.assertIn("'corpuss'", message)
        self.assertIn("'corpus'", message)
        self.assertIn("'codec'", message)
        self.assertIn("Did you mean 'corpus'", message)
        with self.assertRaisesRegex(ValueError, "Available columns"):
            self.line(facet_by="zzz_nothing_like_it")

    def test_too_many_values_name_the_column(self):
        df = self.df.assign(many=[f"v{i}" for i in range(len(self.df))])
        with self.assertRaisesRegex(ValueError, "'many'.*160 distinct values.*12"):
            self.line(df=df, facet_by="many")
        df = self.df.assign(twelve=[f"v{i % 12}" for i in range(len(self.df))])
        _, _, axes = self.line(df=df, facet_by="twelve")
        self.assertEqual(12, len(axes))
        self.assertEqual((4, 3), grid_shape(axes)[:2])

    def test_the_errors_are_raised_by_get_df_and_collected_by_render(self):
        analyzer = A.TwoNumericAnalyzer()
        with self.assertRaisesRegex(ValueError, "not a column"):
            analyzer.get_df(full_df=self.df, target_columns=[("rate", "psnr")], group_by="codec",
                            facet_by="nope", column_to_properties=self.cp)
        analyzer.plan(full_df=self.df, target_columns=[("rate", "psnr")], group_by="codec", facet_by="nope",
                      column_to_properties=self.cp)
        with self.assertRaises(A.PlotBatchError) as context:
            analyzer.render()
        self.assertIn("not a column", str(context.exception))

    def test_unsupported_analyzers_say_so(self):
        with self.assertRaisesRegex(ValueError, "does not support facet_by"):
            A.ScalarNumeric2DAnalyzer().get_df(
                full_df=self.df, target_columns=[("x", "y", "rate")], facet_by="corpus", column_to_properties=self.cp)

    def test_without_facet_by_the_output_is_as_before(self):
        outputs = []
        for name, extra in (("before", {}), ("none", dict(facet_by=None)), ("order", dict(facet_order=["a"]))):
            options.plot_dir = os.path.join(self.tmp, name)
            analyzer = A.TwoNumericAnalyzer()
            summary = analyzer.get_df(full_df=self.df, target_columns=[("rate", "psnr")], group_by="codec",
                                      selected_render_modes=["line"], column_to_properties=self.cp, **extra)
            self.assertNotIn("facet_value", summary.columns)
            paths = sorted(glob.glob(os.path.join(options.plot_dir, "*.pdf")))
            self.assertEqual(1, len(paths))
            self.assertNotIn("facetby", paths[0])
            outputs.append((os.path.basename(paths[0]), pdf_body(paths[0])))
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0], outputs[2])

    def test_facet_options_without_facet_by_are_rejected_clearly(self):
        with self.assertRaisesRegex(TypeError, "share_x"):
            A.TwoNumericAnalyzer().get_df(full_df=self.df, target_columns=[("rate", "psnr")], group_by="codec",
                                          column_to_properties=self.cp, share_x=False)


RECORDER = """
import json
def modify(ax):
    spec = ax.get_subplotspec().get_gridspec()
    with open({path!r}, "a", encoding="utf-8") as file:
        file.write(json.dumps(dict(title=ax.get_title(), shape=list(spec.get_geometry()),
                                   legends=len(ax.figure.legends), axes=len(ax.figure.axes),
                                   width=float(ax.figure.get_size_inches()[0]),
                                   own_legend=ax.get_legend() is not None)) + "\\n")
"""


class TestDeclarativeFacets(unittest.TestCase):
    """The same through enb.Analysis (figures are drawn by the workers: `modify` records what it sees in a file)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_facets_decl_")
        self.saved = (options.plot_dir, options.analysis_dir)
        options.plot_dir = os.path.join(self.tmp, "plots")
        options.analysis_dir = os.path.join(self.tmp, "analysis")
        self.df = cases.make_df()
        self.record_path = os.path.join(self.tmp, "calls.jsonl")
        namespace = {}
        exec(RECORDER.format(path=self.record_path), namespace)  # pylint: disable=exec-used
        self.modify = namespace["modify"]

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def calls(self):
        with open(self.record_path, encoding="utf-8") as file:
            return [json.loads(line) for line in file]

    def run_analysis(self, *specs, **kwargs):
        analysis = enb.Analysis(df=self.df, **kwargs)
        for spec in specs:
            analysis.plot(spec)
        analysis.run()
        return analysis

    def test_line_with_facets(self):
        analysis = self.run_analysis(
            enb.analysis.Line("rate", "psnr", group_by="codec", facet_by="corpus", facet_columns=3, extra=enb.analysis.Custom(self.modify)),
            style="ieee")
        calls = sorted(self.calls(), key=lambda c: c["title"])
        self.assertEqual(["(a) corpus = corp0", "(b) corpus = corp1", "(c) corpus = corp2"],
                         [c["title"] for c in calls])
        self.assertTrue(all(c["shape"][:2] == [1, 3] and c["legends"] == 1 and not c["own_legend"] for c in calls))
        self.assertEqual(1, len(analysis.requests))
        self.assertTrue(os.path.isfile(analysis.requests[0].output_paths[0]))

    def test_boxplot_where_and_baseline(self):
        spec = enb.analysis.Boxplot("rate", group_by="codec", facet_by="corpus", where="corpus != 'corp1'",
                           baseline="codec0", extra=enb.analysis.Custom(self.modify), fig_width=3.5, facet_columns=1)
        self.run_analysis(spec, style="ieee")
        calls = sorted(self.calls(), key=lambda c: c["title"])
        self.assertEqual(["(a) corpus = corp0", "(b) corpus = corp2"], [c["title"] for c in calls])
        self.assertTrue(all(c["shape"][:2] == [2, 1] and c["legends"] == 0 for c in calls))
        self.assertTrue(all(abs(c["width"] - 3.5) < 1e-6 for c in calls))

    def test_other_specs_accept_facet_by(self):
        self.df["rate_dict"] = [dict(a=1.0, b=2.0)] * len(self.df)
        for spec in (enb.analysis.Scatter("rate", "psnr", group_by="codec", facet_by="corpus"),
                     enb.analysis.Histogram("rate", group_by="codec", facet_by="corpus"),
                     enb.analysis.Line("d", group_by="codec", facet_by="corpus", key_to_x=dict(a=1, b=2, c=3))):
            self.assertEqual("corpus", spec.facet_by)
        self.assertIsNone(enb.analysis.Line("rate", "psnr").facet_by)

    def test_a_missing_facet_column_fails_the_analysis_with_the_columns(self):
        analysis = enb.Analysis(df=self.df)
        # The mistake is found when the plot is declared, before anything is computed
        with self.assertRaisesRegex(ValueError, "'corpusx' is not a column.*Did you mean 'corpus'"):
            analysis.plot(enb.analysis.Line("rate", "psnr", group_by="codec", facet_by="corpusx"))
        # Through the analyzer (no declarative check), the renderer names the columns
        analyzer = A.TwoNumericAnalyzer()
        with self.assertRaisesRegex((ValueError, A.PlotBatchError), "corpus"):
            analyzer.get_df(full_df=self.df, target_columns=[("rate", "psnr")], group_by="codec",
                            facet_by="corpusx", selected_render_modes=["line"], output_plot_dir=self.tmp)


if __name__ == '__main__':
    unittest.main()
