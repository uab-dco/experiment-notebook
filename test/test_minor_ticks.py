#!/usr/bin/env python3
"""Tests of the minor ticks and subgrid of the plots: numeric axes have them, also with custom ticks or tick labels,
and discrete axes (text, true/false, names of groups) do not.
Run by test_all.py; alone: `cd test && ./test_minor_ticks.py`.
"""

import collections
import os
import tempfile
import unittest
from unittest import mock

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd
from matplotlib import pyplot as plt

import enb
from enb.config import options

A = enb.analysis

#: What an axis shows within its limits: major tick positions, minor tick positions, and how many minor tick marks and
#: minor grid lines are visible
AxisState = collections.namedtuple("AxisState", "majors minors marks grid")


def state_of(axis):
    low, high = sorted(axis.get_view_interval())
    margin = 1e-9 * (high - low)

    def inside(value):
        return low - margin <= value <= high + margin

    ticks = [(tick, value) for tick, value in zip(axis.get_minor_ticks(), axis.get_minorticklocs()) if inside(value)]
    return AxisState(majors=[round(float(v), 8) for v in axis.get_majorticklocs() if inside(v)],
                     minors=[round(float(v), 8) for _, v in ticks],
                     marks=sum(tick.tick1line.get_visible() for tick, _ in ticks),
                     grid=sum(tick.gridline.get_visible() for tick, _ in ticks))


class MinorTicksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = options.plot_dir, options.analysis_dir
        options.plot_dir = os.path.join(self.tmp.name, "plots")
        options.analysis_dir = os.path.join(self.tmp.name, "analysis")
        count = 30
        self.df = pd.DataFrame(dict(
            rate=np.linspace(0.5, 7.5, count), psnr=np.linspace(30, 55, count) + np.arange(count) % 3,
            codec=[("jpeg", "png", "flac")[i % 3] for i in range(count)],
            corpus=[("a", "b")[i % 2] for i in range(count)], lossless=[i % 4 == 0 for i in range(count)],
            level=[i % 5 for i in range(count)],
            by_name=[{"red": 1.0 + i, "green": 2.0, "blue": 3.0} for i in range(count)],
            by_number=[{k: k + i for k in range(20)} for i in range(count)],
            counts=[{1: 2, 2: 3, 3: 1 + i % 2} for i in range(count)]))

    def tearDown(self):
        plt.close("all")
        options.plot_dir, options.analysis_dir = self.previous
        self.tmp.cleanup()

    def render(self, job):
        """Draw a job in this process. Return [(x AxisState, y AxisState)] of the axes with data."""
        found = []

        def look(*_, **__):
            for axes in plt.gcf().axes:
                if axes.get_frame_on() and axes.get_label() != "<colorbar>":
                    found.append((state_of(axes.xaxis), state_of(axes.yaxis)))

        with mock.patch.object(enb.analysis.draw, "_save_figure", look):
            result = job.render()
        self.assertTrue(result.ok, result.traceback)
        self.assertTrue(found)
        return found

    def jobs(self, *specs, **kwargs):
        """The jobs of the plots of the table (those that enb.analysis.Analysis would draw)."""
        analysis = A.Analysis(df=self.df)
        for spec in specs:
            analysis.plot(spec)
        with mock.patch.object(enb.analysis, "render_all") as render_all:
            analysis.run()
        jobs = list(render_all.call_args.kwargs["extra_jobs"])
        for analyzer in render_all.call_args.args[0]:
            for request in list(analyzer._queue):
                analyzer._queue.remove(request)
                analyzer._normalize_request(request)
                jobs.extend(analyzer._reduce_request(request)[1])
        return jobs

    def draw(self, spec):
        job, = self.jobs(spec)
        job.config.show_grid, job.config.show_subgrid = True, True
        if job.grid is not None:
            for cell in job.grid.cells:
                cell.job.config.show_grid, cell.job.config.show_subgrid = True, True
        return self.render(job)

    def render_data(self, x_values=(0, 1, 2, 3, 4), y_values=(0, 3, 1, 4, 2), column_properties=None, **kwargs):
        """Render a line with render_plds_by_group. Return the (x, y) AxisState of its axes."""
        found = []

        def look(*_, **__):
            axes = plt.gcf().axes[0]
            found.append((state_of(axes.xaxis), state_of(axes.yaxis)))

        kwargs = dict(dict(show_grid=True, show_subgrid=True, style_list=["default"]), **kwargs)
        with mock.patch.object(enb.analysis.draw, "_save_figure", look):
            enb.analysis.render_plds_by_group(
                pds_by_group_name={"g": [A.LineData(x_values=list(x_values), y_values=list(y_values))]},
                output_plot_path=os.path.join(self.tmp.name, "data.pdf"),
                column_properties=column_properties or enb.tables.ColumnProperties(name="y"),
                global_x_label="x", global_y_label="y", **kwargs)
        return found[0]

    def assertMinor(self, state):
        self.assertGreater(len(state.minors), 0, state)
        self.assertEqual(state.marks, len(state.minors), state)
        self.assertEqual(state.grid, len(state.minors), state)

    def assertNoMinor(self, state):
        self.assertEqual((state.minors, state.marks, state.grid), ([], 0, 0), state)

    def assertSameSubgrid(self, plain, custom):
        """The lines of the subgrid of `custom` are those of `plain` (matplotlib places no minor tick under a major)."""
        lines = set(plain.minors) | set(plain.majors)
        self.assertEqual(set(custom.minors), lines - set(custom.majors))
        self.assertMinor(custom)


