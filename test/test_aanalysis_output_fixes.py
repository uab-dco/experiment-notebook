#!/usr/bin/env python3
"""Regression tests for the fixes of the output of enb.aanalysis."""
import glob
import os
import tempfile
import unittest

import numpy as np
import pandas as pd

import enb
import enb.aanalysis
from enb.config import options


def make_df():
    return pd.DataFrame(dict(
        group=["a", "a", "a", "b", "b", "b", "c", "c", "c"],
        v=[1., 2., 3., 4., 5., 7., 8., 9., 12.],
        w=[2., 1., 5., 3., 3., 1., 9., 2., 1.]))


class Env(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="bug aan ")
        self.tmp = os.path.realpath(self._tmp.name)
        self.plot_dir = os.path.join(self.tmp, "plots")
        self.analysis_dir = os.path.join(self.tmp, "analysis")
        self._old = (options.plot_dir, options.analysis_dir)
        options.plot_dir = self.plot_dir
        options.analysis_dir = self.analysis_dir

    def tearDown(self):
        options.plot_dir, options.analysis_dir = self._old
        self._tmp.cleanup()

    def pdfs(self):
        return sorted(os.path.basename(p) for p in glob.glob(os.path.join(self.plot_dir, "*.pdf")))


class RecordingScalar(enb.aanalysis.ScalarNumericAnalyzer):
    """Records the kwargs passed to the renderer."""
    def update_render_kwargs_one_case(self, **kwargs):
        r = super().update_render_kwargs_one_case(**kwargs)
        if not hasattr(self, "recorded"):
            self.recorded = []
        self.recorded.append((kwargs["render_mode"], dict(r)))
        return r


class TestRenderModeSelection(Env):
    def test_empty_selected_render_modes_renders_nothing(self):
        """Docstring: 'a potentially empty list of mode names'. An empty list
        is treated as 'all modes'."""
        an = enb.aanalysis.ScalarNumericAnalyzer()
        an.get_df(full_df=make_df(), target_columns=["v"], group_by="group",
                  selected_render_modes=[], output_plot_dir=self.plot_dir)
        self.assertEqual([], self.pdfs())

    def test_instance_selected_render_modes_is_honoured(self):
        """The class docs say rendering uses self.selected_render_modes."""
        an = enb.aanalysis.ScalarNumericAnalyzer()
        an.selected_render_modes = {"hbar"}
        an.get_df(full_df=make_df(), target_columns=["v"], group_by="group",
                  output_plot_dir=self.plot_dir)
        self.assertEqual(1, len(self.pdfs()), self.pdfs())


class TestOptionPrecedence(Env):
    def test_instance_plot_title_is_used(self):
        an = RecordingScalar()
        an.plot_title = "My title"
        an.get_df(full_df=make_df(), target_columns=["v"], group_by="group",
                  selected_render_modes=["hbar"], output_plot_dir=self.plot_dir)
        self.assertEqual("My title", an.recorded[0][1]["plot_title"])

    def test_show_reference_group_kwarg_does_not_leak(self):
        an = enb.aanalysis.ScalarNumericAnalyzer()
        self.assertTrue(an.show_reference_group)
        an.get_df(full_df=make_df(), target_columns=["v"], group_by="group",
                  reference_group="a", show_reference_group=False,
                  selected_render_modes=["histogram"], output_plot_dir=self.plot_dir)
        self.assertTrue(an.show_reference_group)

    def test_joint_class_attribute_show_global_row(self):
        df = pd.DataFrame(dict(x=list("aabb"), y=list("pqpq"), d=[1., 2., 3., 4.]))
        an = enb.aanalysis.ScalarNumericJointAnalyzer()
        an.show_global_row = True
        out = an.get_df(full_df=df, target_columns=[("x", "y", "d")],
                        output_plot_dir=self.plot_dir)
        avg = out["x_y_d_avg"].iloc[0]
        self.assertIn(("a", None), avg)

    def test_joint_class_attribute_highlight(self):
        df = pd.DataFrame(dict(x=list("aabb"), y=list("pqpq"), d=[1., 2., 3., 4.]))
        an = enb.aanalysis.ScalarNumericJointAnalyzer()
        an.highlight_best_row = "low"
        an.get_df(full_df=df, target_columns=[("x", "y", "d")], output_plot_dir=self.plot_dir)
        tex = open(glob.glob(os.path.join(self.analysis_dir, "*.tex"))[0]).read()
        self.assertIn("textbf{1.000}", tex)


class TestJoint(Env):
    def test_nan_in_unrelated_column_does_not_change_stats(self):
        df = pd.DataFrame(dict(x=list("aabb"), y=list("pqpq"), d=[1., 2., 3., 4.],
                               other=[np.nan, 0., 0., 0.]))
        an = enb.aanalysis.ScalarNumericJointAnalyzer()
        out = an.get_df(full_df=df, target_columns=[("x", "y", "d")],
                        output_plot_dir=self.plot_dir)
        count = out["x_y_d_count"].iloc[0]
        self.assertEqual(1, count[("a", "p")])

    def test_global_group_name_used_for_all_column(self):
        df = pd.DataFrame(dict(x=list("aabb"), y=list("pqpq"), d=[1., 2., 3., 4.]))

        class A(enb.aanalysis.ScalarNumericJointAnalyzer):
            def update_render_kwargs_one_case(self, **kw):
                r = super().update_render_kwargs_one_case(**kw)
                self.table = [p for pl in r["pds_by_group_name"].values() for p in pl][0]
                return r
        an = A()
        an.global_group_name = "Total"
        an.get_df(full_df=df, target_columns=[("x", "y", "d")], output_plot_dir=self.plot_dir,
                  show_global_row=True, show_global_column=True)
        self.assertIn("Total", list(an.table.x_values))
        self.assertIn("Total", list(an.table.y_values))


