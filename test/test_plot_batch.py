#!/usr/bin/env python3
"""Tests of the queue model of enb.aanalysis analyzers (`plan`, `render`, `render_all`, `get_df`), of its plot
jobs, and of the equivalence of their outputs with frozen references made by enb dev before the queue, for every
Analyzer subclass.
Fast (small data, Agg backend, at most 4 workers). Run by test_all.py; alone:
run `cd test && ./test_plot_batch.py`, or `python -m unittest test_plot_batch` from test/.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/21"

import dataclasses
import gc
import glob
import hashlib
import inspect
import os
import pickle
import re
import shutil
import tempfile
import unittest

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd

import enb
from enb.config import options

import aanalysis_reference_cases as cases

options.cpu_limit = 4
A = enb.aanalysis


def read_png(path):
    return matplotlib.image.imread(path)


def pdf_body(path):
    """The content (streams) of a PDF, without the info dictionary (dates) and the cross reference table."""
    with open(path, "rb") as pdf_file:
        return re.findall(rb"stream\r?\n(.*?)endstream", pdf_file.read(), flags=re.S)


def sort_modes(file_name):
    """Sort a run of render mode names joined by double underscores in a file name."""
    return re.sub(r"(?:boxplot|hbar|histogram)(?:__(?:boxplot|hbar|histogram))+",
                  lambda match: "__".join(sorted(match.group(0).split("__"))), file_name)


def pdf_digest(path):
    return hashlib.sha256(b"\x00".join(pdf_body(path))).hexdigest()


REFERENCE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aanalysis_reference")


def comparable(df):
    """The summary dataframe without the columns that hold figures or timestamps."""
    return df.drop(columns=[c for c in df if "_render-" in c or c.startswith("row_")])


class Env(unittest.TestCase):
    """Temporary plot and analysis directories, and the test dataframe."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_plot_batch_")
        self.saved_options = (options.plot_dir, options.analysis_dir)
        self.df = cases.make_df()
        self.cp = cases.column_to_properties(self.df)
        self.warnings = []
        self.saved_warn = enb.logger.warn
        enb.logger.warn = lambda message, *args, **kwargs: self.warnings.append(str(message))

    def tearDown(self):
        enb.logger.warn = self.saved_warn
        options.plot_dir, options.analysis_dir = self.saved_options
        shutil.rmtree(self.tmp, ignore_errors=True)

    def out(self, name):
        """Set plot and analysis dirs to <tmp>/<name>/{plots,analysis} and return the plots dir."""
        options.plot_dir = os.path.join(self.tmp, name, "plots")
        options.analysis_dir = os.path.join(self.tmp, name, "analysis")
        return options.plot_dir

    def files(self, name, kind):
        return sorted(glob.glob(os.path.join(self.tmp, name, kind, "*")))

    def assert_same_outputs(self, name_a, name_b):
        """Same file names; PNGs pixel-identical, PDF contents identical, CSV/TeX byte-identical."""
        for kind in ("plots", "analysis"):
            files_a, files_b = self.files(name_a, kind), self.files(name_b, kind)
            self.assertEqual([os.path.basename(p) for p in files_a], [os.path.basename(p) for p in files_b])
            for path_a, path_b in zip(files_a, files_b):
                if path_a.endswith(".png"):
                    np.testing.assert_array_equal(read_png(path_a), read_png(path_b), err_msg=path_a)
                elif path_a.endswith(".pdf"):
                    self.assertEqual(pdf_body(path_a), pdf_body(path_b), msg=path_a)
                else:
                    with open(path_a, "rb") as file_a, open(path_b, "rb") as file_b:
                        self.assertEqual(file_a.read(), file_b.read(), msg=path_a)


