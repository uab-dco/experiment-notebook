#!/usr/bin/env python3
"""Tests of the splits of a plot (`splits=` with enb.analysis.AxisSplit): more axes on the north, east, south and west
sides of a plot, each with its own range (and scale) along one axis. The figures are inspected through their matplotlib
axes (number, position, limits, shared axes, tick labels, scales, legend and title), no image is opened.
Run by test_all.py; alone: `cd test && ./test_plot_splits.py`.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/15"

import itertools
import os
import shutil
import tempfile
import unittest
import unittest.mock

import matplotlib
import matplotlib.backends.backend_agg
import matplotlib.lines

matplotlib.use("Agg")
import numpy as np
import pandas as pd
from matplotlib import pyplot as plt

import enb
from enb.analysis import _grid, draw
from enb.config import options

options.cpu_limit = 2
A = enb.analysis
S = A.AxisSplit


def curve_groups(count=50):
    """Two groups, each a line with a long tail: the last three values are much larger than the rest."""
    x = np.arange(count, dtype=float)
    y = x ** 2 / 10.0
    y[-3:] = [2000.0, 3000.0, 4000.0]
    return {"a": [A.LineData(x_values=x, y_values=y, label="a")],
            "b": [A.LineData(x_values=x, y_values=y * 0.5 + 3, label="b")]}


class Env(unittest.TestCase):
    """Temporary output directories and ways to draw a figure in this process and get its axes."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_plot_splits_")
        self.saved = (options.plot_dir, options.analysis_dir, os.getcwd())
        options.plot_dir = os.path.join(self.tmp, "plots")
        options.analysis_dir = os.path.join(self.tmp, "analysis")
        patcher = unittest.mock.patch.object(enb.logger, "warn")
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self.saved[:2]
        os.chdir(self.saved[2])
        shutil.rmtree(self.tmp, ignore_errors=True)
        plt.close("all")

    def render(self, splits, pds=None, **kwargs):
        """Draw curve_groups (or pds) with render_plds_by_group. Return the list of the axes of the figure that
        modify_axes receives (the main one first), then the figure."""
        axes = []
        kwargs = dict(dict(combine_groups=True, output_formats=("png",), png_dpi=40, modify_axes=axes.append,
                           global_x_label="x label", global_y_label="y label"), **kwargs)
        draw.render_plds_by_group(
            curve_groups() if pds is None else pds, os.path.join(self.tmp, "figure.pdf"),
            enb.tables.ColumnProperties(name="v"), kwargs.pop("global_x_label"), kwargs.pop("global_y_label"),
            splits=splits, **kwargs)
        figure = axes[0].figure
        figure.canvas.draw()
        return axes, figure

    def declared(self, spec, df):
        """Draw a plot of enb.Analysis in this process. Return the axes that modify_axes receives, and the jobs."""
        analysis = enb.Analysis(df=df)
        analysis.plot(spec)
        analyzer, request = analysis._plan(spec, spec.target_columns[0], "stem", analysis._selected(spec, analysis.df),
                                           None)
        axes = []
        analyzer._queue.remove(request)
        analyzer._normalize_request(request)
        _, jobs = analyzer._reduce_request(request)
        for job in jobs:
            job.config.modify_axes = axes.append
            result = job.render()
            self.assertTrue(result.ok, result.traceback)
        return axes, jobs


def tick_labels(axes, axis):
    """The texts of the tick labels that the axes shows on one of its axes ("x" or "y")."""
    return [text.get_text() for text in getattr(axes, f"{axis}axis").get_majorticklabels() if text.get_text()]


def sides_in_order(sides):
    """The sides in the order in which the axes that the tests collect are listed (north, east, south, west)."""
    return [side for side in ("north", "east", "south", "west") if side in sides]


def are_shared(axes_list, first, second, axis):
    """True if two axes share their x or y axis."""
    return getattr(first, f"get_shared_{axis}_axes")().joined(first, second)


def tail_df():
    """Two groups of rows with a long tail, for the declared plots."""
    rng = np.random.default_rng(2)
    count = 400
    x = rng.uniform(0, 10, count)
    y = x ** 2 + rng.normal(0, 1, count)
    y[::40] *= 30
    size = np.where(rng.random(count) < 0.97, rng.gamma(3, 40, count), rng.uniform(1500, 6000, count))
    return pd.DataFrame(dict(codec=rng.choice(["fast", "small"], count), x=x, y=y, size=size))


class TestAxisSplit(unittest.TestCase):
    def test_defaults(self):
        split = S()
        self.assertEqual((split.min, split.max, split.scale, split.size, split.gap, split.break_marks, split.ticks,
                          split.tick_labels, split.label), (None, None, None, 0.33, 0.05, True, None, None, None))

    def test_is_exported_and_has_four_sides(self):
        self.assertIs(enb.analysis.AxisSplit, draw.AxisSplit)
        self.assertEqual(draw.SPLIT_SIDES, ("north", "east", "south", "west"))

    def test_invalid_arguments(self):
        for kwargs in (dict(min=5, max=5), dict(min=6, max=5), dict(scale="log10"), dict(size=0), dict(size=-1),
                       dict(gap=-0.1), dict(min=float("inf")), dict(min="a"), dict(tick_labels=["a"]),
                       dict(ticks=[1, 2], tick_labels=["a"]), dict(size="big")):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                S(**kwargs)

    def test_prepare_splits(self):
        self.assertIsNone(draw.prepare_splits(None))
        self.assertIsNone(draw.prepare_splits({}))
        self.assertIsNone(draw.prepare_splits({"north": None}))
        split = S(min=3)
        prepared = draw.prepare_splits({"west": dict(max=1), "north": split})
        self.assertEqual(list(prepared), ["north", "west"])
        self.assertIsNot(prepared["north"], split)
        self.assertEqual(prepared["north"], split)
        self.assertEqual(prepared["west"], S(max=1))

    def test_prepare_splits_errors(self):
        with self.assertRaisesRegex(ValueError, "Did you mean 'north'"):
            draw.prepare_splits({"nroth": S(min=1)})
        with self.assertRaises(ValueError):
            draw.prepare_splits({"up": S(min=1)})
        with self.assertRaises(TypeError):
            draw.prepare_splits([S(min=1)])
        with self.assertRaises(TypeError):
            draw.prepare_splits({"north": 3})

    def test_prepare_splits_remembers_the_main_limits_that_were_given(self):
        prepared = draw.prepare_splits({"north": S(min=1), "east": S(min=2)}, dict(y_max=9, x_max=None))
        self.assertTrue(prepared["north"]._main_limit_given)
        self.assertFalse(prepared["east"]._main_limit_given)
        # Splits that are already prepared keep what they knew
        again = draw.prepare_splits(prepared, dict(y_max=None, x_max=7))
        self.assertTrue(again["north"]._main_limit_given)
        self.assertFalse(again["east"]._main_limit_given)

    def test_is_picklable(self):
        import pickle
        split = S(min=3, scale="log", ticks=[1, 2])
        self.assertEqual(pickle.loads(pickle.dumps(split)), split)


