#!/usr/bin/env python3
"""Tests of the report kits (enb._report_kits), `enb report new/kits` and the docs container (enb._docs_image)."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/19"

import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from test_all import options  # pylint: disable=unused-import

import enb
import enb.reports
from enb import _docs_image, _report_kits as kits
from test_report_refs import Project, HAS_LATEX

HAS_PANDOC = shutil.which("pandoc") is not None


class TestKits(unittest.TestCase):
    def setUp(self):
        self.config = tempfile.mkdtemp(prefix="enb_cfg_")
        self.addCleanup(shutil.rmtree, self.config, True)
        patcher = mock.patch.object(enb, "user_config_dir", self.config)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_kits_of_enb_are_listed_with_their_kind_and_format(self):
        found = {k.name: k for k in kits.list_kits()}
        self.assertEqual({"report-latex", "report-md", "slides-beamer", "slides-md", "paper-ieee", "paper-ieee-conf",
                          "paper-acm", "paper-elsevier", "paper-arxiv"}, set(found))
        self.assertEqual(("slides", "markdown"), (found["slides-md"].kind, found["slides-md"].format))
        self.assertIn("pdf", found["report-md"].outputs)
        self.assertEqual(len(found), len(kits.kit_lines()))

    def test_a_kit_of_the_user_hides_one_of_enb_and_a_folder_can_be_a_kit(self):
        mine = os.path.join(kits.user_kits_folder(), "report-latex")
        os.makedirs(mine)
        with open(os.path.join(mine, "doc.tex"), "w") as file:
            file.write("\\documentclass{article}\\begin{document}@@title@@\\end{document}")
        found = {k.name: k for k in kits.list_kits()}
        self.assertEqual(("user", "doc.tex"), (found["report-latex"].source, found["report-latex"].main))
        folder_kit = kits.find_kit(mine)
        self.assertEqual("folder", folder_kit.source)
        with self.assertRaises(ValueError) as caught:
            kits.find_kit("no-such-kit")
        self.assertIn("report-md", str(caught.exception))

    def test_new_report_copies_substitutes_and_writes_report_ini(self):
        project = Project(self)
        folder = kits.new_report(kits.find_kit("slides-md"), "talk", project.root, title='Rate & "q"', authors="A. B")
        with open(os.path.join(folder, "slides.md"), encoding="utf-8") as file:
            text = file.read()
        self.assertIn('title: "Rate & \\"q\\""', text)
        self.assertNotIn("@@", text)
        self.assertFalse(os.path.exists(os.path.join(folder, "kit.ini")))
        settings = kits.read_report_ini(folder)
        self.assertEqual(("slides-md", "markdown", "slides.md"), (settings["kit"], settings["format"], settings["main"]))
        latex = kits.new_report(kits.find_kit("report-latex"), "rep", project.root, title="Rate & q_1")
        with open(os.path.join(latex, "style", "style.tex"), encoding="utf-8") as file:
            self.assertIn(r"Rate \& q\_1", file.read())
        with self.assertRaises(ValueError):
            kits.new_report(kits.find_kit("report-md"), "talk", project.root)  # exists
        with self.assertRaises(ValueError):
            kits.new_report(kits.find_kit("report-md"), "list", project.root)  # a command, not a name

    def test_no_kit_names_enb(self):
        for kit in kits.list_kits():
            for base, _, files in os.walk(kit.folder):
                for name in files:
                    with open(os.path.join(base, name), encoding="utf-8") as file:
                        self.assertNotIn("enb report", file.read().replace("`enb report list`", "")
                                         .replace("`enb report` ", ""), os.path.join(base, name))

    def build(self, kit_name, tools="auto"):
        project = Project(self)
        folder = kits.new_report(kits.find_kit(kit_name), "doc", project.root, title="T", authors="A")
        result, = enb.reports.build_report("doc", manifest=project.manifest, project_root=project.root, tools=tools)
        return project, folder, result

    @unittest.skipUnless(HAS_LATEX and shutil.which("latexmk"), "LaTeX is not installed")
    def test_the_latex_kits_build_on_the_host(self):
        for kit_name in ("report-latex", "slides-beamer", "paper-ieee", "paper-ieee-conf", "paper-elsevier",
                         "paper-arxiv"):
            with self.subTest(kit=kit_name):
                _, folder, result = self.build(kit_name, "host")
                self.assertTrue(result.ok, result.messages)
                self.assertEqual(1, len(result.pdfs), result.messages)
                self.assertTrue(os.path.getsize(result.pdfs[0]) > 1000)

    @unittest.skipUnless(HAS_LATEX and HAS_PANDOC, "LaTeX and pandoc are not installed")
    def test_the_markdown_kits_build_pdf_and_html(self):
        for kit_name in ("report-md", "slides-md"):
            with self.subTest(kit=kit_name):
                _, folder, result = self.build(kit_name, "host")
                self.assertTrue(result.ok, result.messages)
                self.assertEqual(1, len(result.pdfs), result.messages)
                self.assertTrue(any(f.endswith(".html") for f in result.files), result.messages)


    @unittest.skipUnless(HAS_LATEX and HAS_PANDOC and shutil.which("pdfinfo"), "LaTeX, pandoc and pdfinfo are not installed")
    def test_the_markdown_slides_have_a_slide_for_each_figure(self):
        project, folder, result = self.build("slides-md", "host")
        self.assertTrue(result.ok, result.messages)
        figures = sum(os.path.isfile(f["pdf"]) for plot in project.manifest["plots"] for f in plot["figures"])
        info = subprocess.run(["pdfinfo", result.pdfs[0]], capture_output=True, text=True, check=True).stdout
        pages = int([line.split()[-1] for line in info.splitlines() if line.startswith("Pages:")][0])
        self.assertGreaterEqual(pages, 2 + figures, info)  # the title, the overview and one for each figure

    @unittest.skipUnless(HAS_PANDOC, "pandoc is not installed")
    def test_a_markdown_output_that_fails_makes_the_report_fail_although_the_other_is_built(self):
        project = Project(self)
        folder = kits.new_report(kits.find_kit("report-md"), "doc", project.root, title="T", authors="A")
        ini = os.path.join(folder, "report.ini")
        text = Project.read(ini).replace("--pdf-engine=pdflatex", "--pdf-engine=not_a_latex_engine")
        Project.write(ini, text)
        result, = enb.reports.build_report("doc", manifest=project.manifest, project_root=project.root, tools="host")
        self.assertTrue(any(f.endswith(".html") for f in result.files), result.messages)
        self.assertEqual([], result.pdfs)
        self.assertEqual("failed" if HAS_LATEX else "written", result.status, result.messages)


class TestDocsImage(unittest.TestCase):
    def test_the_tag_is_the_hash_of_the_containerfile_and_the_definition_is_in_the_config_folder(self):
        self.assertRegex(_docs_image.image_tag(), r"^enb-docs:[0-9a-f]{12}$")
        self.assertEqual(os.path.join(enb.user_config_dir, "docs"), _docs_image.docs_folder())
        before = _docs_image.image_tag()
        with mock.patch.object(_docs_image, "CONTAINERFILE", _docs_image.CONTAINERFILE + "RUN true\n"):
            self.assertNotEqual(before, _docs_image.image_tag())

    def test_without_engine_there_is_an_error_that_says_what_to_install(self):
        with mock.patch.object(_docs_image, "find_engine", return_value=None):
            with self.assertRaises(_docs_image.DocsImageError) as caught:
                _docs_image.ensure_image()
        self.assertIn("apt install", str(caught.exception))

    def test_the_command_mounts_the_project_and_runs_in_the_folder_of_the_report(self):
        root = tempfile.mkdtemp(prefix="enb_docs_")
        self.addCleanup(shutil.rmtree, root, True)
        os.makedirs(os.path.join(root, "report", "x"))
        with mock.patch("subprocess.run") as run:
            _docs_image.run(["latexmk", "-pdf", "a.tex"], root, os.path.join(root, "report", "x"), "podman", "enb-docs:t")
        command = run.call_args[0][0]
        self.assertEqual(["podman", "run", "--rm"], command[:3])
        self.assertIn("--userns=keep-id", command)
        self.assertIn(f"{root}:/work", command)  # as it is: a private SELinux label (`:Z`) would break parallel builds
        self.assertEqual("label=disable", command[command.index("--security-opt") + 1])
        self.assertEqual("/work/report/x", command[command.index("-w") + 1])
        self.assertEqual(["enb-docs:t", "latexmk", "-pdf", "a.tex"], command[-4:])
        with self.assertRaises(_docs_image.DocsImageError):
            _docs_image.run(["x"], root, tempfile.gettempdir(), "podman", "t")

    def test_tools_are_chosen_on_the_host_if_they_are_there_and_in_the_container_otherwise(self):
        with mock.patch("shutil.which", return_value="/usr/bin/x"), mock.patch("subprocess.run") as run, \
                mock.patch.object(_docs_image, "run") as container:
            enb.reports.run_tool(["x"], "/tmp", "/tmp", "auto")
            self.assertTrue(run.called and not container.called)
        with mock.patch("shutil.which", return_value=None), mock.patch.object(_docs_image, "run") as container:
            enb.reports.run_tool(["x"], "/tmp", "/tmp", "auto")
            self.assertTrue(container.called)
            with self.assertRaises(enb.reports.ToolsUnavailable):
                enb.reports.run_tool(["x"], "/tmp", "/tmp", "host")
        with mock.patch("shutil.which", return_value="/usr/bin/x"), mock.patch.object(_docs_image, "run") as container:
            enb.reports.run_tool(["x"], "/tmp", "/tmp", "container")
            self.assertTrue(container.called)


if __name__ == '__main__':
    unittest.main()