class SubclassModel:
    """Tests of the queue model that every Analyzer subclass must pass. Subclasses define `analyzer_class`,
    `calls()` (list of kwargs for plan/get_df, using self.df/self.cp), `bad_columns` (target_columns that make
    the request fail), `reuses_statistics` and `n_figures`."""
    analyzer_class = None
    reuses_statistics = False
    n_figures = None
    bad_columns = None
    # None: automatic; True: reduce in the main process; False: in workers, from the shared dataframe
    serial_summary_mode = None

    def make(self, **attributes):
        analyzer = self.analyzer_class()
        if self.serial_summary_mode is not None:
            analyzer.serial_summary = self.serial_summary_mode
        for name, value in attributes.items():
            setattr(analyzer, name, value)
        return analyzer

    def calls(self):
        return cases.calls(self.analyzer_class.__name__, self.df)

    def test_plan_defers_and_render_draws(self):
        plots = self.out("queued")
        analyzer = self.make()
        requests = [analyzer.plan(full_df=self.df, **kwargs) for kwargs in self.calls()]
        self.assertEqual(len(analyzer._queue), len(requests))
        self.assertEqual(self.files("queued", "plots"), [], "nothing is drawn by plan")
        self.assertEqual(self.files("queued", "analysis"), [], "nothing is computed by plan")
        summaries = analyzer.render()
        self.assertEqual(len(summaries), len(requests))
        self.assertEqual(analyzer._queue, [])
        for request, summary in zip(requests, summaries):
            self.assertIs(request.summary_df, summary)
            self.assertTrue(request.results and all(r.ok for r in request.results))
            for path in request.output_paths:
                self.assertTrue(os.path.isfile(path) and os.path.isfile(path[:-3] + "png"), path)
        self.assertEqual(len(glob.glob(plots + "/*.pdf")), self.n_figures)
        self.assertEqual(len(glob.glob(plots + "/*.png")), self.n_figures)
        self.assertTrue(self.files("queued", "analysis"))
        self.assertEqual(self.warnings, [])

    def assert_matches_reference(self, name):
        """The outputs of run <name> equal the frozen reference made with enb dev (before the analyzer queue):
        PNGs pixel-identical, PDF content streams identical (SHA-256), CSV/TeX byte-identical."""
        reference = os.path.join(REFERENCE_DIR, self.analyzer_class.__name__)
        for kind in ("plots", "analysis"):
            # The reference file names list the render modes in the (hash seed dependent) order of enb dev,
            # now they are sorted
            expected = {sort_modes(e): e for e in os.listdir(os.path.join(reference, kind))}
            produced = sorted(os.listdir(os.path.join(self.tmp, name, kind)))
            self.assertEqual(sorted(e.replace(".pdf.sha256", ".pdf") for e in expected), produced)
            for file_name in expected:
                reference_path = os.path.join(reference, kind, expected[file_name])
                produced_path = os.path.join(self.tmp, name, kind, file_name.replace(".pdf.sha256", ".pdf"))
                if file_name.endswith(".pdf.sha256"):
                    with open(reference_path) as sha_file:
                        self.assertEqual(sha_file.read().strip(), pdf_digest(produced_path), msg=file_name)
                elif file_name.endswith(".png"):
                    np.testing.assert_array_equal(read_png(reference_path), read_png(produced_path), err_msg=file_name)
                else:
                    with open(reference_path, "rb") as file_a, open(produced_path, "rb") as file_b:
                        self.assertEqual(file_a.read(), file_b.read(), msg=file_name)

    def test_outputs_match_the_reference_of_enb_dev(self):
        """get_df (plan + render of one request) and plan-all + render reproduce the outputs that the analyzers
        made before the queue existed (aanalysis_reference/, see make_aanalysis_reference.py)."""
        self.out("get_df")
        analyzer = self.make()
        get_df_dfs = [analyzer.get_df(full_df=self.df, **kwargs) for kwargs in self.calls()]
        self.out("batched")
        analyzer = self.make()
        for kwargs in self.calls():
            analyzer.plan(full_df=self.df, **kwargs)
        batched_dfs = analyzer.render()
        for new_get_df, new_batched in zip(get_df_dfs, batched_dfs):
            pd.testing.assert_frame_equal(comparable(new_get_df), comparable(new_batched))
        self.assert_matches_reference("get_df")
        self.assert_matches_reference("batched")

    def test_warning_when_destroyed_with_a_queue(self):
        self.out("warn")
        analyzer = self.make()
        analyzer.plan(full_df=self.df, **self.calls()[0])
        analyzer.plan(full_df=self.df, **self.calls()[0])
        del analyzer
        gc.collect()
        self.assertTrue(any("never rendered" in w and "2 planned request" in w for w in self.warnings), self.warnings)
        self.assertEqual(self.files("warn", "plots"), [], "the warning does not draw anything")

        self.warnings.clear()
        analyzer = self.make()
        analyzer.plan(full_df=self.df, **self.calls()[0])
        analyzer.render()
        del analyzer
        gc.collect()
        self.assertEqual(self.warnings, [])

    def test_statistics_are_shared_between_requests(self):
        self.out("shared")
        analyzer = self.make()
        first = analyzer.plan(full_df=self.df, **self.calls()[0])
        # Same data and grouping, different drawing options and output directory
        second_kwargs = dict(self.calls()[0], output_plot_dir=os.path.join(self.tmp, "shared", "plots2"),
                             fig_width=7)
        second = analyzer.plan(full_df=self.df, **second_kwargs)
        analyzer.render()
        if self.reuses_statistics:
            self.assertGreater(analyzer._stats_cache_hits, 0)
        self.assertIsNone(analyzer._stats_cache, "the cache does not outlive the analysis")
        pd.testing.assert_frame_equal(comparable(first.summary_df), comparable(second.summary_df))
        # The same results as when nothing is shared
        self.out("alone")
        alone = self.make().get_df(full_df=self.df, **self.calls()[0])
        pd.testing.assert_frame_equal(comparable(first.summary_df), comparable(alone))

    def test_failing_request_does_not_stop_the_others(self):
        plots = self.out("isolation")
        analyzer = self.make()
        good = analyzer.plan(full_df=self.df, **self.calls()[0])
        bad = analyzer.plan(full_df=self.df, **dict(self.calls()[0], target_columns=self.bad_columns))
        with self.assertRaises(A.PlotBatchError) as context:
            analyzer.render()
        self.assertEqual(len(context.exception.failures), 1)
        self.assertIsNotNone(bad.error)
        self.assertIsNone(good.error)
        self.assertIsNotNone(good.summary_df)
        for path in good.output_paths:
            self.assertTrue(os.path.isfile(path), path)
        self.assertEqual(analyzer._queue, [])
        self.assertTrue(glob.glob(plots + "/*.pdf"))

    def test_failing_figure_does_not_stop_the_others(self):
        plots = self.out("isolation_figure")
        good, bad = self.make(), self.make(style_list=["no_such_style"])
        request = good.plan(full_df=self.df, **self.calls()[0])
        bad_request = bad.plan(full_df=self.df, **dict(self.calls()[0], output_plot_dir=plots + "_bad"))
        with self.assertRaises(A.PlotBatchError) as context:
            A.render_all([good, bad])
        self.assertIn("no_such_style", str(context.exception))
        self.assertTrue(all(os.path.isfile(p) for p in request.output_paths))
        self.assertFalse(any(os.path.exists(p) for p in bad_request.output_paths))
        self.assertFalse(any(r.ok for r in bad_request.results))

    def test_render_all_across_analyzers(self):
        self.out("separate")
        for _ in range(2):
            self.make().get_df(full_df=self.df, **self.calls()[0])
        self.out("together")
        analyzers = [self.make(), self.make()]
        for analyzer in analyzers:
            analyzer.plan(full_df=self.df, **self.calls()[0])
        results = A.render_all(analyzers)
        self.assertEqual([len(r) for r in results], [1, 1])
        self.assertTrue(all(a._queue == [] for a in analyzers))
        self.assert_same_outputs("separate", "together")

    def test_interrupt_stops_the_pool(self):
        self.out("interrupt")
        analyzer = self.make()
        analyzer.plan(full_df=self.df, **self.calls()[0])
        calls = []
        real_shutdown, real_getter = enb.parallel.shutdown_pool, enb.parallel.ProgressiveGetter

        class InterruptedGetter(real_getter):
            def __iter__(self):
                raise KeyboardInterrupt()

        enb.parallel.shutdown_pool = lambda: (calls.append(1), real_shutdown())
        enb.parallel.ProgressiveGetter = InterruptedGetter
        try:
            with self.assertRaises(KeyboardInterrupt):
                analyzer.render()
        finally:
            enb.parallel.shutdown_pool, enb.parallel.ProgressiveGetter = real_shutdown, real_getter
        self.assertEqual(calls, [1])
        self.assertEqual(analyzer._queue, [], "interrupted requests are not left to warn at destruction")

    def test_jobs_are_light_and_picklable(self):
        self.out("jobs")
        analyzer = self.make()
        request = analyzer.plan(full_df=self.df, **self.calls()[0])
        analyzer.render()
        self.assertEqual(len(request.jobs), self.n_figures)
        for job in request.jobs:
            self.assertIsInstance(job, A.PlotJob)
            self.assertIsInstance(job.config, A.PlotConfig)
            restored = A.PlotJob.from_bytes(job.to_bytes())
            self.assertEqual(restored.output_path, job.output_path)
            self.assertEqual(restored.config, job.config)
            # No analyzer nor dataframe inside the job
            self.assertLess(len(pickle.dumps(job)), 5 * 10 ** 6)
            self.assertNotIn(b"DataFrame", pickle.dumps(job))


