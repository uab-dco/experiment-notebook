#!/usr/bin/env python3
"""Tests of the plottable elements for engineering plots (sets of lines, marks on the axis lines) and of their use
through the analyzers (`plan`/`render`, DictNumericAnalyzer), with thin lines without markers.
Run by test_all.py; alone: `cd test && ./test_plot_elements.py`.
"""
import os
import shutil
import tempfile
import unittest

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd
from matplotlib import pyplot as plt

import enb
from enb.config import options

options.cpu_limit = 2
A = enb.analysis
P = enb.analysis


def axes_of_size(ylim=(0, 10), xlim=(0, 100)):
    figure, axes = plt.subplots()
    axes.set_xlim(*xlim)
    axes.set_ylim(*ylim)
    figure.canvas.draw()
    return figure, axes


def display_segments(axes, collection):
    """The segments of the collection in display coordinates (after the transform of the collection)."""
    transform = collection.get_transform()
    return [transform.transform(np.array(segment)) for segment in collection.get_segments()]


class TestLineSets(unittest.TestCase):
    def tearDown(self):
        plt.close("all")

    def test_vertical_lines_span_the_axes_with_the_given_style(self):
        _, axes = axes_of_size()
        P.VerticalLines([10, 20, 30], color="red", line_style=":", line_width=2, alpha=0.5, zorder=7).render(axes)
        collection = axes.collections[-1]
        segments = display_segments(axes, collection)
        self.assertEqual(len(segments), 3)
        bottom, top = axes.transAxes.transform((0, 0))[1], axes.transAxes.transform((0, 1))[1]
        for position, segment in zip((10, 20, 30), segments):
            self.assertAlmostEqual(segment[0][0], axes.transData.transform((position, 0))[0])
            self.assertAlmostEqual(segment[0][1], bottom)
            self.assertAlmostEqual(segment[1][1], top)
        self.assertEqual(list(collection.get_linewidths()), [2])
        self.assertEqual(matplotlib.colors.to_hex(collection.get_colors()[0]), "#ff0000")
        self.assertEqual(collection.get_alpha(), 0.5)
        self.assertEqual(collection.get_zorder(), 7)

    def test_vertical_lines_part_of_the_height(self):
        _, axes = axes_of_size()
        P.VerticalLines([10], ymin=0.25, ymax=0.75).render(axes)
        segment = display_segments(axes, axes.collections[-1])[0]
        self.assertAlmostEqual(segment[0][1], axes.transAxes.transform((0, 0.25))[1])
        self.assertAlmostEqual(segment[1][1], axes.transAxes.transform((0, 0.75))[1])

    def test_horizontal_lines(self):
        _, axes = axes_of_size()
        P.HorizontalLines([2, 5], xmin=0.1, xmax=0.9, line_style="--").render(axes)
        segments = display_segments(axes, axes.collections[-1])
        self.assertEqual(len(segments), 2)
        for position, segment in zip((2, 5), segments):
            self.assertAlmostEqual(segment[0][1], axes.transData.transform((0, position))[1])
            self.assertAlmostEqual(segment[0][0], axes.transAxes.transform((0.1, 0))[0])
            self.assertAlmostEqual(segment[1][0], axes.transAxes.transform((0.9, 0))[0])

    def test_no_positions(self):
        _, axes = axes_of_size()
        P.VerticalLines([]).render(axes)
        P.HorizontalLines([]).render(axes)


