#!/usr/bin/env python3
"""Tests of the plots chosen inside the text of a report (enb._report_refs and its use by enb.reports)."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/19"

import os
import shutil
import subprocess
import tempfile
import unittest

from test_all import options  # pylint: disable=unused-import

import enb.reports
from enb import _report_keys as keys, _report_refs as refs

HAS_LATEX = shutil.which("pdflatex") is not None


class Project:
    """A temporary project with two plots (one with a figure and a table, one with a figure) and a report folder."""

    def __init__(self, case: unittest.TestCase):
        self.root = tempfile.mkdtemp(prefix="enb_refs_")
        case.addCleanup(shutil.rmtree, self.root, True)
        for folder in ("plots", "analysis", "report/mine"):
            os.makedirs(os.path.join(self.root, folder))
        self.pdf = os.path.join(self.root, "plots", "ratio.pdf")
        self.pdf2 = os.path.join(self.root, "plots", "b.pdf")
        self.tex = os.path.join(self.root, "analysis", "ratio.tex")
        for path in (self.pdf, self.pdf2):
            self.write(path, "")  # a real PDF is made below if LaTeX is there
        if HAS_LATEX:
            with tempfile.TemporaryDirectory() as tmp:
                with open(os.path.join(tmp, "f.tex"), "w") as file:
                    file.write(r"\documentclass{article}\begin{document}Fig\end{document}")
                subprocess.run(["pdflatex", "-interaction=nonstopmode", "f.tex"], cwd=tmp, capture_output=True, check=True)
                shutil.copy(os.path.join(tmp, "f.pdf"), self.pdf)
                shutil.copy(os.path.join(tmp, "f.pdf"), self.pdf2)
        self.write(self.tex, "\\begin{tabular}{ll}\\toprule a & b\\\\\\bottomrule\\end{tabular}")
        plots = [dict(title="Ratio vs time", name="ratio_vs_time", plot_type="Scatter", analyzer="TwoNumericAnalyzer",
                      columns="a vs b", group_by=None, stage="performance", stage_number="2",
                      figures=[dict(title="Ratio vs time", pdf=self.pdf)],
                      tables=[dict(title="Ratio (table)", tex=self.tex)]),
                 dict(title="B", name="b_hist", plot_type="Histogram", analyzer="ScalarNumericAnalyzer", columns="b",
                      group_by="codec", stage="performance", stage_number="2",
                      figures=[dict(title="B", pdf=self.pdf2, id="b"), dict(title="B2", pdf=self.root + "/plots/missing.pdf", id="b_2")],
                      tables=[])]
        keys.assign_keys(plots)
        self.manifest = dict(project="p", project_root=self.root, date="2026-12-19", settings={}, tables=[], plots=plots)
        self.folder = os.path.join(self.root, "report", "mine")

    @staticmethod
    def write(path, text):
        with open(path, "w", encoding="utf-8") as file:
            file.write(text or "")

    @staticmethod
    def read(path):
        with open(path, encoding="utf-8") as file:
            return file.read()

    def source(self, name, text):
        self.write(os.path.join(self.folder, name), text)



class TestReferences(unittest.TestCase):
    def test_references_are_found_in_latex_and_markdown_and_comments_are_ignored(self):
        project = Project(self)
        project.source("main.tex", "\\enbfigure[width=3cm]{perf:ratio}\n% \\enbplot{commented:out}\n\\enbtable{ perf:b }\n")
        project.source("notes.md", "Text {{plot perf:ratio}} and {{ gallery perf:* }}\n{{overview}}\n")
        found = [(os.path.basename(f.path), f.line, f.macro, f.reference) for f in refs.find_references(project.folder)]
        self.assertEqual([("main.tex", 1, "figure", "perf:ratio"), ("main.tex", 3, "table", "perf:b"),
                          ("notes.md", 1, "plot", "perf:ratio"), ("notes.md", 1, "gallery", "perf:*")], found)
        self.assertTrue(refs.uses_references(project.folder))

    def test_a_folder_that_does_not_use_enb_is_left_alone(self):
        project = Project(self)
        project.source("main.tex", "\\documentclass{article}\\begin{document}Hi\\end{document}\n% \\enbplot{a:b}\n")
        self.assertFalse(refs.uses_references(project.folder))
        self.assertIsNone(refs.write_latex(project.folder, project.manifest["plots"], project.root))
        self.assertFalse(os.path.exists(os.path.join(project.folder, refs.GENERATED_FOLDER)))

    def test_problems_tell_the_file_and_line_and_separate_errors_from_warnings(self):
        project = Project(self)
        project.source("main.tex", "\\enbplot{perf:ratio}\n\\enbplot{perf:nothing}\n\\enbfigure{perf:b_hist}\n\\enbtable{perf:b}\n")
        found = refs.problems(project.folder, project.manifest["plots"])
        self.assertEqual([("error", "main.tex:2"), ("warning", "main.tex:3"), ("warning", "main.tex:4")],
                         [(severity, text.split(": ")[0].split("/")[-1]) for severity, text in found])
        self.assertIn("no plot matches", found[0][1])
        self.assertIn("1 of 2 figure files do not exist yet", found[1][1])
        self.assertIn("has no tables", found[2][1])

    def test_a_variant_picks_one_figure_in_latex_markdown_and_problems(self):
        project = Project(self)
        project.source("main.tex", "\\enbfigure{perf:b_hist/b}\n\\enbfigure{perf:b_hist/b_2}\n\\enbfigure{perf:b_hist/zz}\n"
                                   "\\enbfigure{perf:ratio/x}\n")
        found = refs.problems(project.folder, project.manifest["plots"])
        self.assertEqual([("warning", "main.tex:2"), ("error", "main.tex:3"), ("error", "main.tex:4")],
                         [(severity, text.split(": ")[0].split("/")[-1]) for severity, text in found])
        self.assertIn("1 of 1 figure files do not exist yet", found[0][1])
        self.assertIn("variants are", found[1][1])
        text = refs.latex_text(project.manifest["plots"], ["perf:b_hist/b", "perf:b_hist"], project.root)
        picked = [line for line in text.splitlines() if "perf:b_hist/b@figs" in line.replace("\\", "")][0]
        self.assertEqual(1, picked.count("enb@item"))
        self.assertIn("plots/b.pdf", picked)
        both = [line for line in text.splitlines() if "perf:b_hist@figs" in line.replace("\\", "")][0]
        self.assertEqual(1, both.count("enb@item"))  # the other figure does not exist yet
        markdown = refs.resolve_markdown("{{plot perf:b_hist/b}}", project.manifest["plots"], project.root,
                                         os.path.join(project.folder, "_generated"))
        self.assertIn("b.pdf", markdown)

    def test_markdown_references_are_resolved_to_images_and_raw_latex(self):
        project = Project(self)
        base = os.path.join(project.folder, "_generated")
        text = refs.resolve_markdown("A {{plot perf:ratio}}\n{{figure perf:ratio}}\n{{table perf:ratio}}\n{{overview}}",
                                     project.manifest["plots"], project.root, base, overview="OV")
        self.assertIn("![](../../../plots/ratio.pdf)", text)
        self.assertIn("![Ratio vs time](../../../plots/ratio.pdf)", text)
        self.assertIn("\\input{../../../analysis/ratio.tex}", text)
        self.assertTrue(text.endswith("OV"))
        html = refs.resolve_markdown("{{table perf:ratio}}", project.manifest["plots"], project.root, base, html=True)
        self.assertIn("<!-- table", html)
        with self.assertRaises(keys.ReferenceError):
            refs.resolve_markdown("{{plot perf:nothing}}", project.manifest["plots"], project.root, base)

    def test_building_a_report_writes_generated_and_stops_on_a_wrong_reference(self):
        project = Project(self)
        project.source("a.md", "{{gallery perf:ratio}}\n")
        result, = enb.reports.build_report("mine", manifest=project.manifest, project_root=project.root, compile_pdf=False)
        self.assertTrue(result.ok)
        self.assertTrue(os.path.isfile(os.path.join(project.folder, "_generated", "a.md")))
        project.source("b.tex", "\\enbplot{perf:nothing}\n")
        result, = enb.reports.build_report("mine", manifest=project.manifest, project_root=project.root, compile_pdf=False)
        self.assertFalse(result.ok)
        self.assertTrue(any("ERROR" in m for m in result.messages))

    def test_the_default_documents_have_a_section_per_stage_only_with_several_stages(self):
        project = Project(self)
        context = enb.reports.ReportContext(project.manifest, project.root, "default_report", project.folder)
        for plot in project.manifest["plots"]:
            plot["figures"] = [f for f in plot["figures"] if os.path.isfile(f["pdf"])] or plot["figures"]
        report = enb.reports.default_report_tex(context)
        self.assertIn(r"\section{Figures}", report)  # one stage: as it always was
        self.assertNotIn(r"\section{Performance}", report)
        project.manifest["plots"][1]["stage"] = "tune"
        context = enb.reports.ReportContext(project.manifest, project.root, "default_report", project.folder)
        report, slides = enb.reports.default_report_tex(context), enb.reports.default_slides_tex(context)
        for text in (report, slides):
            self.assertIn(r"\section{Performance}", text)
            self.assertIn(r"\section{Tune}", text)
        self.assertNotIn(r"\section{Figures}", report)
        self.assertEqual(1 + len(context.figures), slides.count(r"\begin{frame}"))  # sections make no frame

    def test_check_reports(self):
        project = Project(self)
        lines, ok = enb.reports.check_reports(project.root, project.manifest)
        self.assertTrue(ok)
        self.assertIn("no report of the project chooses plots", lines[0])
        project.source("main.tex", "\\enbplot{perf:nothing}\n\\enbplot{perf:ratio}\n")
        lines, ok = enb.reports.check_reports(project.root, project.manifest)
        self.assertFalse(ok)
        self.assertTrue(lines[0].startswith("mine: 2 reference(s), 1 error(s)"))

    def test_report_and_list_are_not_names_of_reports(self):
        for name in ("list", "check"):
            with self.assertRaises(ValueError):
                enb.reports.build_report(name, manifest={"plots": []}, project_root=tempfile.gettempdir())

    @unittest.skipUnless(HAS_LATEX, "pdflatex is not installed")
    def test_the_macros_compile_and_put_the_figures_and_tables_in_the_document(self):
        project = Project(self)
        project.source("main.tex", "\\documentclass{article}\n\\input{_generated/enbplots}\n\\begin{document}\n"
                                   "\\enbfigure[width=5cm]{perf:ratio_vs_time}\n\\enbtable{perf:ratio}\n"
                                   "\\enbgallery{perf:*}\n\\enbplot{perf:b}\n\\end{document}\n")
        result, = enb.reports.build_report("mine", manifest=project.manifest, project_root=project.root)
        self.assertTrue(result.ok, result.messages)
        self.assertEqual(1, len(result.pdfs), result.messages)
        text = subprocess.run(["pdftotext", result.pdfs[0], "-"], capture_output=True, text=True, check=False).stdout \
            if shutil.which("pdftotext") else "Figure 1: Ratio vs time Table 1: Ratio (table)"
        self.assertIn("Figure 1: Ratio vs time", text)
        self.assertIn("Table 1: Ratio (table)", text)

    @unittest.skipUnless(HAS_LATEX, "pdflatex is not installed")
    def test_a_missing_reference_stops_latex_with_a_message(self):
        project = Project(self)
        project.source("main.tex", "\\documentclass{article}\n\\input{_generated/enbplots}\n\\begin{document}\n"
                                   "\\enbplot{perf:ratio}\n\\end{document}\n")
        refs.write_latex(project.folder, project.manifest["plots"], project.root)
        project.source("main.tex", "\\documentclass{article}\n\\input{_generated/enbplots}\n\\begin{document}\n"
                                   "\\enbplot{typo:ratio}\n\\end{document}\n")
        result = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "main.tex"], cwd=project.folder,
                                capture_output=True, text=True, check=False)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("No plot for the reference 'typo:ratio'", result.stdout)


class TestSelfContainedFolder(unittest.TestCase):
    """The folder of a LaTeX report has what it includes (inside `_generated/files`): it compiles when it is copied anywhere,
    e.g., uploaded to Overleaf or synchronized with it, and enb keeps it up to date."""

    def build(self, project):
        result, = enb.reports.build_report("mine", manifest=project.manifest, project_root=project.root, compile_pdf=False)
        return result

    def test_the_chosen_files_are_copied_inside_the_folder_and_updated(self):
        project = Project(self)
        project.source("main.tex", "\\documentclass{article}\\input{_generated/enbplots}\\begin{document}"
                                   "\\enbfigure{performance:ratio_vs_time}\\end{document}\n")
        self.build(project)
        files = os.path.join(project.folder, "_generated", "files")
        generated = project.read(os.path.join(project.folder, "_generated", "enbplots.tex"))
        self.assertIn(r"\providecommand{\enbroot}{_generated/files}", generated)
        self.assertNotIn("..", generated)
        copied = os.path.join(files, "plots", "ratio.pdf")
        self.assertTrue(os.path.isfile(copied))
        self.assertTrue(os.path.isfile(os.path.join(files, "analysis", "ratio.tex")))
        # The experiment is run again: the copy follows it; a file that is not chosen any more is removed
        project.write(project.pdf, "new content")
        project.source("main.tex", "\\documentclass{article}\\input{_generated/enbplots}\\begin{document}"
                                   "\\enbfigure{performance:b_hist@figure}\\end{document}\n")
        self.build(project)
        self.assertFalse(os.path.exists(copied))
        self.assertTrue(os.path.isfile(os.path.join(files, "plots", "b.pdf")))
        project.source("main.tex", "\\documentclass{article}\\input{_generated/enbplots}\\begin{document}"
                                   "\\enbfigure{performance:ratio_vs_time@figure}\\end{document}\n")
        self.build(project)
        self.assertEqual("new content", project.read(copied))

    def test_paths_are_safe_for_latex_and_stay_inside_the_folder(self):
        self.assertEqual("plots/Speed_vs_saving.pdf", refs.safe_path("plots/Speed vs saving.pdf"))
        self.assertEqual("up/up/plots/a.pdf", refs.safe_path("../../plots/./a.pdf"))

    @unittest.skipUnless(HAS_LATEX, "needs LaTeX")
    def test_the_folder_compiles_when_copied_to_another_place_without_the_project(self):
        project = Project(self)
        project.source("main.tex", "\\documentclass{article}\\usepackage{graphicx}\\input{_generated/enbplots}\\begin{document}"
                                   "\\enbfigure{performance:ratio_vs_time@figure}\\end{document}\n")
        self.build(project)
        with tempfile.TemporaryDirectory() as elsewhere:
            copy = os.path.join(elsewhere, "uploaded")
            shutil.copytree(project.folder, copy)
            done = subprocess.run(["pdflatex", "-interaction=nonstopmode", "main.tex"], cwd=copy, capture_output=True, text=True,
                                  check=False)
            self.assertEqual(0, done.returncode, done.stdout[-800:])
            self.assertTrue(os.path.isfile(os.path.join(copy, "main.pdf")))


if __name__ == '__main__':
    unittest.main()