class TestScalarNumericAnalyzer(SubclassModel, Env):
    analyzer_class = A.ScalarNumericAnalyzer
    reuses_statistics = True
    n_figures = 3 * 2
    bad_columns = ["no_such_column"]



class TestTwoNumericAnalyzer(SubclassModel, Env):
    analyzer_class = A.TwoNumericAnalyzer
    reuses_statistics = True
    n_figures = 2
    bad_columns = [("no_such_column", "psnr")]



class TestScalarNumeric2DAnalyzer(SubclassModel, Env):
    analyzer_class = A.ScalarNumeric2DAnalyzer
    reuses_statistics = True
    n_figures = 1
    bad_columns = [("x", "y", "no_such_column")]



class TestScalarNumericJointAnalyzer(SubclassModel, Env):
    analyzer_class = A.ScalarNumericJointAnalyzer
    n_figures = 1
    bad_columns = [("corpus", "codec", "no_such_column")]



class TestDictNumericAnalyzer(SubclassModel, Env):
    analyzer_class = A.DictNumericAnalyzer
    n_figures = 1
    bad_columns = ["no_such_column"]


    def test_per_request_state_does_not_leak(self):
        """key_to_x and the combined keys are set per request while analyzing, and cleared afterwards."""
        self.out("state")
        analyzer = self.make()
        analyzer.plan(full_df=self.df, target_columns=["d"], group_by="corpus", column_to_properties=self.cp,
                      key_to_x=dict(a=1, b=2, c=3))
        analyzer.plan(full_df=self.df, target_columns=["d"], group_by="corpus", column_to_properties=self.cp,
                      key_to_x=dict(a=10, b=20, c=30), output_plot_dir=os.path.join(self.tmp, "state", "plots2"))
        first, second = analyzer.render()
        self.assertIsNone(analyzer.key_to_x)
        first_x = [pld.x_values for plds in first["d_render-line"] for pld in plds]
        second_x = [pld.x_values for plds in second["d_render-line"] for pld in plds]
        self.assertNotEqual(first_x, second_x)