class TestNumberAndPlacementOfAxes(Env):
    def test_no_splits_is_the_usual_figure(self):
        axes, _ = self.render(None)
        self.assertEqual(len(axes), 1)

    def test_one_split_per_side(self):
        for side, split in (("north", S(min=100)), ("south", S(max=5)), ("east", S(min=40)), ("west", S(max=10))):
            with self.subTest(side=side):
                axes, _ = self.render({side: split})
                self.assertEqual(len(axes), 2)
                main, other = axes
                (x0, y0, x1, y1), (u0, v0, u1, v1) = (a.get_position().extents for a in (main, other))
                if side == "north":
                    self.assertGreaterEqual(v0, y1)
                    self.assertAlmostEqual(u0, x0)
                    self.assertAlmostEqual(u1, x1)
                elif side == "south":
                    self.assertLessEqual(v1, y0)
                    self.assertAlmostEqual(u0, x0)
                    self.assertAlmostEqual(u1, x1)
                elif side == "east":
                    self.assertGreaterEqual(u0, x1)
                    self.assertAlmostEqual(v0, y0)
                    self.assertAlmostEqual(v1, y1)
                else:
                    self.assertLessEqual(u1, x0)
                    self.assertAlmostEqual(v0, y0)
                    self.assertAlmostEqual(v1, y1)

    def test_pairs_and_all_four(self):
        cases = [(("north", "south"), 3), (("north", "east"), 3), (("south", "west"), 3), (("east", "west"), 3),
                 (("north", "south", "east", "west"), 5)]
        inner = dict(north=S(min=100), south=S(max=5), east=S(min=40), west=S(max=10))
        for sides, count in cases:
            with self.subTest(sides=sides):
                axes, _ = self.render({side: inner[side] for side in sides})
                self.assertEqual(len(axes), count)

    def test_the_corners_stay_empty(self):
        axes, _ = self.render({"north": S(min=100), "south": S(max=5), "east": S(min=40), "west": S(max=10)})
        main, north, east, south, west = axes
        # The sides are in the order of SPLIT_SIDES, after the main axes
        self.assertEqual([a.get_position().extents[3] > main.get_position().extents[3] for a in axes],
                         [False, True, False, False, False])
        boxes = [a.get_position() for a in axes]
        for index, first in enumerate(boxes):
            for second in boxes[index + 1:]:
                self.assertFalse(first.overlaps(second), "axes overlap each other")
        # Nothing is drawn in the corner between north and east
        corner_x, corner_y = east.get_position().extents[0] + 0.001, north.get_position().extents[1] + 0.001
        self.assertFalse(any(a.get_position().contains(corner_x, corner_y) for a in axes))

    def test_size_is_relative_to_the_main_axes(self):
        axes, _ = self.render({"north": S(min=100, size=0.5), "east": S(min=40, size=0.25)})
        main, north, east = axes
        self.assertAlmostEqual(north.get_position().height / main.get_position().height, 0.5, places=6)
        self.assertAlmostEqual(east.get_position().width / main.get_position().width, 0.25, places=6)

    def test_gap(self):
        axes, _ = self.render({"north": S(min=100, gap=0.2), "east": S(min=40, gap=0)})
        main, north, east = axes
        self.assertAlmostEqual((north.get_position().y0 - main.get_position().y1) / main.get_position().height, 0.2,
                               places=6)
        self.assertAlmostEqual(east.get_position().x0, main.get_position().x1)

    def test_the_figure_has_the_usual_size(self):
        plain, _ = self.render(None)
        split, _ = self.render({"north": S(min=100), "east": S(min=40)})
        self.assertEqual(tuple(plain[0].figure.get_size_inches()), tuple(split[0].figure.get_size_inches()))

    def test_modify_axes_is_called_once_with_every_axes(self):
        axes, figure = self.render({"north": S(min=100), "south": S(max=5)})
        self.assertEqual(len({id(a) for a in axes}), 3)
        # The figure has also the axes that holds the global y label
        self.assertEqual(len(figure.axes), 4)


class TestSharedAxes(Env):
    def test_north_and_south_share_x_and_not_y(self):
        axes, _ = self.render({"north": S(min=100), "south": S(max=5)})
        main, north, south = axes
        for other in (north, south):
            self.assertTrue(are_shared(axes, main, other, "x"))
            self.assertFalse(are_shared(axes, main, other, "y"))
        self.assertTrue(are_shared(axes, north, south, "x"))
        self.assertEqual(north.get_xlim(), main.get_xlim())
        self.assertEqual(south.get_xlim(), main.get_xlim())

    def test_east_and_west_share_y_and_not_x(self):
        axes, _ = self.render({"east": S(min=40), "west": S(max=10)})
        main, east, west = axes
        for other in (east, west):
            self.assertTrue(are_shared(axes, main, other, "y"))
            self.assertFalse(are_shared(axes, main, other, "x"))
        self.assertEqual(east.get_ylim(), main.get_ylim())
        self.assertEqual(west.get_ylim(), main.get_ylim())

    def test_the_free_axes_have_their_own_limits(self):
        axes, _ = self.render({"north": S(min=100, max=5000), "east": S(min=40, max=60)})
        main, north, east = axes
        self.assertEqual(north.get_ylim(), (100, 5000))
        self.assertEqual(east.get_xlim(), (40, 60))
        self.assertNotEqual(main.get_ylim(), north.get_ylim())
        self.assertNotEqual(main.get_xlim(), east.get_xlim())