class TestRenderer(MinorTicksTest):
    def test_without_custom_ticks(self):
        for state in self.render_data():
            self.assertMinor(state)

    def test_custom_numeric_ticks_keep_the_subgrid(self):
        plain_x, plain_y = self.render_data()
        for labels in (["0", "0.7", "3.1"], ["0%", "17.5%", "100%"], None):
            with self.subTest(labels=labels):
                x, y = self.render_data(x_tick_list=[0, 0.7, 3.1], x_tick_label_list=labels)
                self.assertEqual(x.majors, [0, 0.7, 3.1])
                self.assertSameSubgrid(plain_x, x)
                self.assertEqual(y, plain_y)
        x, y = self.render_data(y_tick_list=[0.3, 3.3], y_tick_label_list=["0.3", "3.3"])
        self.assertSameSubgrid(plain_y, y)
        self.assertEqual(x, plain_x)

    def test_one_custom_tick(self):
        plain_x, _ = self.render_data()
        x, _ = self.render_data(x_tick_list=[2], x_tick_label_list=["2"])
        self.assertSameSubgrid(plain_x, x)

    def test_text_labels(self):
        ticks = dict(x_tick_list=[0, 1, 2, 3, 4], x_tick_label_list=list("abcde"))
        x, y = self.render_data(**ticks)
        self.assertNoMinor(x)
        self.assertMinor(y)
        x, y = self.render_data(y_tick_list=[0, 4], y_tick_label_list=["low", "high"])
        self.assertMinor(x)
        self.assertNoMinor(y)
        # What the caller says about the axis comes first
        self.assertMinor(self.render_data(x_discrete=False, **ticks)[0])
        self.assertNoMinor(self.render_data(x_discrete=True)[0])
        self.assertNoMinor(self.render_data(y_discrete=True)[1])

    def test_no_ticks(self):
        x, y = self.render_data(y_tick_list=[], y_tick_label_list=[])
        self.assertMinor(x)
        self.assertNoMinor(y)

    def test_hist_label_dict(self):
        properties = enb.tables.ColumnProperties(name="y", hist_label_dict={i: str(i * 10) for i in range(5)})
        x, y = self.render_data(column_properties=properties)
        self.assertNoMinor(x)
        self.assertMinor(y)

    def test_log_axis_with_custom_ticks(self):
        data = dict(y_values=(1, 10, 100, 1000, 10000), semilog_y=True)
        _, plain = self.render_data(**data)
        _, custom = self.render_data(y_tick_list=[5, 500], y_tick_label_list=["5", "500"], **data)
        self.assertEqual(custom.majors, [5, 500])
        self.assertSameSubgrid(plain, custom)

    def test_style_with_minor_ticks_by_default(self):
        style = os.path.join(self.tmp.name, "minor.mplstyle")
        with open(style, "w", encoding="utf-8") as style_file:
            style_file.write("xtick.minor.visible: True\nytick.minor.visible: True\n"
                             "axes.grid: True\naxes.grid.which: both\n")
        x, y = self.render_data(style_list=[style], x_discrete=True)
        self.assertNoMinor(x)
        self.assertGreater(len(y.minors), 0)