class WorkerReduction:
    """The same tests with the reduction (and the drawing) done by workers from the shared dataframe. The
    workers return only the summary frame and the figure results, and share nothing between requests."""
    serial_summary_mode = False
    reuses_statistics = False

    def test_jobs_are_light_and_picklable(self):
        self.out("jobs_workers")
        analyzer = self.make()
        request = analyzer.plan(full_df=self.df, **self.calls()[0])
        analyzer.render()
        self.assertEqual(request.jobs, [], "workers keep the plot data to themselves")
        self.assertEqual(len(request.results), self.n_figures)
        self.assertEqual(len(request.output_paths), self.n_figures)
        self.assertFalse([c for c in request.summary_df.columns if "_render-" in c])
        for timing in ("share_write", "worker_read", "worker_reduce", "worker_render"):
            self.assertIn(timing, request.timings)


class TestScalarNumericAnalyzerWorkers(WorkerReduction, TestScalarNumericAnalyzer):
    pass


class TestTwoNumericAnalyzerWorkers(WorkerReduction, TestTwoNumericAnalyzer):
    pass


class TestScalarNumeric2DAnalyzerWorkers(WorkerReduction, TestScalarNumeric2DAnalyzer):
    pass


class TestScalarNumericJointAnalyzerWorkers(WorkerReduction, TestScalarNumericJointAnalyzer):
    pass