class TestLimits(Env):
    def test_the_main_limit_defaults_to_the_inner_limit_of_the_split(self):
        for side, split, name, index in (("north", S(min=100), "y", 1), ("south", S(max=5), "y", 0),
                                         ("east", S(min=40), "x", 1), ("west", S(max=10), "x", 0)):
            with self.subTest(side=side):
                axes, _ = self.render({side: split})
                limits = getattr(axes[0], f"get_{name}lim")()
                inner = split.min if side in ("north", "east") else split.max
                self.assertEqual(limits[index], inner)

    def test_the_main_limit_does_not_get_the_margin_of_the_plot(self):
        axes, _ = self.render({"north": S(min=100)}, vertical_margin=0.1)
        self.assertEqual(axes[0].get_ylim()[1], 100)

    def test_the_other_limits_of_the_main_axes_are_the_usual_ones(self):
        plain, _ = self.render(None)
        axes, _ = self.render({"north": S(min=100)})
        self.assertEqual(axes[0].get_xlim(), plain[0].get_xlim())
        self.assertEqual(axes[0].get_ylim()[0], plain[0].get_ylim()[0])

    def test_the_outer_limit_defaults_to_the_end_of_the_data(self):
        axes, _ = self.render({"north": S(min=100), "east": S(min=40)})
        main, north, east = axes
        self.assertGreaterEqual(north.get_ylim()[1], 4000)
        self.assertLess(north.get_ylim()[1], 4400)
        self.assertGreaterEqual(east.get_xlim()[1], 49)
        self.assertLess(east.get_xlim()[1], 52)

    def test_the_south_outer_limit_defaults_to_the_start_of_the_data(self):
        axes, _ = self.render({"south": S(max=5), "west": S(max=10)})
        main, south, west = axes
        self.assertLessEqual(south.get_ylim()[0], 0)
        self.assertGreater(south.get_ylim()[0], -1)
        self.assertLessEqual(west.get_xlim()[0], 0)

    def test_a_main_limit_that_is_given_is_kept(self):
        # A hole between the main axes and the split is allowed
        axes, _ = self.render({"north": S(min=500)}, y_max=100)
        self.assertEqual(axes[0].get_ylim()[1], 100)
        self.assertEqual(axes[1].get_ylim()[0], 500)

    def test_the_inner_limit_can_be_the_given_main_limit(self):
        axes, _ = self.render({"north": S()}, y_max=100)
        self.assertEqual(axes[0].get_ylim()[1], 100)
        self.assertEqual(axes[1].get_ylim()[0], 100)

    def test_the_inner_limit_is_needed_if_the_main_limit_is_not_given(self):
        with self.assertRaisesRegex(Exception, "north split needs min"):
            self.render({"north": S()})
        with self.assertRaisesRegex(Exception, "west split needs max"):
            self.render({"west": S(min=0)})

    def test_overlapping_ranges_are_an_error(self):
        with self.assertRaisesRegex(Exception, "north split overlaps the main axes"):
            self.render({"north": S(min=100)}, y_max=150)
        with self.assertRaisesRegex(Exception, "south split overlaps the main axes"):
            self.render({"south": S(max=5)}, y_min=1)
        with self.assertRaisesRegex(Exception, "east split overlaps the main axes"):
            self.render({"east": S(min=40)}, x_max=45)
        with self.assertRaisesRegex(Exception, "west split overlaps the main axes"):
            self.render({"west": S(max=10)}, x_min=5)

    def test_a_split_without_room_is_an_error(self):
        with self.assertRaisesRegex(Exception, "north split is empty"):
            self.render({"north": S(min=100, max=100.0000001)} if False else {"north": S(min=5000)})
        with self.assertRaisesRegex(Exception, "main axes of a plot with splits"):
            self.render({"north": S(min=3), "south": S(max=5)})

    def test_scales_of_the_splits(self):
        axes, _ = self.render({"north": S(min=100, scale="log"), "east": S(min=40, scale="log")})
        main, north, east = axes
        self.assertEqual(main.get_yscale(), "linear")
        self.assertEqual(north.get_yscale(), "log")
        self.assertEqual(main.get_xscale(), "linear")
        self.assertEqual(north.get_xscale(), "linear")
        self.assertEqual(east.get_xscale(), "log")
        self.assertEqual(east.get_yscale(), "linear")

    def test_a_split_keeps_the_scale_of_the_main_axes_unless_it_has_its_own(self):
        axes, _ = self.render({"north": S(min=100), "south": S(max=5, scale="linear")}, semilog_y=True)
        main, north, south = axes
        self.assertEqual(main.get_yscale(), "log")
        self.assertEqual(north.get_yscale(), "log")
        self.assertEqual(south.get_yscale(), "linear")

    def test_logarithmic_splits_need_positive_limits(self):
        with self.assertRaisesRegex(Exception, "logarithmic scale"):
            self.render({"south": S(max=5, min=-1, scale="log")})
        with self.assertRaisesRegex(Exception, "logarithmic scale"):
            self.render({"west": S(max=0, scale="log")})

    def test_the_automatic_start_of_a_logarithmic_split_is_positive(self):
        axes, _ = self.render({"south": S(max=5)}, semilog_y=True)
        self.assertGreater(axes[1].get_ylim()[0], 0)

    def test_ticks_and_label_of_a_split(self):
        axes, _ = self.render({"north": S(min=100, ticks=[1000, 3000], tick_labels=["1k", "3k"], label="big"),
                               "east": S(min=40, ticks=[45])})
        main, north, east = axes
        self.assertEqual(list(north.get_yticks()), [1000, 3000])
        self.assertEqual(tick_labels(north, "y"), ["1k", "3k"])
        self.assertEqual(north.get_ylabel(), "big")
        self.assertEqual(list(east.get_xticks()), [45])
        self.assertEqual(main.get_ylabel(), "")