class TestBinner(unittest.TestCase):
    def test_keys_below_min_are_ignored(self):
        b = enb.aanalysis.HistogramKeyBinner(min_value=0, max_value=10, bin_count=10)
        out = b({-0.5: 100, 5.5: 1})
        self.assertEqual(101 - 100, sum(out.values()), out)


class TestDict(Env):
    def _df(self, vals):
        df = pd.DataFrame(dict(g=["a"] * len(vals), d=vals))
        return df

    def test_x_ticks_are_element_positions(self):
        """The x axis of the dict analyzer shows the 1st, 2nd, 3rd... element, not positions to scale:
        the default ticks are the first, the middle and the last element position."""
        class A(enb.aanalysis.DictNumericAnalyzer):
            def update_render_kwargs_one_case(self, **kw):
                r = super().update_render_kwargs_one_case(**kw)
                self.kw = r
                return r
        an = A()
        vals = [{k: float(k) for k in range(100, 111)}] * 3
        an.get_df(full_df=self._df(vals), target_columns=["d"], group_by="g",
                  column_to_properties={"d": enb.atable.ColumnProperties("d", has_dict_values=True)},
                  output_plot_dir=self.plot_dir)
        self.assertEqual(an.kw["x_tick_list"], [0, 5, 10])
        self.assertEqual(an.kw["x_tick_label_list"], ["100", "105", "110"])

    def test_keys_are_next_to_each_other_unless_placed_by_value(self):
        analyzer = enb.aanalysis.DictNumericAnalyzer()
        analyzer.key_to_x = None
        analyzer.column_name_to_keys = {"d": [1, 2, 10]}
        self.assertEqual([0, 1, 2], analyzer.key_positions("d", [1, 2, 10]))
        self.assertEqual([2], analyzer.key_positions("d", [10]))
        analyzer.x_by_key_value = True
        self.assertEqual([1, 2, 10], analyzer.key_positions("d", [1, 2, 10]))


class TestTwoNumeric(Env):
    def test_line_reference_group_two_pairs(self):
        df = pd.DataFrame(dict(
            g=["r"] * 4 + ["s"] * 4, x=[1, 1, 2, 2] * 2,
            y1=[10., 10., 20., 20., 11., 11., 21., 21.],
            y2=[1., 1., 2., 2., 5., 5., 6., 6.]))

        class A(enb.aanalysis.TwoNumericAnalyzer):
            def update_render_kwargs_one_case(self, **kw):
                r = super().update_render_kwargs_one_case(**kw)
                if kw["column_selection"] == ("x", "y1"):
                    self.pds1 = r["pds_by_group_name"]
                return r
        an = A()
        an.get_df(full_df=df, target_columns=[("x", "y1"), ("x", "y2")], group_by="g",
                  reference_group="r", selected_render_modes=["line"],
                  output_plot_dir=self.plot_dir)
        # With reference "r", the reference group's y1 must be 0 everywhere.
        ref_line = [p for p in an.pds1["r"] if isinstance(p, enb.plotdata.LineData)][0]
        self.assertTrue(all(abs(v) < 1e-9 for v in ref_line.y_values), ref_line.y_values)



class TestScalarReference(Env):
    def test_histogram_reference_group_with_inf_sample(self):
        """Infinite samples are discarded, the rest is used, and a warning says how many were discarded."""
        warnings = []
        old_warn = enb.logger.warn
        enb.logger.warn = lambda message, *args, **kwargs: warnings.append(str(message))
        try:
            an = enb.aanalysis.ScalarNumericAnalyzer()
            df = pd.DataFrame(dict(g=list("aabb"), v=[1., np.inf, 3., 4.]))
            an.get_df(full_df=df, target_columns=["v"], group_by="g", reference_group="a",
                      selected_render_modes=["histogram"], output_plot_dir=self.plot_dir)
        finally:
            enb.logger.warn = old_warn
        self.assertTrue(any("1 of the 2 samples (50.00%)" in w and "'v'" in w and "'a'" in w for w in warnings),
                        warnings)

    def test_hbar_hides_the_reference_group_row(self):
        """The hbar mode does not show a (zero-length) bar for the reference group, the boxplot does."""
        an = RecordingScalar()
        an.get_df(full_df=make_df(), target_columns=["v"], group_by="group",
                  reference_group="a", selected_render_modes=["hbar", "boxplot"],
                  output_plot_dir=self.plot_dir)
        ticks = {mode: len(kw["y_tick_list"]) for mode, kw in an.recorded}
        self.assertEqual(ticks["hbar"], ticks["boxplot"] - 1, ticks)

    def test_2d_x_tick_format_str_is_applied(self):
        class A(enb.aanalysis.ScalarNumeric2DAnalyzer):
            def update_render_kwargs_one_case(self, **kw):
                r = super().update_render_kwargs_one_case(**kw)
                self.kw = r
                return r
        an = A()
        an.x_tick_format_str = "{:.0f}"
        df = make_df()
        an.get_df(full_df=df, target_columns=[("v", "w", "v")], group_by="group",
                  output_plot_dir=self.plot_dir)
        self.assertTrue(all(isinstance(t, str) and "." not in t
                            for t in an.kw["x_tick_label_list"]), an.kw["x_tick_label_list"])


if __name__ == "__main__":
    unittest.main()