class TestAxisTicks(unittest.TestCase):
    def tearDown(self):
        plt.close("all")

    def segments(self, **kwargs):
        _, axes = axes_of_size()
        P.AxisTicks(**kwargs).render(axes)
        return axes, display_segments(axes, axes.collections[-1])

    def test_bottom_ticks_with_a_fraction_of_the_axes(self):
        axes, segments = self.segments(positions=[10, 40], length=0.1)
        for position, segment in zip((10, 40), segments):
            self.assertAlmostEqual(segment[0][0], axes.transData.transform((position, 0))[0])
            self.assertAlmostEqual(segment[0][1], axes.transAxes.transform((0, 0))[1])
            self.assertAlmostEqual(segment[1][1], axes.transAxes.transform((0, 0.1))[1])

    def test_top_ticks_go_down(self):
        axes, segments = self.segments(positions=[10], length=0.1, edge="top")
        self.assertAlmostEqual(segments[0][0][1], axes.transAxes.transform((0, 1))[1])
        self.assertAlmostEqual(segments[0][1][1], axes.transAxes.transform((0, 0.9))[1])

    def test_ticks_with_a_length_in_data_units(self):
        axes, segments = self.segments(positions=[10], length=2, length_units="data", start=0)
        self.assertAlmostEqual(segments[0][0][1], axes.transData.transform((0, 0))[1])
        self.assertAlmostEqual(segments[0][1][1], axes.transData.transform((0, 2))[1])

    def test_left_and_right_ticks(self):
        axes, segments = self.segments(positions=[3], length=0.05, edge="left")
        self.assertAlmostEqual(segments[0][0][0], axes.transAxes.transform((0, 0))[0])
        self.assertAlmostEqual(segments[0][1][0], axes.transAxes.transform((0.05, 0))[0])
        self.assertAlmostEqual(segments[0][0][1], axes.transData.transform((0, 3))[1])
        axes, segments = self.segments(positions=[3], length=5, edge="right", length_units="data", start=100)
        self.assertAlmostEqual(segments[0][0][0], axes.transData.transform((100, 0))[0])
        self.assertAlmostEqual(segments[0][1][0], axes.transData.transform((95, 0))[0])

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            P.AxisTicks([1], 0.1, edge="middle")
        with self.assertRaises(ValueError):
            P.AxisTicks([1], 0.1, length_units="pixels")
        with self.assertRaises(ValueError):
            P.AxisTicks([1], 2, length_units="data")


class TestMarkers(unittest.TestCase):
    def test_combined_groups_keep_no_marker(self):
        groups = {name: [P.LineData(x_values=[0, 1], y_values=[0, 1], marker=marker)]
                  for name, marker in (("a", "None"), ("b", "o"), ("c", None))}
        enb.analysis.draw._combine_groups(
            combine_groups=True, legend_position="best", pds_by_group_name=groups, show_legend=False,
            sorted_group_names=["a", "b", "c"], y_labels_by_group_name=None)
        self.assertEqual(groups["a"][0].marker, "None")
        self.assertEqual(groups["b"][0].marker, enb.analysis.draw.marker_cycle[1])
        self.assertEqual(groups["c"][0].marker, enb.analysis.draw.marker_cycle[2])