class TestTickLabelsAndMarks(Env):
    def test_only_the_bottom_axes_writes_the_x_tick_labels(self):
        axes, _ = self.render({"north": S(min=100), "south": S(max=5)})
        main, north, south = axes
        self.assertTrue(tick_labels(south, "x"))
        self.assertEqual(tick_labels(main, "x"), [])
        self.assertEqual(tick_labels(north, "x"), [])

    def test_without_a_south_split_the_main_axes_writes_the_x_tick_labels(self):
        axes, _ = self.render({"north": S(min=100)})
        self.assertTrue(tick_labels(axes[0], "x"))
        self.assertEqual(tick_labels(axes[1], "x"), [])

    def test_only_the_leftmost_axes_writes_the_y_tick_labels(self):
        axes, _ = self.render({"east": S(min=40), "west": S(max=10)})
        main, east, west = axes
        self.assertTrue(tick_labels(west, "y"))
        self.assertEqual(tick_labels(main, "y"), [])
        self.assertEqual(tick_labels(east, "y"), [])

    def test_without_a_west_split_the_main_axes_writes_the_y_tick_labels(self):
        axes, _ = self.render({"east": S(min=40)})
        self.assertTrue(tick_labels(axes[0], "y"))
        self.assertEqual(tick_labels(axes[1], "y"), [])

    def test_every_axes_writes_the_tick_labels_of_its_own_free_axis(self):
        axes, _ = self.render({"north": S(min=100), "east": S(min=40)})
        main, north, east = axes
        self.assertTrue(tick_labels(main, "y"))
        self.assertTrue(tick_labels(north, "y"))
        self.assertTrue(tick_labels(east, "x"))

    def test_the_tick_at_the_inner_limit_is_written_once(self):
        axes, _ = self.render({"east": S(min=40, gap=0)})
        main, east = axes
        self.assertIn(40.0, list(main.get_xticks()))
        self.assertIn("40", tick_labels(main, "x"))
        self.assertNotIn("40", tick_labels(east, "x"))

    def label_boxes(self, axes):
        """The window boxes of the tick labels that the axes list shows, once the figure is drawn."""
        canvas = matplotlib.backends.backend_agg.FigureCanvasAgg(axes[0].figure)
        canvas.draw()
        renderer = canvas.get_renderer()
        return [tick.label1.get_window_extent(renderer) for ax in axes for axis in (ax.xaxis, ax.yaxis)
                for tick in axis._update_ticks()  # pylint: disable=protected-access
                if tick.label1.get_text() and tick.label1.get_visible()]

    @staticmethod
    def break_marks(axes):
        """The artists that mark the breaks, in the figure."""
        return [artist for artist in axes[0].figure.artists if isinstance(artist, matplotlib.lines.Line2D)]

    def test_no_tick_labels_overlap_in_any_combination_of_sides(self):
        splits = {"north": S(min=100), "east": S(min=40), "south": S(max=5), "west": S(max=10)}
        for count in range(1, 5):
            for sides in itertools.combinations(splits, count):
                axes, _ = self.render({side: splits[side] for side in sides})
                boxes = self.label_boxes(axes)
                for i, first in enumerate(boxes):
                    for second in boxes[i + 1:]:
                        self.assertFalse(first.overlaps(second), (sides, first, second))

    def test_no_tick_label_reaches_the_box_of_another_axes(self):
        splits = {"north": S(min=100), "east": S(min=40), "south": S(max=5), "west": S(max=10)}
        for count in range(1, 5):
            for sides in itertools.combinations(splits, count):
                axes, _ = self.render({side: splits[side] for side in sides})
                for ax in axes:
                    boxes = self.label_boxes([ax])
                    for other in axes:
                        if other is not ax:
                            window = other.get_window_extent()
                            for box in boxes:
                                self.assertFalse(box.overlaps(window), (sides, box, window))

    def test_every_axes_is_a_whole_box_with_a_gap_between_boxes(self):
        axes, _ = self.render({"north": S(min=100), "south": S(max=5), "east": S(min=40), "west": S(max=10)})
        for ax in axes:
            self.assertTrue(all(spine.get_visible() for spine in ax.spines.values()))
            self.assertTrue(all(tick.tick1line.get_visible() or tick.tick2line.get_visible()
                                for tick in ax.xaxis.get_major_ticks()[:1] + ax.yaxis.get_major_ticks()[:1]))
        main = axes[0]
        for other in axes[1:]:
            self.assertFalse(main.get_window_extent().overlaps(other.get_window_extent()))
        main_box = main.get_position()
        north, east, south, west = axes[1:]
        self.assertGreater(north.get_position().y0, main_box.y1)
        self.assertGreater(main_box.y0, south.get_position().y1)
        self.assertGreater(east.get_position().x0, main_box.x1)
        self.assertGreater(main_box.x0, west.get_position().x1)

    def test_two_marks_in_the_middle_of_the_gap_of_each_split(self):
        splits = {"north": S(min=100), "east": S(min=40), "south": S(max=5), "west": S(max=10)}
        for count in range(1, 5):
            for sides in itertools.combinations(splits, count):
                axes, _ = self.render({side: splits[side] for side in sides})
                marks = self.break_marks(axes)
                self.assertEqual(len(marks), 2 * count, sides)
                windows = [ax.get_window_extent() for ax in axes]
                boxes = [mark.get_window_extent() for mark in marks]
                for box in boxes:   # not on any box: the gap is free
                    self.assertFalse(any(box.overlaps(window) for window in windows), (sides, box))
                # Two marks in each gap, centered on it
                main = axes[0]
                for side, ax in zip(sides_in_order(sides), axes[1:]):
                    first, second = main.get_position(), ax.get_position()
                    center = {"north": ((first.x0 + first.x1) / 2, (first.y1 + second.y0) / 2),
                              "south": ((first.x0 + first.x1) / 2, (first.y0 + second.y1) / 2),
                              "east": ((first.x1 + second.x0) / 2, (first.y0 + first.y1) / 2),
                              "west": ((first.x0 + second.x1) / 2, (first.y0 + first.y1) / 2)}[side]
                    here = [mark for mark in marks if abs(sum(mark.get_xdata()) / 2 - center[0]) < 0.03
                            and abs(sum(mark.get_ydata()) / 2 - center[1]) < 0.03]
                    self.assertEqual(len(here), 2, (sides, side))

    def test_the_marks_do_not_touch_the_tick_labels(self):
        axes, _ = self.render({"north": S(min=100), "east": S(min=40), "south": S(max=5), "west": S(max=10)})
        boxes = self.label_boxes(axes)
        for mark in self.break_marks(axes):
            for box in boxes:
                self.assertFalse(mark.get_window_extent().overlaps(box))

    def test_without_break_marks_there_are_none(self):
        axes, _ = self.render({"north": S(min=100, break_marks=False), "east": S(min=40, break_marks=False)})
        self.assertEqual(self.break_marks(axes), [])
        for ax in axes:
            self.assertTrue(all(spine.get_visible() for spine in ax.spines.values()))

    def test_without_a_gap_there_is_nothing_to_mark(self):
        axes, _ = self.render({"north": S(min=100, gap=0)})
        self.assertEqual(self.break_marks(axes), [])

    def test_the_marks_are_never_larger_than_the_gap(self):
        axes, _ = self.render({"north": S(min=100, gap=0.01)})
        gap = (axes[1].get_window_extent().y0 - axes[0].get_window_extent().y1)
        for mark in self.break_marks(axes):
            self.assertLessEqual(mark.get_window_extent().height, gap + 1e-6)

    def test_a_split_of_a_given_style_shows_the_grid(self):
        axes, _ = self.render({"north": S(min=100)}, show_grid=True)
        self.assertTrue(all(any(line.get_visible() for line in ax.xaxis.get_gridlines()) for ax in axes))
        self.assertTrue(all(any(line.get_visible() for line in ax.yaxis.get_gridlines()) for ax in axes))