class TestAutomaticRule(Env):
    def test_one_request_never_uses_workers(self):
        self.out("auto_one")
        analyzer = A.ScalarNumericAnalyzer()
        self.assertIsNone(analyzer.serial_summary)
        request = analyzer.plan(full_df=self.df, target_columns=["rate"], group_by="corpus", selected_render_modes=["hbar"])
        analyzer.render()
        self.assertIn("main_reduce", request.timings)
        self.assertNotIn("worker_read", request.timings)
        self.assertTrue(request.jobs)

    def test_tiny_work_stays_in_the_main_process_and_heavy_work_goes_to_workers(self):
        self.out("auto_many")
        analyzer = A.ScalarNumericAnalyzer()
        requests = [analyzer.plan(full_df=self.df, target_columns=[c], group_by="corpus",
                                  selected_render_modes=["hbar"], output_plot_dir=self.tmp + f"/auto_many/p{i}")
                    for i, c in enumerate(["rate", "ratio", "psnr"])]
        analyzer.render()
        self.assertTrue(all("worker_read" not in r.timings for r in requests), "tiny work stays in the main process")
        # A tiny threshold makes the same work go to workers (all but the first request, which is timed in the main process)
        saved = A.AUTO_MAIN_PROCESS_SECONDS
        A.AUTO_MAIN_PROCESS_SECONDS = 0.0
        try:
            analyzer = A.ScalarNumericAnalyzer()
            requests = [analyzer.plan(full_df=self.df, target_columns=[c], group_by="corpus",
                                      selected_render_modes=["hbar"], output_plot_dir=self.tmp + f"/auto_many2/p{i}")
                        for i, c in enumerate(["rate", "ratio", "psnr"])]
            analyzer.render()
        finally:
            A.AUTO_MAIN_PROCESS_SECONDS = saved
        self.assertIn("main_reduce", requests[0].timings)
        self.assertTrue(all("worker_read" in r.timings for r in requests[1:]))

    def test_dict_analyzer_is_always_reduced_in_the_main_process(self):
        self.assertTrue(A.DictNumericAnalyzer.serial_summary)

    def test_custom_summaries_can_ask_for_all_columns(self):
        analyzer = A.ScalarNumericAnalyzer()
        request = analyzer.plan(full_df=self.df, target_columns=["rate"], group_by="corpus")
        analyzer._normalize_request(request)
        self.assertEqual(analyzer._needed_columns(request), {"rate", "corpus"})
        analyzer.share_all_columns = True
        self.assertIsNone(analyzer._needed_columns(request))
        analyzer._queue.clear()

    def test_a_large_dataframe_is_shared_once_not_copied_per_task(self):
        """With workers, the dataframe of several requests is written once (only the columns they need), and
        each task carries a small handle to it, not a copy of the data."""
        self.out("large")
        rng = np.random.default_rng(0)
        rows = 100_000
        big = pd.DataFrame({f"m{i:02d}": rng.random(rows) for i in range(40)})
        big["group"] = np.repeat(["g0", "g1", "g2", "g3"], rows // 4)
        frame_bytes = int(big.memory_usage(deep=True).sum())
        shared_shapes, payload_sizes = [], []
        saved_share, saved_serialize = enb.parallel.share, enb._plotjob.serialize

        def counting_share(df, *args, **kwargs):
            shared_shapes.append(df.shape)
            return saved_share(df, *args, **kwargs)

        def measuring_serialize(obj):
            data = saved_serialize(obj)
            payload_sizes.append(len(data))
            return data

        enb.parallel.share, enb._plotjob.serialize = counting_share, measuring_serialize
        try:
            analyzer = A.ScalarNumericAnalyzer()
            analyzer.serial_summary = False
            requests = [analyzer.plan(full_df=big, target_columns=[f"m{i:02d}"], group_by="group",
                                      selected_render_modes=["hbar"], output_plot_dir=self.tmp + f"/large/p{i}")
                        for i in range(6)]
            summaries = analyzer.render()
        finally:
            enb.parallel.share, enb._plotjob.serialize = saved_share, saved_serialize
        self.assertEqual(len(summaries), 6)
        self.assertTrue(all("worker_read" in r.timings for r in requests))
        self.assertEqual(shared_shapes, [(rows, 7)], "one shared copy with the 6 target columns and the grouping one")
        self.assertGreaterEqual(len(payload_sizes), 6)
        self.assertLess(max(payload_sizes), frame_bytes / 100, (max(payload_sizes), frame_bytes))
        self.assertEqual(len(glob.glob(self.tmp + "/large/p*/*.pdf")), 6)


class TestQueueApi(Env):
    def test_empty_queue(self):
        self.out("empty")
        analyzer = A.ScalarNumericAnalyzer()
        self.assertEqual(analyzer._queue, [])
        self.assertEqual(analyzer.render(), [])
        self.assertEqual(self.warnings, [])

    def test_get_df_leaves_other_queued_requests(self):
        self.out("others")
        analyzer = A.ScalarNumericAnalyzer()
        queued = analyzer.plan(full_df=self.df, target_columns=["rate"], group_by="corpus",
                               selected_render_modes=["hbar"])
        analyzer.get_df(full_df=self.df, target_columns=["ratio"], group_by="corpus",
                        selected_render_modes=["hbar"])
        self.assertEqual(analyzer._queue, [queued])
        self.assertEqual(len(glob.glob(self.tmp + "/others/plots/*.pdf")), 1)
        analyzer.render()
        self.assertEqual(len(glob.glob(self.tmp + "/others/plots/*.pdf")), 2)

    def test_get_df_keeps_the_signatures_of_enb_dev(self):
        """get_df is a wrapper of plan + render, with exactly the parameters it had before the queue."""
        common = ["self", "full_df", "target_columns", "selected_render_modes", "output_plot_dir", "group_by",
                  "reference_group", "column_to_properties"]
        expected = {
            A.Analyzer: common + ["show_global", "show_count", "render_kwargs"],
            A.ScalarNumericAnalyzer: common + ["show_global", "show_count", "render_kwargs"],
            A.TwoNumericAnalyzer: common + ["show_global", "show_count", "render_kwargs"],
            A.ScalarNumeric2DAnalyzer: common + ["show_global", "show_count", "render_kwargs"],
            A.DictNumericAnalyzer: common + ["show_global", "show_count", "key_to_x", "render_kwargs"],
            A.ScalarNumericJointAnalyzer: common + [
                "show_global_row", "show_global_column", "show_count", "x_header_list", "y_header_list",
                "highlight_best_column", "highlight_best_row", "render_kwargs"]}
        for cls, names in expected.items():
            parameters = inspect.signature(cls.get_df).parameters
            self.assertEqual(list(parameters), names, cls.__name__)
            self.assertIs(parameters["target_columns"].default, inspect.Parameter.empty, cls.__name__)
            self.assertTrue(all(p.default is None for n, p in parameters.items()
                                if n not in ("self", "full_df", "target_columns", "render_kwargs")), cls.__name__)

    def test_joint_get_df_does_not_warn_about_show_global(self):
        self.out("joint_get_df")
        A.ScalarNumericJointAnalyzer().get_df(self.df, [("corpus", "codec", "rate")],
                                              column_to_properties=self.cp)
        self.assertFalse(any("show_global" in w for w in self.warnings), self.warnings)

    def test_pickling_an_analyzer_drops_the_queue(self):
        analyzer = A.ScalarNumericAnalyzer()
        analyzer.plan(full_df=self.df, target_columns=["rate"])
        clone = pickle.loads(pickle.dumps(analyzer))
        self.assertEqual(clone._queue, [])
        analyzer._queue.clear()

    def test_same_output_path_is_drawn_once(self):
        plots = self.out("same_path")
        analyzer = A.ScalarNumericAnalyzer()
        for _ in range(2):
            analyzer.plan(full_df=self.df, target_columns=["rate"], group_by="corpus", selected_render_modes=["hbar"])
        analyzer.render()
        self.assertEqual(len(glob.glob(plots + "/*.pdf")), 1)
        self.assertTrue(any("only the last one" in w for w in self.warnings))

    def test_dill_fallback_for_unpicklable_options(self):
        pld = enb.plotdata.LineData(x_values=[1, 2], y_values=[3, 4])
        pld.callback = lambda value: value + 1
        job = A.PlotJob(output_path=os.path.join(self.tmp, "x.pdf"), pds_by_group_name={"g": [pld]},
                        column_properties=enb.atable.ColumnProperties("c"), global_x_label="x", global_y_label="y")
        job_bytes = job.to_bytes()
        self.assertEqual(job_bytes[:1], b"D")
        self.assertEqual(A.PlotJob.from_bytes(job_bytes).pds_by_group_name["g"][0].callback(1), 2)
        plain = A.PlotJob(output_path="x.pdf", pds_by_group_name={}, column_properties=None,
                          global_x_label="", global_y_label="")
        self.assertEqual(plain.to_bytes()[:1], b"P")

    def test_config_covers_the_renderer_options(self):
        renderer = set(inspect.signature(enb.render.render_plds_by_group).parameters)
        job_fields = {"pds_by_group_name", "output_plot_path", "column_properties", "global_x_label",
                      "global_y_label"}
        config = {f.name for f in dataclasses.fields(A.PlotConfig)}
        data_side = set(enb._plotjob.DATA_SIDE_OPTIONS)
        self.assertEqual(renderer - job_fields - data_side, config)
        self.assertFalse(config & data_side)
        self.assertTrue(data_side <= {f.name for f in dataclasses.fields(A.PlotJob)})
        with self.assertRaises(TypeError):
            A.PlotJob.from_render_kwargs(dict(
                output_plot_path="a.pdf", pds_by_group_name={}, column_properties=None,
                global_x_label="", global_y_label="", not_an_option=1))

    def test_plot_config_holds_no_data(self):
        """PlotConfig only has rendering options: it pickles to a few hundred bytes without any array or dataframe,
        and the data-bound options of the old keyword list live in PlotJob."""
        config = A.PlotConfig(fig_width=7, fig_height=3, style_list=["default"], show_grid=True, y_min=0, y_max=10,
                              legend_position="title", plot_title="t", output_formats=("png",), png_dpi=100)
        data = pickle.dumps(config)
        self.assertLess(len(data), 1500)
        self.assertNotIn(b"numpy", data)
        self.assertNotIn(b"pandas", data)
        self.assertEqual(pickle.loads(data), config)
        for name in ("extra_plds", "color_by_group_name", "group_name_order", "y_labels_by_group_name",
                     "x_tick_list", "x_tick_label_list", "y_tick_list", "y_tick_label_list"):
            self.assertFalse(hasattr(config, name), name)
            self.assertTrue(hasattr(A.PlotJob(output_path="a", pds_by_group_name={}, column_properties=None,
                                              global_x_label="", global_y_label=""), name), name)

    def test_old_keywords_are_routed_to_the_right_object(self):
        plots = self.out("routing")
        order, colors = ["corp2", "corp0", "corp1"], {"corp0": "red", "corp1": "green", "corp2": "blue"}
        extra = enb.plotdata.HorizontalLine(y_position=2.5)
        analyzer = A.ScalarNumericAnalyzer()
        request = analyzer.plan(
            full_df=self.df, target_columns=["rate"], group_by="corpus", selected_render_modes=["boxplot"],
            fig_width=6, show_grid=True, png_dpi=100, group_name_order=order, color_by_group_name=colors,
            y_labels_by_group_name={"corp0": "zero"}, x_tick_list=[1, 2], x_tick_label_list=["a", "b"],
            extra_plds=[extra], output_plot_dir=plots)
        analyzer.render()
        job = request.jobs[0]
        self.assertEqual((job.config.fig_width, job.config.show_grid, job.config.png_dpi), (6, True, 100))
        self.assertEqual(job.group_name_order, order)
        self.assertEqual(job.color_by_group_name, colors)
        self.assertEqual(job.y_labels_by_group_name, {"corp0": "zero"})
        self.assertEqual((job.x_tick_list, job.x_tick_label_list), ([1, 2], ["a", "b"]))
        self.assertEqual(job.extra_plds, [extra])
        kwargs = job.render_kwargs()
        for name, value in (("fig_width", 6), ("group_name_order", order), ("extra_plds", [extra]),
                            ("png_dpi", 100)):
            self.assertEqual(kwargs[name], value, name)
        self.assertEqual(len(glob.glob(plots + "/*.png")), 1)

    def test_defaults_are_pdf_and_300_dpi_png_without_creation_date(self):
        config = A.PlotConfig()
        self.assertEqual((tuple(config.output_formats), config.png_dpi, config.deterministic_output),
                         (("pdf", "png"), 300, True))
        plots = self.out("dpi")
        A.ScalarNumericAnalyzer().get_df(full_df=self.df, target_columns=["rate"], group_by="corpus",
                                         selected_render_modes=["hbar"])
        self.assertEqual(len(glob.glob(plots + "/*.pdf")), 1)
        png = read_png(glob.glob(plots + "/*.png")[0])
        # 5 x 4 inches default figure at 300 dpi is about 1500 pixels wide
        self.assertGreater(png.shape[1], 1000)
        with open(glob.glob(plots + "/*.pdf")[0], "rb") as pdf:
            self.assertNotIn(b"CreationDate", pdf.read())

    def test_output_options_are_part_of_the_single_configuration(self):
        plots = self.out("options")
        kwargs = dict(target_columns=["rate"], group_by="corpus", selected_render_modes=["hbar"])
        analyzer = A.ScalarNumericAnalyzer()
        # As keyword arguments of plan ...
        analyzer.plan(full_df=self.df, output_plot_dir=plots + "/a", output_formats=("pdf",), **kwargs)
        analyzer.plan(full_df=self.df, output_plot_dir=plots + "/b", png_dpi=50, **kwargs)
        # ... or as one PlotConfig object (explicit keyword arguments win)
        analyzer.plan(full_df=self.df, output_plot_dir=plots + "/c", plot_config=A.PlotConfig(
            output_formats=("png",), png_dpi=100, fig_width=3), png_dpi=150, **kwargs)
        analyzer.plan(full_df=self.df, output_plot_dir=plots + "/d", **kwargs)
        analyzer.render()
        self.assertEqual((len(glob.glob(plots + "/a/*.pdf")), len(glob.glob(plots + "/a/*.png"))), (1, 0))
        width = {k: read_png(glob.glob(plots + f"/{k}/*.png")[0]).shape[1] for k in "bcd"}
        self.assertLess(width["b"], width["d"] / 4)
        self.assertEqual(len(glob.glob(plots + "/c/*.pdf")), 0)
        self.assertGreater(width["c"], width["b"])

    def test_pdfs_are_deterministic(self):
        for name in ("one", "two"):
            self.out(name)
            A.TwoNumericAnalyzer().get_df(full_df=self.df, target_columns=[("rate", "psnr")], group_by="codec")
        for path in self.files("one", "plots"):
            with open(path, "rb") as file_one, open(path.replace("/one/", "/two/"), "rb") as file_two:
                if path.endswith(".pdf"):
                    self.assertEqual(file_one.read(), file_two.read(), msg=path)


if __name__ == "__main__":
    unittest.main()
