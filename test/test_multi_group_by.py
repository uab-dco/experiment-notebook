#!/usr/bin/env python3
"""Tests of `group_by` with several columns: readable labels (no tuple texts), layout of the groups by kind of plot
(clusters of rows, colors by level, markers, legends, panels) and `group_layout="flat"`. The figures are drawn in
this process and inspected through the matplotlib axes.
Run with `cd test && python -m unittest test_multi_group_by`.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/08"

import glob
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

options.cpu_limit = 4
A = enb.analysis

CODECS = ["BZIP2 level 5", "LZMA level 1", "LZMA level 9"]
TYPES = ["u8be", "u16le", "s16be"]
GROUP_BY = ["task_label", "type_name"]


def make_df():
    rng = np.random.default_rng(5)
    rows = []
    for codec in CODECS:
        for type_name, base in zip(TYPES, (5.8, 15.5, 9.0)):
            for _ in range(12):
                rows.append(dict(task_label=codec, type_name=type_name, bpppc=base + rng.normal() * 0.4,
                                 size=(5e4 if type_name == "u8be" else 1e5) * (1 + rng.uniform(-0.3, 0.3))))
    return pd.DataFrame(rows)


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_multi_group_by_")
        self.saved = (options.plot_dir, options.analysis_dir, os.getcwd())
        options.plot_dir = os.path.join(self.tmp, "plots")
        options.analysis_dir = os.path.join(self.tmp, "analysis")
        self.df = make_df()

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self.saved[:2]
        os.chdir(self.saved[2])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def draw(self, analyzer, **kwargs):
        """Draw the figures here: (summary, jobs, axes collected by `modify`)."""
        axes = []
        request = analyzer.plan(full_df=self.df, style_list=["ieee"], **kwargs)
        analyzer._queue.remove(request)
        analyzer._normalize_request(request)
        summary, jobs = analyzer._reduce_request(request)
        for job in jobs:
            job.config.modify_axes = axes.append
            result = job.render()
            self.assertTrue(result.ok, result.traceback)
        return summary, jobs, axes

    def boxplot(self, mode="boxplot", **kwargs):
        analyzer = A.ScalarNumericAnalyzer()
        analyzer.show_global = False
        return self.draw(analyzer, target_columns=["bpppc"], group_by=GROUP_BY, selected_render_modes=[mode],
                         **kwargs)

    def scatter(self, mode="scatter", **kwargs):
        analyzer = A.TwoNumericAnalyzer()
        analyzer.show_individual_samples = False
        return self.draw(analyzer, target_columns=[("size", "bpppc")], group_by=GROUP_BY,
                         selected_render_modes=[mode], **kwargs)


def cluster_texts(axis):
    return [(text.get_text(), text.get_position()[1]) for text in axis.texts]


class TestRowPlots(Env):
    def test_rows_are_clustered_by_the_first_level_with_a_gap(self):
        _, jobs, axes = self.boxplot()
        axis = axes[0]
        ticks = list(axis.get_yticks())
        self.assertEqual(9, len(ticks))
        # rows of a cluster are one apart, clusters are further apart
        self.assertEqual([1.0, 1.0, 1.6, 1.0, 1.0, 1.6, 1.0, 1.0], list(np.round(np.diff(ticks), 6)))
        # Rows: only the other levels (natural order, the first at the top: the ticks go from the bottom)
        labels = [t.get_text() for t in axis.get_yticklabels()]
        self.assertEqual(["u16le (12)", "u8be (12)", "s16be (12)"] * 3, labels)
        # The first level once per cluster, centered on its rows
        clusters = dict(cluster_texts(axis))
        self.assertEqual(3, len(cluster_texts(axis)))
        self.assertEqual({"LZMA level 9": ticks[1], "LZMA level 1": ticks[4], "BZIP2 level 5": ticks[7]},
                         {name: round(y, 6) for name, y in clusters.items()})
        self.assertEqual((-0.5, ticks[-1] + 0.5), tuple(axis.get_ylim()))

    def test_colors_follow_the_second_level_in_every_cluster_and_one_legend(self):
        _, jobs, axes = self.boxplot()
        colors = jobs[0].color_by_group_name
        for type_name in TYPES:
            self.assertEqual(1, len({colors[f"{codec}, {type_name}"] for codec in CODECS}))
        self.assertEqual(3, len({colors[f"{CODECS[0]}, {t}"] for t in TYPES}))
        legend = axes[0].get_legend()
        self.assertEqual(sorted(TYPES), sorted(t.get_text() for t in legend.get_texts()))
        self.assertEqual("Type name", legend.get_title().get_text())

    def test_bars_use_the_same_layout(self):
        _, jobs, axes = self.boxplot(mode="hbar")
        steps = np.round(np.diff(list(axes[0].get_yticks())), 6)
        self.assertEqual([1.0, 1.0, 1.6, 1.0, 1.0, 1.6, 1.0, 1.0], list(steps))
        self.assertEqual(3, len(cluster_texts(axes[0])))
        self.assertGreater(jobs[0].config.fig_height, 0.5 + 0.5 * 9)

    def test_flat_layout_has_the_old_positions_and_clean_labels(self):
        _, jobs, axes = self.boxplot(group_layout="flat")
        axis = axes[0]
        self.assertEqual(list(range(9)), list(axis.get_yticks()))
        labels = [t.get_text() for t in axis.get_yticklabels()]
        self.assertEqual(9, len(labels))
        self.assertEqual("BZIP2 level 5, s16be (12)", labels[-1])
        self.assertEqual("LZMA level 9, u8be (12)", labels[0])
        self.assertTrue(all("'" not in label for label in labels), labels)
        self.assertEqual([], cluster_texts(axis))
        self.assertIsNone(jobs[0].color_by_group_name)
        self.assertIsNone(axis.get_legend())

    def test_the_separator_is_configurable(self):
        _, _, axes = self.boxplot(group_layout="flat", group_label_separator=" / ")
        labels = [t.get_text() for t in axes[0].get_yticklabels()]
        self.assertIn("BZIP2 level 5 / u8be (12)", labels)

    def test_group_name_order_accepts_tuples_and_labels(self):
        order = [("LZMA level 9", "u8be"), "LZMA level 1, u8be", "('BZIP2 level 5', 'u8be')"]
        _, _, axes = self.boxplot(group_layout="flat", group_name_order=order)
        self.assertEqual(["BZIP2 level 5, u8be (12)", "LZMA level 1, u8be (12)", "LZMA level 9, u8be (12)"],
                         [t.get_text() for t in axes[0].get_yticklabels()])


class TestBaseline(Env):
    def summary(self, reference, **kwargs):
        analyzer = A.ScalarNumericAnalyzer()
        analyzer.show_global = False
        return self.draw(analyzer, target_columns=["bpppc"], group_by=GROUP_BY, selected_render_modes=["boxplot"],
                         reference_group=reference, **kwargs)

    def test_the_baseline_can_be_a_tuple_a_list_a_label_or_the_text_of_the_tuple(self):
        results = []
        for reference in (("LZMA level 1", "u8be"), ["LZMA level 1", "u8be"], "LZMA level 1, u8be",
                          "('LZMA level 1', 'u8be')"):
            summary, _, axes = self.summary(reference)
            results.append(summary["bpppc_avg"].round(9).tolist())
            self.assertIn("difference vs. LZMA level 1, u8be", axes[0].get_xlabel())
        self.assertTrue(all(r == results[0] for r in results))
        # The baseline is at zero
        baseline = self.summary(("LZMA level 1", "u8be"))[0]
        self.assertAlmostEqual(0.0, baseline.set_index("group_label").loc["('LZMA level 1', 'u8be')", "bpppc_avg"],
                               places=9)

    def test_the_baseline_with_the_flat_layout_and_with_a_scatter(self):
        _, _, axes = self.summary("LZMA level 9, u16le", group_layout="flat")
        self.assertEqual(9, len(axes[0].get_yticks()))
        _, _, axes = self.scatter(reference_group=("LZMA level 9", "u16le"))
        self.assertIn("LZMA level 9, u16le", axes[0].get_ylabel() + axes[0].get_xlabel())

    def test_an_unknown_baseline_still_lists_the_groups(self):
        with self.assertRaisesRegex(ValueError, "Cannot find"):
            self.summary("nothing, at all")


class TestPlotsOfGroupsTogether(Env):
    def test_scatter_colors_by_the_first_level_and_markers_by_the_second(self):
        _, jobs, axes = self.scatter()
        axis = axes[0]
        colors = jobs[0].color_by_group_name
        markers = jobs[0].marker_by_group_name
        for codec in CODECS:
            self.assertEqual(1, len({colors[f"{codec}, {t}"] for t in TYPES}))
        for type_name in TYPES:
            self.assertEqual(1, len({markers[f"{c}, {type_name}"] for c in CODECS}))
        self.assertEqual(3, len(set(colors.values())))
        self.assertEqual(3, len(set(markers.values())))
        legends = [child for child in axis.get_children() if isinstance(child, matplotlib.legend.Legend)]
        self.assertEqual(2, len(legends))
        texts = sorted([sorted(t.get_text() for t in legend.get_texts()) for legend in legends])
        self.assertEqual(sorted([sorted(CODECS), sorted(TYPES)]), texts)
        self.assertEqual({"Task label", "Type name"}, {legend.get_title().get_text() for legend in legends})
        self.assertFalse(any("'" in t.get_text() for legend in legends for t in legend.get_texts()))

    def test_line_uses_the_same_rule(self):
        _, jobs, axes = self.scatter(mode="line")
        self.assertEqual(3, len(set(jobs[0].marker_by_group_name.values())))
        self.assertEqual(2, len([c for c in axes[0].get_children() if isinstance(c, matplotlib.legend.Legend)]))

    def test_flat_layout_has_a_legend_with_readable_entries(self):
        _, jobs, axes = self.scatter(group_layout="flat")
        legend = axes[0].get_legend()
        self.assertEqual(9, len(legend.get_texts()))
        self.assertIn("LZMA level 9, u16le", [t.get_text() for t in legend.get_texts()])
        self.assertIsNone(jobs[0].marker_by_group_name)

    def test_histograms_become_panels_of_the_second_level(self):
        analyzer = A.ScalarNumericAnalyzer()
        analyzer.show_global = False
        summary, jobs, axes = self.draw(analyzer, target_columns=["bpppc"], group_by=GROUP_BY,
                                        selected_render_modes=["histogram"])
        self.assertEqual(3, len(axes))
        self.assertEqual(["(a) type_name = s16be", "(b) type_name = u8be", "(c) type_name = u16le"],
                         [axis.get_title() for axis in axes])
        self.assertEqual(CODECS, [t.get_text() for t in axes[0].figure.legends[0].get_texts()])
        self.assertTrue(jobs[0].output_path.endswith("groupby__task_label-facetby__type_name.pdf"))
        # With the flat layout, or mixed with other plots, they are rows with readable labels
        _, jobs, axes = self.draw(A.ScalarNumericAnalyzer(), target_columns=["bpppc"], group_by=GROUP_BY,
                                  selected_render_modes=["histogram"], group_layout="flat", show_global=False)
        self.assertEqual(9, len(axes))
        self.assertIn("BZIP2 level 5, u8be (12)", [axis.get_ylabel() for axis in axes])


class TestCompatibility(Env):
    def test_one_column_is_unchanged(self):
        for group_by in ("task_label", ["task_label"]):
            analyzer = A.ScalarNumericAnalyzer()
            analyzer.show_global = False
            _, jobs, axes = self.draw(analyzer, target_columns=["bpppc"], group_by=group_by,
                                      selected_render_modes=["boxplot"])
            self.assertEqual(list(range(3)), list(axes[0].get_yticks()))
            self.assertIsNone(jobs[0].row_clusters)
            self.assertIsNone(jobs[0].grouped_legend)
            self.assertIsNone(jobs[0].marker_by_group_name)
        _, _, axes = self.draw(A.TwoNumericAnalyzer(), target_columns=[("size", "bpppc")], group_by="task_label",
                               selected_render_modes=["scatter"])
        self.assertEqual(CODECS, [t.get_text() for t in axes[0].get_legend().get_texts()])

    def test_file_names_do_not_change(self):
        analyzer = A.ScalarNumericAnalyzer()
        _, jobs, _ = self.draw(analyzer, target_columns=["bpppc"], group_by=GROUP_BY,
                               selected_render_modes=["boxplot"])
        self.assertEqual("ScalarNumericAnalyzer-bpppc-boxplot-groupby__task_label__type_name.pdf",
                         os.path.basename(jobs[0].output_path))

    def test_the_analysis_tables_keep_the_names_of_the_groups(self):
        analyzer = A.ScalarNumericAnalyzer()
        summary, _, _ = self.draw(analyzer, target_columns=["bpppc"], group_by=GROUP_BY,
                                  selected_render_modes=["boxplot"])
        self.assertIn("('BZIP2 level 5', 'u8be')", list(summary["group_label"]))

    def test_the_options_are_validated(self):
        with self.assertRaisesRegex(ValueError, "group_layout"):
            self.boxplot(group_layout="circular")

    def test_the_batch_api_draws_the_figures(self):
        analyzer = A.ScalarNumericAnalyzer()
        analyzer.show_global = False
        for mode in ("boxplot", "hbar"):
            analyzer.plan(full_df=self.df, target_columns=["bpppc"], group_by=GROUP_BY, selected_render_modes=[mode])
        analyzer.render()
        self.assertEqual(2, len(glob.glob(os.path.join(options.plot_dir, "*.pdf"))))

    def test_the_declarative_specs_accept_the_options(self):
        analysis = enb.Analysis(df=self.df, style="ieee")
        analysis.plot(enb.analysis.Boxplot("bpppc", group_by=GROUP_BY, fig_width=3.5))
        analysis.plot(enb.analysis.Scatter("size", "bpppc", group_by=GROUP_BY, group_layout="flat",
                                  group_label_separator=" | "))
        analysis.run()
        self.assertEqual(2, len(glob.glob(os.path.join(options.plot_dir, "*.png"))))


if __name__ == '__main__':
    unittest.main()