class TestDataAndExtras(Env):
    def test_the_data_is_drawn_in_every_axes_and_cut_by_its_limits(self):
        axes, _ = self.render({"north": S(min=100), "east": S(min=40)})
        count = len(curve_groups()["a"][0].x_values)
        for ax in axes:
            lines = [line for line in ax.lines if len(line.get_xdata()) == count]
            self.assertEqual(len(lines), 2, "one line per group in each axes")
            for line in lines:
                self.assertTrue(line.get_clip_on())
        main, north, east = axes
        # The tail is in the data of the main axes but out of its limits, and is inside those of the split
        top = max(max(line.get_ydata()) for line in main.lines if len(line.get_xdata()) == count)
        self.assertGreater(top, main.get_ylim()[1])
        self.assertLessEqual(top, north.get_ylim()[1])

    def test_bars_are_drawn_in_every_axes(self):
        pds = {"a": [A.BarData(x_values=list(range(10)), y_values=[1, 2, 3, 4, 5, 6, 7, 8, 9, 100], label="a")]}
        axes, _ = self.render({"north": S(min=20)}, pds=pds)
        for ax in axes:
            self.assertEqual(len(ax.patches), 10)

    def test_the_colors_are_the_same_in_every_axes(self):
        axes, _ = self.render({"north": S(min=100), "east": S(min=40)})
        colors = [[matplotlib.colors.to_hex(line.get_color()) for line in ax.lines if len(line.get_xdata()) > 2]
                  for ax in axes]
        self.assertEqual(colors[0], colors[1])
        self.assertEqual(colors[0], colors[2])

    def test_lines_of_extra_are_drawn_in_every_axes(self):
        axes, _ = self.render({"north": S(min=100), "east": S(min=40)},
                              extra_plds=[A.HorizontalLine(500), A.VerticalLine(45)])
        for ax in axes:
            self.assertEqual(sum(1 for line in ax.lines if list(line.get_ydata()) == [500, 500]), 1)
            self.assertEqual(sum(1 for line in ax.lines if list(line.get_xdata()) == [45, 45]), 1)

    def test_text_and_arrows_are_drawn_where_their_position_is(self):
        axes, _ = self.render({"north": S(min=100), "east": S(min=40)},
                              extra_plds=[A.Text(10, 20, "main"), A.Text(10, 3000, "up"), A.Text(45, 20, "right"),
                                          A.Text(0.5, 0.5, "frac", coordinates="axes"),
                                          A.Arrow((10, 3000), (12, 3500))])
        main, north, east = axes
        texts = {ax: sorted(text.get_text() for text in ax.texts if text.get_text()) for ax in axes}
        self.assertEqual(texts[main], ["frac", "main"])
        self.assertEqual(texts[north], ["up"])
        self.assertEqual(texts[east], ["right"])
        self.assertEqual(len([child for child in north.texts if child.get_text() == ""]), 1)  # the arrow
        self.assertEqual(len([child for child in main.texts if child.get_text() == ""]), 0)

    def test_text_outside_every_axes_goes_to_the_main_axes(self):
        axes, _ = self.render({"north": S(min=100, max=200)}, extra_plds=[A.Text(10, 9000, "far")])
        self.assertEqual([t.get_text() for t in axes[0].texts], ["far"])

    def test_callouts_are_in_the_main_axes_only(self):
        axes, _ = self.render({"north": S(min=100)}, extra_plds=[A.Callout("max", text="top")])
        main, north = axes
        self.assertEqual([t.get_text() for t in main.texts], ["top"])
        self.assertEqual(list(north.texts), [])

    def test_custom_runs_for_every_axes(self):
        called = []
        self.render({"north": S(min=100), "south": S(max=5)}, extra_plds=[A.Custom(called.append)])
        self.assertEqual(len(called), 3)
        self.assertEqual(len({id(ax) for ax in called}), 3)