class TestNumberPlots(MinorTicksTest):
    def test_scatter_and_line(self):
        for spec in (A.Scatter("rate", "psnr"), A.Line("rate", "psnr", group_by="codec"),
                     A.Scatter("rate", "psnr", x_tick_list=[1, 2.3, 7], x_tick_label_list=["1", "2.3", "7"])):
            with self.subTest(spec=spec):
                for x, y in self.draw(spec):
                    self.assertMinor(x)
                    self.assertMinor(y)

    def test_text_labels_of_a_numeric_column(self):
        """The column is numeric: its axis keeps the subgrid whatever the tick labels say."""
        x, y = self.draw(A.Scatter("rate", "psnr", x_tick_list=[1, 6], x_tick_label_list=["low", "high"]))[0]
        self.assertMinor(x)
        self.assertMinor(y)

    def test_histogram(self):
        for x, y in self.draw(A.Histogram("psnr", group_by="codec")):
            self.assertMinor(x)
            self.assertMinor(y)

    def test_one_row_per_group(self):
        for spec in (A.Boxplot("psnr", group_by="codec"), A.MeanBars("psnr", group_by="codec"),
                     A.Boxplot("psnr", group_by="codec", facet_by="corpus"),
                     A.MeanBars("psnr", group_by="codec", facet_by="corpus"),
                     A.Boxplot("psnr", group_by=["codec", "corpus"])):
            with self.subTest(spec=spec):
                for x, y in self.draw(spec):
                    self.assertMinor(x)
                    self.assertNoMinor(y)

    def test_cdf_has_custom_numeric_y_ticks(self):
        x, y = self.draw(A.CDF("psnr", group_by="codec"))[0]
        self.assertMinor(x)
        self.assertMinor(y)
        self.assertEqual(y.majors, [0, 0.25, 0.5, 0.75, 1])

    def test_contour_with_custom_ticks(self):
        x, y = self.draw(A.Contour("rate", "level", "psnr", x_tick_list=[1, 6], x_tick_label_list=["1", "6"]))[0]
        self.assertGreater(x.marks, 0)
        self.assertGreater(y.marks, 0)

    def test_colormap(self):
        x, y = self.draw(A.Colormap("rate", "psnr", "level"))[0]
        self.assertMinor(x)
        self.assertMinor(y)


class TestCellPlots(MinorTicksTest):
    def assertAxes(self, spec, x_discrete, y_discrete):
        with self.subTest(spec=spec):
            for x, y in self.draw(spec):
                (self.assertNoMinor if x_discrete else self.assertMinor)(x)
                (self.assertNoMinor if y_discrete else self.assertMinor)(y)

    def test_text_and_true_false(self):
        self.assertAxes(A.Histogram("codec"), True, False)
        self.assertAxes(A.Histogram("lossless", group_by="corpus"), True, False)
        self.assertAxes(A.Scatter("codec", "psnr"), True, False)
        self.assertAxes(A.Scatter("rate", "lossless"), False, True)
        self.assertAxes(A.Scatter("codec", "lossless"), True, True)

    def test_dictionaries(self):
        self.assertAxes(A.Line("by_number"), False, False)
        self.assertAxes(A.Line("by_name"), True, False)
        self.assertAxes(A.MeanBars("by_name"), True, False)
        self.assertAxes(A.MeanBars("counts"), False, False)
        self.assertAxes(A.Boxplot("by_name"), True, False)
        self.assertAxes(A.CDF("counts", mode="counts"), False, False)
        self.assertAxes(A.Histogram("by_name", mode="pairs", style="heatmap"), True, True)

    def test_dictionary_keys_placed_next_to_each_other(self):
        """DictNumericAnalyzer with its default x_by_key_value=False writes the first, middle and last keys: numeric
        keys keep the subgrid, text keys have none."""
        for column, discrete in (("by_number", False), ("by_name", True)):
            with self.subTest(column=column):
                analyzer = A.DictNumericAnalyzer()
                request = analyzer.plan(full_df=self.df, target_columns=[column], show_grid=True, show_subgrid=True)
                analyzer._queue.remove(request)
                analyzer._normalize_request(request)
                job, = analyzer._reduce_request(request)[1]
                self.assertIsNotNone(job.x_tick_label_list)
                x, y = self.render(job)[0]
                (self.assertNoMinor if discrete else self.assertMinor)(x)
                self.assertMinor(y)


class TestFiguresOfSeveralAxes(MinorTicksTest):
    def test_grid(self):
        axes = self.draw(A.Grid([[A.Line("rate", "psnr"), A.Boxplot("psnr", group_by="codec"),
                                  A.Histogram("codec")]]))
        (line_x, line_y), (box_x, box_y), (text_x, text_y) = axes
        for state in (line_x, line_y, box_x, text_y):
            self.assertMinor(state)
        self.assertNoMinor(box_y)
        self.assertNoMinor(text_x)

    def test_panels_share_custom_ticks(self):
        plain = self.draw(A.Line("rate", "psnr", facet_by="corpus"))
        custom = self.draw(A.Line("rate", "psnr", facet_by="corpus", x_tick_list=[1, 2.3, 7],
                                  x_tick_label_list=["1", "2.3", "7"]))
        self.assertEqual(len(custom), 2)
        for (plain_x, _), (x, y) in zip(plain, custom):
            self.assertSameSubgrid(plain_x, x)
            self.assertMinor(y)


if __name__ == "__main__":
    unittest.main()
