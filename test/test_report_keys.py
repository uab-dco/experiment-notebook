#!/usr/bin/env python3
"""Tests of the keys that choose the plots of a report (enb._report_keys)."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/19"

import os
import tempfile
import unittest

from test_all import options  # pylint: disable=unused-import

from enb import _report_keys as keys


def plot(stage, number, name=None, analyzer="Scatter", columns="bpp vs ratio", group_by=None, figures=(), tables=()):
    return dict(title=name or "t", name=name, analyzer=analyzer, columns=columns, group_by=group_by, stage=stage,
                stage_number=number, figures=[dict(title="f", pdf=p) for p in figures],
                tables=[dict(title="t", tex=p) for p in tables])


class TestKeys(unittest.TestCase):
    def plots(self):
        plots = [plot("performance", "2", "ratio_vs_time"), plot("performance", "2", "Ratio by codec", "Histogram", "ratio",
                                                                  "codec"),
                 plot("performance", "2"), plot("performance", "2"), plot("tune", "1", "ratio_vs_time")]
        keys.assign_keys(plots)
        return plots

    def test_the_stage_comes_from_the_name_of_the_script(self):
        self.assertEqual(("2", "performance"), keys.stage_of_script("s2_performance.py"))
        self.assertEqual(("4.10", "x_y"), keys.stage_of_script("/a/b/stage4.10_x_y.py"))
        self.assertEqual(("", "other"), keys.stage_of_script("other.py"))

    def test_the_key_is_the_stage_and_the_name_or_the_analyzer_and_columns(self):
        found = [p["key"] for p in self.plots()]
        self.assertEqual(["performance:ratio_vs_time", "performance:ratio_by_codec",
                          "performance:scatter_bpp_vs_ratio", "performance:scatter_bpp_vs_ratio_2",
                          "tune:ratio_vs_time"], found)

    def test_plots_without_stage_are_in_files(self):
        found = [dict(title="a", figures=[], tables=[])]
        keys.assign_keys(found)
        self.assertEqual("files:a", found[0]["key"])

    def test_references_are_parsed(self):
        ref = keys.parse_reference("perf:ratio[group=codec, columns=bpp]@table")
        self.assertEqual(("perf", "ratio", {"group": "codec", "columns": "bpp"}, "table"),
                         (ref.stage, ref.name, ref.filters, ref.kind))
        self.assertIsNone(keys.parse_reference("ratio").stage)
        for bad in ("", ":x", "a[b]", "a@pdf", "a:b:c"):
            with self.assertRaises(keys.ReferenceError, msg=bad):
                keys.parse_reference(bad)

    def test_an_exact_name_a_unique_prefix_and_the_stage_prefix_choose_a_plot(self):
        plots = self.plots()
        for text in ("performance:ratio_vs_time", "perf:ratio_vs", "2:ratio_vs_time", "s2:ratio_vs_time",
                     "performance:ratio_vs_time@table"):
            self.assertEqual(["performance:ratio_vs_time"], [p["key"] for p in keys.resolve(text, plots)], text)
        self.assertEqual(["tune:ratio_vs_time"], [p["key"] for p in keys.resolve("tune:ratio", plots)])

    def test_an_ambiguous_prefix_lists_the_candidates_and_a_glob_takes_all(self):
        plots = self.plots()
        with self.assertRaises(keys.ReferenceError) as caught:
            keys.resolve("ratio", plots)
        self.assertIn("performance:ratio_vs_time", str(caught.exception))
        self.assertIn("tune:ratio_vs_time", str(caught.exception))
        self.assertEqual(4, len(keys.resolve("perf:*", plots)))
        self.assertEqual(2, len(keys.resolve("*:ratio_vs_time", plots)))

    def test_the_exact_name_wins_over_longer_names(self):
        plots = [plot("a", "1", "ratio"), plot("a", "1", "ratio_by_codec")]
        keys.assign_keys(plots)
        self.assertEqual(["a:ratio"], [p["key"] for p in keys.resolve("a:ratio", plots)])

    def test_filters_and_a_missing_plot(self):
        plots = self.plots()
        self.assertEqual(["performance:ratio_by_codec"],
                         [p["key"] for p in keys.resolve("perf:*[group=codec]", plots)])
        with self.assertRaises(keys.ReferenceError) as caught:
            keys.resolve("perf:nothing", plots)
        self.assertIn("available", str(caught.exception))

    def test_files_and_listing(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf, tex = os.path.join(tmp, "a.pdf"), os.path.join(tmp, "a.tex")
            open(pdf, "w").close()
            plots = [plot("s", "1", "one", figures=[pdf, pdf + "x"], tables=[tex])]
            keys.assign_keys(plots)
            self.assertEqual([pdf], keys.files_of(plots[0]))
            self.assertEqual([], keys.files_of(plots[0], "table"))
            line, = keys.listing_lines(plots)
            self.assertTrue(line.startswith("s:one"))
            self.assertIn("[1/2 figures, 0/1 tables]", line)
            self.assertEqual([line], keys.listing_lines(plots, "s:*"))


class TestVariantsAndTypes(unittest.TestCase):
    """Picking among plots of the same data by type, and one figure of a plot that draws several."""

    def plots(self):
        several = plot("perf", "2", "speeds", "Scatter", "bpp vs time, bpp vs ratio")
        several["plot_type"] = "Scatter"
        several["figures"] = [dict(title="a", pdf="/x/a.pdf", id="bpp_vs_time"), dict(title="b", pdf="/x/b.pdf", id="bpp_vs_ratio")]
        scatter, line = plot("perf", "2", None, "Scatter", "bpp vs ratio"), plot("perf", "2", None, "Line", "bpp vs ratio")
        scatter["plot_type"], line["plot_type"] = "Scatter", "Line"
        plots = [several, scatter, line]
        keys.assign_keys(plots)
        return plots

    def test_the_type_of_the_plot_filters(self):
        plots = self.plots()
        self.assertEqual(["perf:scatter_bpp_vs_ratio"], [p["key"] for p in keys.resolve("perf:*bpp_vs_ratio[type=scatter]", plots)])
        self.assertEqual(["perf:line_bpp_vs_ratio"], [p["key"] for p in keys.resolve("*bpp_vs_ratio[type=line]", plots)])
        with self.assertRaises(keys.ReferenceError):
            keys.resolve("perf:bpp_vs_ratio", plots)  # both draw it: the error lists them

    def test_the_name_of_the_file_of_a_plot_chooses_it_when_no_key_matches(self):
        """The file of a plot without name is `<kind>_<y>_vs_<x>` and its key `<kind>_<x>_vs_<y>`: both are understood."""
        plots = [dict(title="Ratio vs bpp", plot_type="Scatter", analyzer="TwoNumericAnalyzer", columns="bpp vs ratio",
                      stage="perf", figures=[dict(title="t", pdf="/x/output/s1_perf/scatter_ratio_vs_bpp.pdf")], tables=[]),
                 dict(title="Time", name="time", plot_type="Histogram", analyzer="ScalarNumericAnalyzer", columns="time",
                      stage="perf", figures=[dict(title="t", pdf="/x/output/s1_perf/time.pdf")], tables=[])]
        keys.assign_keys(plots)
        self.assertEqual("perf:scatter_bpp_vs_ratio", plots[0]["key"])
        for reference in ("perf:scatter_bpp_vs_ratio", "perf:scatter_ratio_vs_bpp", "scatter_ratio", "perf:scatter_ratio*"):
            self.assertEqual([plots[0]], keys.resolve(reference, plots), reference)
        with self.assertRaises(keys.ReferenceError):
            keys.resolve("perf:scatter_time_vs_bpp", plots)

    def test_plots_told_apart_only_by_their_order_are_marked(self):
        plots = [dict(title="A", plot_type="Scatter", columns="a vs b", stage="perf", figures=[], tables=[]) for _ in range(2)]
        plots.append(dict(title="C", name="c", plot_type="Scatter", columns="a vs b", stage="perf", figures=[], tables=[]))
        keys.assign_keys(plots)
        self.assertEqual(["perf:scatter_a_vs_b", "perf:scatter_a_vs_b_2", "perf:c"], [p["key"] for p in plots])
        self.assertEqual([True, True, False], [bool(p.get("by_position")) for p in plots])
        lines = keys.listing_lines(plots)
        self.assertIn("give it a name=", lines[0])
        self.assertNotIn("give it a name=", lines[2])
        del plots[0]  # the script changed: the key of the plot that is left is its own again
        keys.assign_keys(plots)
        self.assertEqual([False, False], [bool(p.get("by_position")) for p in plots])

    def test_a_variant_is_parsed(self):
        ref = keys.parse_reference("perf:speeds/bpp_vs_time@table")
        self.assertEqual(("speeds", "bpp_vs_time", "table"), (ref.name, ref.variant, ref.kind))
        self.assertIsNone(keys.parse_reference("perf:speeds").variant)
        for bad in ("perf:speeds/", "perf:/x", "perf:a/b/c"):
            with self.assertRaises(keys.ReferenceError, msg=bad):
                keys.parse_reference(bad)

    def test_a_variant_picks_one_figure_by_name_prefix_or_position(self):
        plot_ = self.plots()[0]
        figures = plot_["figures"]
        self.assertEqual([figures[1]], keys.select_variant(plot_, figures, "bpp_vs_ratio"))
        self.assertEqual([figures[0]], keys.select_variant(plot_, figures, "bpp_vs_t"))
        self.assertEqual([figures[1]], keys.select_variant(plot_, figures, "2"))
        self.assertEqual(figures, keys.select_variant(plot_, figures, None))
        for bad in ("bpp", "nothing", "3"):  # ambiguous prefix, unknown, out of range
            with self.assertRaises(keys.ReferenceError, msg=bad):
                keys.select_variant(plot_, figures, bad)

    def test_a_plot_with_one_figure_has_no_variants(self):
        single = self.plots()[1]
        with self.assertRaises(keys.ReferenceError):
            keys.select_variant(single, single["figures"], "ratio")
        self.assertEqual([], keys.variants_of(single))
        self.assertEqual(["bpp_vs_time", "bpp_vs_ratio"], keys.variants_of(self.plots()[0]))

    def test_the_listing_shows_the_types_and_the_variants(self):
        lines = keys.listing_lines(self.plots())
        self.assertIn("variants: bpp_vs_time, bpp_vs_ratio", lines[0])
        self.assertIn("Line", lines[2])


class TestDisplayTitles(unittest.TestCase):
    """The default title of a plot is made for people: no Python code, the labels of its columns."""

    def test_titles_are_made_of_the_labels_of_the_columns_and_the_grouping(self):
        import enb.analysis as A
        cases = [(A.Scatter("size", "half"), "Half vs size"),
                 (A.Scatter("size", "half", group_by="kind"), "Half vs size, by kind"),
                 (A.Histogram("psnr_db"), "PSNR dB"),
                 (A.Boxplot("psnr_db", group_by="task_label"), "PSNR dB, by task"),
                 (A.Line("factor", "psnr_db", group_by=["cohort", "codec"]), "PSNR dB vs factor, by cohort and codec"),
                 (A.Scatter("a", "b", group_by="cohort", facet_by="corpus_name"), "B vs a, by cohort, per corpus name")]
        for spec, expected in cases:
            self.assertEqual(expected, spec.display_title(), repr(spec))
            self.assertNotIn("(", spec.display_title())
            self.assertNotIn("'", spec.display_title())

    def test_the_labels_of_the_column_properties_are_used_and_acronyms_are_kept(self):
        import enb
        import enb.analysis as A
        properties = {"psnr_db": enb.tables.ColumnProperties("PSNR (dB)"), "bpp": enb.tables.ColumnProperties("Bits per pixel")}
        self.assertEqual("PSNR (dB) vs bits per pixel", A.Line("bpp", "psnr_db").display_title(properties))
        self.assertEqual("PSNR (dB), by codec", A.Histogram("psnr_db", group_by="codec").display_title(properties))

    def test_acronyms_and_units_of_column_names_keep_their_case(self):
        import enb
        clean = enb.tables.clean_column_name
        self.assertEqual("PSNR dB", clean("psnr_db"))
        self.assertEqual("Mean MSE", clean("mean_mse"))
        self.assertEqual("bpp", clean("bpp"))
        self.assertEqual("Compression ratio", clean("compression_ratio"))
        self.assertEqual("Speed MB s", clean("speed_mb_s"))
        self.assertEqual("File size", clean("file_size"))
        self.assertEqual("MS SSIM", clean("MS_ssim"))  # capitals that the user wrote are kept (not the unit `ms`)
        self.assertEqual("ms per frame", clean("ms_per_frame"))

    def test_units_and_acronyms_keep_their_case_in_the_middle_of_a_title(self):
        import enb.analysis as A
        for spec, expected in ((A.Scatter("kib_read", "seconds"), "Seconds vs KiB read"),
                               (A.Scatter("hz", "gain"), "Gain vs Hz"),
                               (A.Histogram("gain", group_by="mib_block"), "Gain, by MiB block"),
                               (A.Scatter("psnr_db", "ratio"), "Ratio vs PSNR dB"),
                               (A.Scatter("db_gain", "ratio"), "Ratio vs dB gain"),
                               (A.Scatter("file_size", "ratio"), "Ratio vs file size")):
            self.assertEqual(expected, spec.display_title(), repr(spec))

    def test_the_columns_of_the_experiments_have_labels(self):
        import enb
        properties = enb.compression.GeneralLosslessExperiment.column_to_properties
        for column, label in (("task_label", "Task"), ("task_apply_time", "Task time (s)"), ("family_label", "Family")):
            self.assertEqual(label, properties[column].label)

    def test_a_grid_has_a_short_title(self):
        import enb.analysis as A
        grid = A.Grid([[A.Scatter("a", "b"), A.Histogram("c")], [A.Histogram("d")]])
        self.assertEqual("Grid of 3 plots: B vs a; C; ...", grid.display_title())


if __name__ == '__main__':
    unittest.main()