class TestLegendTitleAndLabels(Env):
    def test_the_legend_is_drawn_once(self):
        for splits in ({"north": S(min=100)}, {"east": S(min=40)}, {"north": S(min=100), "south": S(max=5)},
                       {"north": S(min=100), "south": S(max=5), "east": S(min=40), "west": S(max=10)}):
            for position in (None, "title", "upper left"):
                with self.subTest(sides=list(splits), position=position):
                    axes, _ = self.render(splits, legend_position=position)
                    legends = [ax.get_legend() for ax in axes if ax.get_legend() is not None]
                    self.assertEqual(len(legends), 1)
                    self.assertEqual([t.get_text() for t in legends[0].get_texts()], ["a", "b"])

    def test_a_legend_above_the_plot_is_above_the_topmost_axes(self):
        axes, _ = self.render({"north": S(min=100), "east": S(min=40)}, legend_position="title")
        main, north, east = axes
        self.assertIsNotNone(north.get_legend())
        self.assertIsNone(main.get_legend())
        legend_box = north.get_legend().get_window_extent()
        self.assertGreaterEqual(legend_box.y0, north.get_window_extent().y1 - 1)

    def test_an_inner_legend_is_in_the_main_axes(self):
        axes, _ = self.render({"north": S(min=100)}, legend_position="upper left")
        self.assertIsNotNone(axes[0].get_legend())

    def test_no_legend(self):
        pds = {name: [A.LineData(x_values=plds[0].x_values, y_values=plds[0].y_values)]
               for name, plds in curve_groups().items()}
        axes, _ = self.render({"north": S(min=100)}, pds=pds, show_legend=False)
        self.assertTrue(all(ax.get_legend() is None for ax in axes))

    def test_labeled_extra_elements_are_in_the_legend_once(self):
        axes, _ = self.render({"north": S(min=100), "east": S(min=40)}, legend_position="title",
                              extra_plds=[A.HorizontalLine(500, label="limit")])
        legends = [ax.get_legend() for ax in axes if ax.get_legend() is not None]
        self.assertEqual(len(legends), 1)
        self.assertEqual([t.get_text() for t in legends[0].get_texts()], ["a", "b", "limit"])

    def test_the_title_is_drawn_once_above_the_topmost_axes(self):
        for splits, top in (({"north": S(min=100)}, 1), ({"south": S(max=5)}, 0), ({"east": S(min=40)}, 0),
                            ({"north": S(min=100), "south": S(max=5)}, 1)):
            with self.subTest(sides=list(splits)):
                axes, _ = self.render(splits, plot_title="The title", legend_position="title")
                titled = [ax for ax in axes if ax.get_title()]
                self.assertEqual(titled, [axes[top]])
                self.assertEqual(titled[0].get_title(), "The title")

    def test_the_title_is_above_the_legend(self):
        axes, figure = self.render({"north": S(min=100)}, plot_title="The title", legend_position="title")
        title = axes[1].title.get_window_extent()
        legend = axes[1].get_legend().get_window_extent()
        self.assertGreater(title.y0 + 1, legend.y1 - 1)

    def test_the_x_label_is_under_the_bottom_axes_only(self):
        for splits, bottom in (({"north": S(min=100)}, 0), ({"north": S(min=100), "south": S(max=5)}, 2),
                               ({"east": S(min=40)}, 0)):
            with self.subTest(sides=list(splits)):
                axes, _ = self.render(splits)
                self.assertEqual([ax for ax in axes if ax.get_xlabel()], [axes[bottom]])
                self.assertEqual(axes[bottom].get_xlabel(), "x label")

    def test_the_y_label_is_written_once_for_all_the_axes(self):
        axes, figure = self.render({"north": S(min=100), "south": S(max=5)})
        self.assertEqual([ax.get_ylabel() for ax in axes], ["", "", ""])
        extra = [ax for ax in figure.axes if ax not in axes]
        self.assertEqual(len(extra), 1)
        self.assertEqual(extra[0].get_ylabel(), "y label")
        # It is at the left of the tick labels of all the axes
        label = extra[0].yaxis.label.get_window_extent()
        for ax in axes:
            for text in ax.yaxis.get_majorticklabels():
                if text.get_text():
                    self.assertLessEqual(label.x1, text.get_window_extent().x0 + 1)

    def test_the_x_label_with_side_splits_is_centered_under_all_of_them(self):
        axes, figure = self.render({"east": S(min=40), "west": S(max=10)})
        label = axes[0].xaxis.label.get_window_extent()
        extents = [ax.get_window_extent() for ax in axes]
        middle = (min(e.x0 for e in extents) + max(e.x1 for e in extents)) / 2
        self.assertAlmostEqual((label.x0 + label.x1) / 2, middle, delta=2)
        lowest_tick = min(t.get_window_extent().y0 for ax in axes for t in ax.xaxis.get_majorticklabels()
                          if t.get_text())
        self.assertLess(label.y1, lowest_tick + 1)


class TestGroups(Env):
    def test_a_single_group_is_one_axes_whatever_combine_groups_is(self):
        pds = {"a": curve_groups()["a"]}
        axes, _ = self.render({"north": S(min=100)}, pds=pds, combine_groups=False)
        self.assertEqual(len(axes), 2)

    def test_groups_in_their_own_subplots_are_not_supported_yet(self):
        with self.assertRaisesRegex(Exception, "not supported yet when each group has its own subplot"):
            self.render({"north": S(min=100)}, combine_groups=False)

    def test_the_other_kinds_of_data_are_not_supported(self):
        x = np.array([0.0, 1, 0, 1])
        xyz = {"a": [A.SurfaceData(x_values=x, y_values=np.array([0.0, 0, 1, 1]), z_values=x ** 2)]}
        with self.assertRaisesRegex(Exception, "not supported on plots of surfaces and contours"):
            self.render({"north": S(min=1)}, pds=xyz)
        matrix = {"a": [A.MatrixData(x_edges=[0, 1, 2], y_edges=[0, 1, 2], matrix_values=np.ones((2, 2)))]}
        with self.assertRaisesRegex(Exception, "not supported on plots of matrices, colormaps and tables"):
            self.render({"north": S(min=1)}, pds=matrix)

    def test_panels_are_not_supported_yet(self):
        pds = {"p1": {"a": curve_groups()["a"]}, "p2": {"a": curve_groups()["a"]}}
        with self.assertRaisesRegex(ValueError, "not supported yet on plots with panels"):
            draw.render_plds_by_panel(pds, os.path.join(self.tmp, "p.pdf"), enb.tables.ColumnProperties(name="v"),
                                      "x", "y", splits={"north": S(min=100)})

    def test_old_render_calls_without_splits_are_not_affected(self):
        axes, _ = self.render(None)
        self.assertEqual(len(axes), 1)
        self.assertIsNotNone(axes[0].get_legend())