class TestThroughTheAnalyzer(unittest.TestCase):
    """What the plots of dict columns with fixed limits, ticks, lines and marks need goes through plan/render."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_plot_elements_")
        self.x = np.linspace(-8, 6, 60)
        self.df = pd.DataFrame([
            dict(model=model, log2_mean={i: float(v) for i, v in enumerate(self.x)},
                 redundancy={i: float(factor * np.exp(-((v + 2) ** 2) / 20)) for i, v in enumerate(self.x)})
            for model, factor in (("geometric", 0.2), ("laplacian", 0.15))])
        self.properties = {
            "model": enb.tables.ColumnProperties("model"),
            "log2_mean": enb.tables.ColumnProperties("log2_mean", has_dict_values=True),
            "redundancy": enb.tables.ColumnProperties("redundancy", label="Redundancy", has_dict_values=True)}
        self.saved = (options.plot_dir, options.analysis_dir)
        options.plot_dir = os.path.join(self.tmp, "plots")
        options.analysis_dir = os.path.join(self.tmp, "analysis")

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def analyzer(self):
        analyzer = A.DictNumericAnalyzer()
        analyzer.show_individual_samples = False
        analyzer.show_y_std = False
        analyzer.show_global = False
        analyzer.combine_groups = True
        analyzer.show_legend = True
        analyzer.main_marker = "None"
        analyzer.main_alpha = 1
        analyzer.main_line_width = 1
        return analyzer

    def test_all_the_options_reach_the_figure(self):
        extras = [P.VerticalLines([-6, -3], line_style=":", color="#999999"),
                  P.VerticalLines([-4], line_style="--", color="#444444", line_width=0.8),
                  P.AxisTicks([-7, 0], 0.07, line_width=1.4, zorder=4)]
        colors = {"geometric": "#2a78d6", "laplacian": "#eb6834"}
        analyzer = self.analyzer()
        request = analyzer.plan(
            self.df, "redundancy", group_by="model", column_to_properties=self.properties, show_count=False,
            key_to_x={i: float(v) for i, v in enumerate(self.x)}, extra_plds=extras, x_min=-8, x_max=6, y_min=0,
            y_max=0.3, x_tick_list=list(range(-8, 7)),
            x_tick_label_list=[str(t) if t % 2 == 0 else "" for t in range(-8, 7)], legend_position="upper left",
            plot_title="", fig_width=5, fig_height=2.2, global_x_label="Mean", color_by_group_name=colors,
            y_labels_by_group_name={"geometric": "Geometric", "laplacian": "Discretized Laplacian"},
            tick_direction="out", output_formats=("pdf",))
        analyzer.render()
        self.assertEqual(len(request.jobs), 1)
        job = request.jobs[0]
        self.assertEqual(job.extra_plds, extras)
        self.assertEqual((job.config.x_min, job.config.x_max, job.config.y_min, job.config.y_max), (-8, 6, 0, 0.3))
        self.assertEqual(job.config.legend_position, "upper left")
        self.assertEqual(job.config.plot_title, "")
        self.assertEqual((job.config.fig_width, job.config.fig_height), (5, 2.2))
        self.assertEqual(job.config.tick_direction, "out")
        self.assertEqual(job.x_tick_list, list(range(-8, 7)))
        self.assertEqual(job.color_by_group_name, colors)
        self.assertEqual(sorted(job.pds_by_group_name), ["geometric", "laplacian"])
        for plds in job.pds_by_group_name.values():
            self.assertEqual(len(plds), 1)
            self.assertEqual((plds[0].marker, plds[0].line_width, plds[0].alpha), ("None", 1, 1))
        self.assertTrue(all(result.ok for result in request.results), [r.error for r in request.results])
        self.assertTrue(os.path.getsize(job.output_path) > 0)

    def test_old_code_with_global_y_label_margin_keeps_working(self):
        class OldAnalyzer(A.DictNumericAnalyzer):
            global_y_label_margin = 8

        analyzer = OldAnalyzer()
        for attribute in ("show_individual_samples", "show_y_std", "show_global"):
            setattr(analyzer, attribute, False)
        request = analyzer.plan(
            self.df, "redundancy", group_by="model", column_to_properties=self.properties, show_count=False,
            key_to_x={i: float(v) for i, v in enumerate(self.x)}, global_y_label_margin=15, output_formats=("pdf",))
        analyzer.render()
        self.assertTrue(all(result.ok for result in request.results), [r.error for r in request.results])
        self.assertTrue(os.path.getsize(request.jobs[0].output_path) > 0)

    def test_default_markers_do_not_change(self):
        self.assertEqual(A.DictNumericAnalyzer.main_marker, "o")
        analyzer = A.DictNumericAnalyzer()
        request = analyzer.plan(self.df, "redundancy", group_by="model", column_to_properties=self.properties,
                                key_to_x={i: float(v) for i, v in enumerate(self.x)})
        analyzer.render()
        lines = [pld for plds in request.jobs[0].pds_by_group_name.values() for pld in plds
                 if isinstance(pld, P.LineData)]
        self.assertTrue(lines and all(line.marker == "o" for line in lines))


class TestAnalysisDirPerRequest(TestThroughTheAnalyzer):
    """The tables of each request go to its output_analysis_dir, in the main process and in the workers."""

    def _check(self, serial_summary):
        analyzer = A.DictNumericAnalyzer()
        analyzer.serial_summary = serial_summary
        global_dir = options.analysis_dir
        dirs = [os.path.join(self.tmp, f"tables_{i}") for i in range(2)]
        keys = {i: float(v) for i, v in enumerate(self.x)}
        for directory in dirs:
            analyzer.plan(self.df, "redundancy", group_by="model", column_to_properties=self.properties,
                          key_to_x=keys, output_analysis_dir=directory)
        analyzer.plan(self.df, "redundancy", group_by="model", column_to_properties=self.properties,
                      key_to_x=keys, output_analysis_dir="")
        analyzer.render()
        listings = [sorted(os.listdir(d)) for d in dirs]
        self.assertTrue(listings[0], listings)
        self.assertEqual(listings[0], listings[1])
        # The request without directory writes nothing, and the global one is not used
        self.assertFalse(os.path.exists(options.analysis_dir) and os.listdir(options.analysis_dir))
        self.assertEqual(options.analysis_dir, global_dir)

    def test_in_the_main_process(self):
        self._check(True)

    def test_in_the_workers(self):
        self._check(False)

    def test_default_is_the_global_option(self):
        analyzer = A.DictNumericAnalyzer()
        analyzer.plan(self.df, "redundancy", group_by="model", column_to_properties=self.properties,
                      key_to_x={i: float(v) for i, v in enumerate(self.x)})
        analyzer.render()
        self.assertTrue(os.listdir(options.analysis_dir))


class TestGlobalYLabelPlacement(unittest.TestCase):
    """The global y label sits `axes.labelpad` points left of the widest tick label, whatever its width.
    The former global_y_label_margin option is ignored (with a warning), not an error."""

    def gap_in_points(self, y_scale, groups=1, **render_options):
        import enb
        gaps = []
        original_save = enb.analysis.draw._save_figure

        def measure(path, **kwargs):
            figure = plt.gcf()
            figure.canvas.draw()
            renderer = figure.canvas.get_renderer()
            label = figure.axes[-1].yaxis.label.get_window_extent(renderer)
            tick_left = min(text.get_window_extent(renderer).x0 for axes in figure.axes[:-1]
                            for text in axes.yaxis.get_ticklabels() if text.get_visible() and text.get_text())
            gaps.append((tick_left - label.x1) * 72 / figure.dpi)

        x = np.arange(10)
        pds = {f"g{i}": [P.LineData(x_values=x, y_values=x * y_scale, label="a")] for i in range(groups)}
        enb.analysis.draw._save_figure = measure
        try:
            enb.analysis.render_plds_by_group(
                pds, "unused.pdf", enb.tables.ColumnProperties(name="c"), "x", "Label", **render_options)
        finally:
            enb.analysis.draw._save_figure = original_save
        return gaps[0]

    def test_distance_does_not_depend_on_the_tick_labels(self):
        for y_scale in (1, 1e5, 1e-3):
            for groups in (1, 2):
                self.assertAlmostEqual(self.gap_in_points(y_scale, groups), plt.rcParams["axes.labelpad"],
                                       delta=0.5, msg=f"{y_scale} {groups}")

    def test_removed_option_is_ignored(self):
        self.assertAlmostEqual(self.gap_in_points(1, global_y_label_margin=15), plt.rcParams["axes.labelpad"],
                               delta=0.5)

    def test_other_unknown_options_still_fail(self):
        with self.assertRaises(TypeError):
            self.gap_in_points(1, not_an_option=1)


if __name__ == "__main__":
    unittest.main()
