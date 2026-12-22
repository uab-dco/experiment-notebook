#!/usr/bin/env python3
"""Tests of the reports that `enb run` builds at its end: which are built (only those whose inputs changed), in parallel, and
the box that shows them."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/19"

import json
import os
import shutil
import tempfile
import unittest

from test_all import options  # pylint: disable=unused-import

import enb
import enb.reports
from enb import _console
from enb._cli import _runbox, project
from main_guard import guard

HAS_LATEX = bool(shutil.which("latexmk") or shutil.which("pdflatex"))
DOCUMENT = "\\documentclass{article}\\begin{document}%s\\end{document}\n"
MANIFEST = dict(project="p", date="2026-12-19", settings={}, tables=[], plots=[])


class TestRunReports(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="enb_runreports_")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.events = []

    def write(self, name, text, base="report"):
        folder = os.path.join(self.root, base, name)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "main.tex"), "w") as file:
            file.write(text)
        return folder

    def build(self, **kwargs):
        self.events.clear()
        return enb.reports.build_reports(self.root, MANIFEST, on_event=lambda *event: self.events.append(event), jobs=2,
                                         tools="host", **kwargs)

    def test_the_reports_are_the_folders_that_exist(self):
        self.assertEqual([], enb.reports.run_report_names(self.root))
        self.write("mine", DOCUMENT % "a")
        self.write("other", DOCUMENT % "b")
        self.assertEqual(["mine", "other"], enb.reports.run_report_names(self.root))

    def test_the_inputs_of_a_report_change_its_digest_and_its_outputs_do_not(self):
        folder = self.write("mine", DOCUMENT % "a")
        digest = enb.reports.inputs_digest("mine", self.root, MANIFEST)
        for name in ("main.pdf", "main.aux", "main.log", ".enb-built"):
            with open(os.path.join(folder, name), "w") as file:
                file.write("output")
        os.makedirs(os.path.join(folder, "_generated"))
        with open(os.path.join(folder, "_generated", "x.tex"), "w") as file:
            file.write("generated")
        self.assertEqual(digest, enb.reports.inputs_digest("mine", self.root, MANIFEST))
        self.write("mine", DOCUMENT % "b")
        self.assertNotEqual(digest, enb.reports.inputs_digest("mine", self.root, MANIFEST))

    @unittest.skipUnless(HAS_LATEX, "LaTeX is not installed")
    def test_only_the_reports_that_changed_are_built_again_and_a_failure_does_not_stop_the_others(self):
        self.write("good", DOCUMENT % "a")
        self.write("other", DOCUMENT % "b")
        first = self.build()
        self.assertEqual(["built", "built"], [r.status for r in first])
        self.assertTrue(all(os.path.isfile(os.path.join(r.folder, ".enb-built")) for r in first))
        self.assertEqual({"running", "done"}, {state for _, state, _ in self.events})
        second = self.build()
        self.assertEqual(["up to date", "up to date"], [r.status for r in second])
        self.assertEqual({"up to date"}, {state for _, state, _ in self.events})
        self.assertTrue(all(r.pdfs and os.path.isfile(r.pdfs[0]) for r in second))
        self.write("good", DOCUMENT % "changed")
        third = self.build()
        self.assertEqual(["built", "up to date"], [r.status for r in third])
        self.assertEqual(["built", "built"], [r.status for r in self.build(force=True)])
        # a document that does not compile fails alone; it is built again next time
        self.write("good", "\\documentclass{article}\\begin{document}\\undefinedmacro\\end{document}\n")
        fourth = self.build()
        self.assertEqual(["failed", "up to date"], [r.status for r in fourth])
        self.assertFalse(fourth[0].ok)
        self.assertEqual(["failed", "up to date"], [r.status for r in self.build()])

    @unittest.skipUnless(HAS_LATEX, "LaTeX is not installed")
    def test_a_deleted_pdf_is_built_again(self):
        self.write("mine", DOCUMENT % "a")
        pdfs = self.build()[0].pdfs
        os.remove(pdfs[0])
        self.assertEqual("built", self.build()[0].status)

    def test_report_dir_sets_the_folder_of_the_reports(self):
        self.write("mine", DOCUMENT % "a", base="docs")
        old = enb.config.options.report_dir
        try:
            enb.config.options.report_dir = "docs"
            self.assertEqual(["mine"], enb.reports.run_report_names(self.root))
        finally:
            enb.config.options.report_dir = old


class TestStageManifests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "the stages run in a container, so enb run is not supported on Windows")
    def test_the_manifests_of_the_stages_get_the_paths_of_the_host(self):
        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, project.MANIFESTS_FOLDER)
            os.makedirs(folder)
            plot = dict(title="t", name="t", plot_type="Scatter", analyzer="A", columns="a vs b", group_by=None, stage="s1_x",
                        stage_number="1", figures=[dict(title="t", pdf="/work/output/s1_x/t.pdf")], tables=[])
            with open(os.path.join(folder, "s1_x.py.json"), "w") as file:
                json.dump(dict(project="p", project_root="/work", date="d", settings={}, tables=[], plots=[plot]), file)
            manifest = project._manifest_from_stages(root, [(1, "s1_x.py"), (2, "s2_y.py")])  # s2 wrote none
            self.assertEqual(os.path.join(root, "output/s1_x/t.pdf"), manifest["plots"][0]["figures"][0]["pdf"])
            self.assertEqual(os.path.basename(root), manifest["project"])
            self.assertEqual(os.path.abspath(root), manifest["project_root"])
            self.assertIsNone(project._manifest_from_stages(root, [(2, "s2_y.py")]))

    def test_the_stages_are_told_where_to_write_theirs(self):
        commands = project.run_commands("/tmp/p", [(1, "s1_a.py")], "podman")
        self.assertIn(f"{enb._stages.REPORT_MANIFEST_ENV}=/work/.enb/manifests/s1_a.py.json", commands[1])


class TestStageWritesManifest(unittest.TestCase):
    def test_a_stage_run_by_enb_run_tells_what_it_produced_and_without_the_variable_it_does_not(self):
        import test_report
        with tempfile.TemporaryDirectory(prefix="enb_manifest_") as tmp:
            os.makedirs(os.path.join(tmp, "datasets", "raw"))
            for index in range(3):
                with open(os.path.join(tmp, "datasets", "raw", f"f{index}.raw"), "wb") as file:
                    file.write(os.urandom(100 + index))
            with open(os.path.join(tmp, "s0_experiment.py"), "w") as file:
                file.write(guard(test_report.STAGE.replace('"mask*/*.raw"', '"raw/*.raw"')))
            manifest = os.path.join(tmp, ".enb", "manifests", "s0_experiment.py.json")
            result = test_report.run_python(tmp, "s0_experiment.py")
            self.assertEqual(0, result.returncode, result.stdout[-800:] + result.stderr[-800:])
            self.assertFalse(os.path.exists(manifest))
            result = test_report.run_python(tmp, "s0_experiment.py", env={enb._stages.REPORT_MANIFEST_ENV: manifest})
            self.assertEqual(0, result.returncode, result.stdout[-800:] + result.stderr[-800:])
            with open(manifest) as file:
                told = json.load(file)
            self.assertEqual(["experiment:scatter_size_vs_half_by_kind", "experiment:halves"],
                             [p["key"] for p in told["plots"]])


class TestReportsBox(unittest.TestCase):
    def box(self):
        stages = [dict(label="1", state="done", seconds=3.0, name="data", description=None, fraction=1.0),
                  dict(label="2", state="done", seconds=65.0, name="compress", description=None, fraction=1.0)]
        return _runbox.ReportsBox("/tmp/p", stages, ["paper", "slides", "summary"])

    def test_the_box_has_the_stages_done_and_a_row_for_each_report(self):
        box = self.box()
        result = enb.reports.ReportResult(name="paper", folder="/tmp/p/report/paper", pdfs=["/tmp/p/report/paper/main.pdf"])
        box.event("paper", "done", dict(result=result, seconds=12.0))
        box.event("slides", "running", dict(previous=20.0))
        box.event("summary", "up to date", dict(result=enb.reports.ReportResult(
            name="summary", folder="/tmp/p/report/summary", status="up to date", pdfs=["/tmp/p/report/summary/main.pdf"])))
        text = _console.boxes.box_text(box.data, 110)
        for expected in ("compress", "Reports", "paper", os.path.join("report", "paper", "main.pdf"), "slides", "building",
                         "up to date: " + os.path.join("report", "summary", "main.pdf")):
            self.assertIn(expected, text)
        self.assertNotIn("Current stage", text)


if __name__ == '__main__':
    unittest.main()


class TestInstallInfo(unittest.TestCase):
    def test_running_tree_wins_over_the_installed_one(self):
        """With enb installed (editable) from one tree and run from another (PYTHONPATH), the container gets the running one."""
        import json
        import unittest.mock
        import enb
        from enb._cli import project

        class Dist:
            version = "0"

            @staticmethod
            def read_text(name):
                return json.dumps(dict(url="file:///somewhere/else/enb", dir_info=dict(editable=True)))

        with unittest.mock.patch("importlib.metadata.distribution", return_value=Dist()):
            info = project._enb_install_info()
        self.assertEqual("source", info["mode"])
        self.assertEqual(os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__))), info["source_root"])


class TestReportsAsLastStage(unittest.TestCase):
    def test_the_reports_are_the_last_scheduled_stage_and_the_run_continues(self):
        from enb._console import plan
        with tempfile.TemporaryDirectory() as root:
            for name in ("s0_a.py", "s1_b.py"):
                with open(os.path.join(root, name), "w", encoding="utf-8") as file:
                    file.write('"""Does it."""\n')
            environ = {plan.STAGES_VARIABLE: "s0_a.py,s1_b.py", plan.STAGE_VARIABLE: "s1_b.py"}
            argv0 = os.path.join(root, "s1_b.py")
            self.assertEqual(["0", "1"], [stage["label"] for stage in plan.stage_plan(environ, argv0)])
            self.assertFalse(plan.run_continues(environ, argv0))  # the last stage, no reports: its box ends the run
            environ[plan.REPORTS_FOLLOW_VARIABLE] = "1"
            stages = plan.stage_plan(environ, argv0)
            self.assertEqual(["0", "1", plan.REPORTS_LABEL], [stage["label"] for stage in stages])
            self.assertEqual(plan.SCHEDULED, stages[-1]["state"])
            self.assertTrue(plan.run_continues(environ, argv0))  # the box of the run is the one with the reports