class TestDeclaredPlots(Env):
    """The option of the plots of enb.Analysis and of the analyzers: it goes through the PlotConfig of the job."""

    def test_line(self):
        axes, jobs = self.declared(A.Line("x", "y", group_by="codec", splits={"north": S(min=300)}), tail_df())
        self.assertEqual(len(axes), 2)
        self.assertEqual(axes[0].get_ylim()[1], 300)
        self.assertEqual(axes[1].get_ylim()[0], 300)
        self.assertEqual(sum(ax.get_legend() is not None for ax in axes), 1)
        self.assertEqual(jobs[0].config.splits["north"].min, 300)

    def test_scatter_with_two_sides(self):
        axes, _ = self.declared(A.Scatter("x", "y", group_by="codec",
                                          splits={"north": S(min=300), "east": S(min=9, scale="log")}), tail_df())
        self.assertEqual(len(axes), 3)
        self.assertEqual(axes[2].get_xscale(), "log")

    def test_a_scatter_without_groups(self):
        axes, _ = self.declared(A.Scatter("x", "y", splits={"south": S(max=0)}), tail_df())
        self.assertEqual(len(axes), 2)
        self.assertEqual(axes[0].get_ylim()[0], 0)

    def test_histogram(self):
        axes, _ = self.declared(A.Histogram("size", group_by="codec", combine_groups=True, bins=40,
                                            splits={"north": S(min=0.05)}), tail_df())
        self.assertEqual(len(axes), 2)
        main, north = axes
        self.assertEqual(main.get_ylim()[1], 0.05)
        self.assertGreater(north.get_ylim()[1], 0.05)
        self.assertEqual(len(main.patches), len(north.patches))

    def test_histogram_east(self):
        axes, _ = self.declared(A.Histogram("size", group_by="codec", combine_groups=True,
                                            splits={"east": S(min=1000)}), tail_df())
        self.assertEqual(axes[0].get_xlim()[1], 1000)
        self.assertGreater(axes[1].get_xlim()[1], 5000)

    def test_a_histogram_without_groups(self):
        axes, _ = self.declared(A.Histogram("size", splits={"east": S(min=1000)}), tail_df())
        self.assertEqual(len(axes), 2)

    def test_cdf_and_horizontal_bars_and_boxplots(self):
        for spec in (A.CDF("size", group_by="codec", splits={"east": S(min=1000)}),
                     A.MeanBars("size", group_by="codec", splits={"east": S(min=150)}),
                     A.Boxplot("size", group_by="codec", splits={"east": S(min=1000)})):
            with self.subTest(spec=spec):
                axes, _ = self.declared(spec, tail_df())
                self.assertEqual(len(axes), 2)
                self.assertTrue(are_shared(axes, axes[0], axes[1], "y"))

    def test_the_main_limit_that_the_plot_chooses_is_replaced_by_the_split(self):
        # The analyzers choose the limits of the data: the main axes ends where the split starts
        axes, _ = self.declared(A.Line("x", "y", group_by="codec", splits={"north": S(min=300)}), tail_df())
        self.assertEqual(axes[0].get_ylim()[1], 300)

    def test_the_main_limit_that_the_user_gave_is_kept(self):
        axes, _ = self.declared(A.Line("x", "y", group_by="codec", y_max=200, splits={"north": S(min=300)}),
                                tail_df())
        self.assertEqual(axes[0].get_ylim()[1], 200)
        with self.assertRaises(Exception):
            self.declared(A.Line("x", "y", group_by="codec", y_max=400, splits={"north": S(min=300)}), tail_df())

    def test_the_outer_limit_of_a_split_is_the_one_that_the_plot_would_have(self):
        plain, _ = self.declared(A.Line("x", "y", group_by="codec"), tail_df())
        axes, _ = self.declared(A.Line("x", "y", group_by="codec", splits={"north": S(min=300)}), tail_df())
        self.assertEqual(axes[1].get_ylim()[1], plain[0].get_ylim()[1])

    def test_semilog_plots(self):
        axes, _ = self.declared(A.Line("x", "size", group_by="codec", semilog_y=True,
                                       splits={"north": S(min=1000, scale="linear")}), tail_df())
        self.assertEqual(axes[0].get_yscale(), "log")
        self.assertEqual(axes[1].get_yscale(), "linear")

    def test_the_job_keeps_the_splits_and_stays_picklable(self):
        analysis = enb.Analysis(df=tail_df())
        spec = A.Line("x", "y", group_by="codec", splits={"north": S(min=300, scale="log")})
        analysis.plot(spec)
        analyzer, request = analysis._plan(spec, spec.target_columns[0], "stem", analysis.df, None)
        analyzer._queue.remove(request)
        analyzer._normalize_request(request)
        _, jobs = analyzer._reduce_request(request)
        restored = A.PlotJob.from_bytes(jobs[0].to_bytes())
        self.assertEqual(restored.config.splits, {"north": S(min=300, scale="log")})
        self.assertTrue(restored.render().ok)
        self.assertTrue(os.path.exists(os.path.join(options.plot_dir, "stem.png")))

    def test_plan_and_get_df_of_an_analyzer(self):
        df = pd.DataFrame(dict(x=np.arange(30.0), y=np.arange(30.0) ** 3, codec=["a", "b"] * 15))
        properties = {c: enb.tables.ColumnProperties(c, label=c) for c in df.columns}
        analyzer = A.TwoNumericAnalyzer()
        analyzer.get_df(df, target_columns=[("x", "y")], group_by="codec", column_to_properties=properties,
                        selected_render_modes=["line"], splits={"north": S(min=5000)})
        pngs = [name for name in os.listdir(options.plot_dir) if name.endswith(".png")]
        self.assertEqual(len(pngs), 1)
        analyzer = A.TwoNumericAnalyzer()
        request = analyzer.plan(df, target_columns=[("x", "y")], group_by="codec", column_to_properties=properties,
                                selected_render_modes=["line"], plot_config=A.PlotConfig(splits={"east": S(min=20)}))
        analyzer._queue.remove(request)
        analyzer._normalize_request(request)
        _, jobs = analyzer._reduce_request(request)
        self.assertEqual(list(jobs[0].config.splits), ["east"])


class TestErrors(Env):
    def test_kinds_of_plots_that_cannot_be_split(self):
        df = tail_df()
        df["z"] = df.x * df.y
        splits = {"north": S(min=1)}
        specs = [A.Colormap("x", "y", "z", splits=splits), A.Surface("x", "y", "z", splits=splits),
                 A.Contour("x", "y", "z", splits=splits), A.JointTable("codec", "codec", "x", splits=splits),
                 A.Histogram("size", style="heatmap", splits=splits)]
        for spec in specs:
            with self.subTest(spec=type(spec).__name__):
                analysis = enb.Analysis(df=df)
                with self.assertRaisesRegex(Exception, "splits are not supported"):
                    analysis.plot(spec)
                    analysis.run()

    def test_the_error_names_the_plot(self):
        analysis = enb.Analysis(df=tail_df())
        with self.assertRaisesRegex(Exception, "Colormap: splits are not supported on this kind of plot"):
            analysis.plot(A.Colormap("x", "y", "size", splits={"north": S(min=1)}))
            analysis.run()

    def test_facets(self):
        analysis = enb.Analysis(df=tail_df().assign(group=lambda d: d.codec + "1"))
        with self.assertRaisesRegex(Exception, "Line: splits are not supported yet on plots with facet_by"):
            analysis.plot(A.Line("x", "y", group_by="codec", facet_by="group", splits={"north": S(min=1)}))
            analysis.run()

    def test_facets_of_an_analyzer(self):
        df = tail_df().assign(group=lambda d: d.codec + "1")
        analyzer = A.TwoNumericAnalyzer()
        properties = {c: enb.tables.ColumnProperties(c, label=c) for c in df.columns}
        with self.assertRaisesRegex(ValueError, "splits are not supported yet on plots with panels"):
            analyzer.get_df(df, target_columns=[("x", "y")], group_by="codec", column_to_properties=properties,
                            selected_render_modes=["line"], facet_by="group", splits={"north": S(min=1)})

    def test_groups_in_their_own_subplots(self):
        analysis = enb.Analysis(df=tail_df())
        with self.assertRaisesRegex(Exception, "each group has its own subplot"):
            analysis.plot(A.Histogram("size", group_by="codec", splits={"east": S(min=1000)}))
            analysis.run()
        with self.assertRaisesRegex(Exception, "each group has its own subplot"):
            analysis = enb.Analysis(df=tail_df())
            analysis.plot(A.Line("x", "y", group_by="codec", combine_groups=False, splits={"north": S(min=1)}))
            analysis.run()

    def test_cells_of_a_grid(self):
        analysis = enb.Analysis(df=tail_df())
        with self.assertRaisesRegex(Exception, "splits are not supported yet in the cells of a Grid"):
            analysis.plot(A.Grid([[A.Line("x", "y", splits={"north": S(min=1)}), A.Line("x", "y")]]))
            analysis.run()

    def test_a_job_of_a_grid_with_splits(self):
        layout = _grid.GridLayout(cells=[])
        job = A.PlotJob(output_path=os.path.join(self.tmp, "g.pdf"), pds_by_group_name={}, column_properties=None,
                        global_x_label="", global_y_label="", config=A.PlotConfig(splits={"north": S(min=1)}),
                        grid=layout)
        result = job.render()
        self.assertFalse(result.ok)
        self.assertIn("splits are not supported yet in the cells of a Grid", result.error)

    def test_invalid_splits(self):
        analysis = enb.Analysis(df=tail_df())
        with self.assertRaisesRegex(Exception, "Did you mean 'north'"):
            analysis.plot(A.Line("x", "y", splits={"nroth": S(min=1)}))
            analysis.run()
        analysis = enb.Analysis(df=tail_df())
        with self.assertRaisesRegex(Exception, "splits must be a dict"):
            analysis.plot(A.Line("x", "y", splits=S(min=1)))
            analysis.run()

    def test_contradictory_limits_of_a_plot(self):
        analysis = enb.Analysis(df=tail_df())
        with self.assertRaisesRegex(Exception, "overlaps the main axes"):
            analysis.plot(A.Line("x", "y", y_max=500, splits={"north": S(min=300)}))
            analysis.run()

    def test_direct_analyzers_that_cannot_be_split(self):
        df = tail_df().assign(z=lambda d: d.x * d.y)
        properties = {c: enb.tables.ColumnProperties(c, label=c) for c in df.columns}
        for analyzer, columns in ((A.ScalarNumeric2DAnalyzer(), [("x", "y", "z")]),
                                  (A.ScalarNumeric3DAnalyzer(), [("x", "y", "z")]),
                                  (A.ScalarNumericJointAnalyzer(), [("codec", "codec", "x")])):
            with self.subTest(analyzer=type(analyzer).__name__):
                with self.assertRaisesRegex(ValueError, "does not support splits"):
                    analyzer.get_df(df, target_columns=columns, column_to_properties=properties,
                                    splits={"north": S(min=1)})


if __name__ == "__main__":
    unittest.main()
