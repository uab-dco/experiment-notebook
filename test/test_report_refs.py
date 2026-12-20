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
        self.assertEqual(2, text.count("![](../../../plots/ratio.pdf)"))  # a figure is only the image
        self.assertIn("\\input{../../../analysis/ratio.tex}", text)
        self.assertNotIn("\\begin{table}", text)  # and a table without caption is not a float
        self.assertIn("\\begin{center}", text)
        captions = refs.resolve_markdown("{{gallery perf:ratio}}\n{{figure perf:ratio | My caption, with [brackets]}}\n"
                                         "{{table perf:ratio|Mine}}", project.manifest["plots"], project.root, base)
        self.assertIn("![Ratio vs time](../../../plots/ratio.pdf)", captions)  # the gallery has the title of the plot
        self.assertIn(r"![My caption, with \[brackets\]](../../../plots/ratio.pdf)", captions)
        self.assertIn("\\begin{table}[htbp]\\centering\\caption{Mine}", captions)
        project.source("c.md", "{{figure perf:ratio | A caption}}\n")
        self.assertEqual(["perf:ratio"], [f.reference for f in refs.find_references(project.folder) if f.path.endswith("c.md")])
        self.assertTrue(text.endswith("OV"))
        html = refs.resolve_markdown("{{table perf:ratio}}", project.manifest["plots"], project.root, base, html=True)
        self.assertIn("<!-- table", html)
        with self.assertRaises(keys.ReferenceError):
            refs.resolve_markdown("{{plot perf:nothing}}", project.manifest["plots"], project.root, base)

    def test_the_scanner_reads_options_with_brackets_braces_and_commands_and_skips_your_own_macros(self):
        calls = refs.latex_calls(r"""\enbfigure[caption={Ratio [dB], see \cite[p.~3]{x}},width=3cm]{perf:ratio}
\enbplot{a:b} \enbtable [ caption = {T} ] { c:d }
\newcommand{\myfig}[1]{\enbfigure[width=1cm]{#1}} \enbfigures{x:y} \enbtabular{*}""")
        self.assertEqual([("figure", "perf:ratio"), ("plot", "a:b"), ("table", " c:d "), ("tabular", "*")],
                         [(macro, reference) for macro, _, reference in calls])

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
                                   "\\enbfigure[width=5cm,caption={Chosen \\enbtitle}]{perf:ratio_vs_time}\n"
                                   "\\enbtable[caption={Own caption of \\enbtitle}]{perf:ratio}\n\\enbtable{perf:b}\n"
                                   "\\enbfigure{perf:b}\n\\enbplot{perf:b}\n\\end{document}\n")
        result, = enb.reports.build_report("mine", manifest=project.manifest, project_root=project.root)
        self.assertTrue(result.ok, result.messages)
        self.assertEqual(1, len(result.pdfs), result.messages)
        text = subprocess.run(["pdftotext", result.pdfs[0], "-"], capture_output=True, text=True, check=False).stdout \
            if shutil.which("pdftotext") else "Figure 1: Chosen Ratio vs time Table 1: Own caption of Ratio (table)"
        self.assertIn("Figure 1: Chosen Ratio vs time", text)
        self.assertIn("Table 1: Own caption of Ratio (table)", text)
        # without caption= they are the image and the table, no floats: nothing else is numbered
        self.assertNotIn("Figure 2", text)
        self.assertNotIn("Table 2", text)

    @unittest.skipUnless(HAS_LATEX and shutil.which("pdftotext"), "needs pdflatex and pdftotext")
    def test_the_options_of_the_macros_are_read_as_keys(self):
        project = Project(self)
        project.source("main.tex", "\\documentclass{article}\n\\input{_generated/enbplots}\n\\begin{document}\n"
                                   "\\enbfigure[caption=Plain caption, width=3cm]{perf:b}\n"
                                   "\\enbfigure[caption = {Spaces around}]{perf:b}\n"
                                   "\\enbfigure[caption={First},caption={Second wins}]{perf:b}\n"
                                   "\\enbfigure[caption={Ratio [dB], and \\cite[p.~3]{x}}]{perf:b}\n"
                                   "\\enbfigure[caption={}]{perf:b}\n"
                                   "\\enbgallery[caption={Mine}]{perf:b}\n"
                                   "\\enbplot[caption={Alias}]{perf:b}\n"
                                   "\\enbfigure[label=mylab,caption={Labelled}]{perf:b} See Figure~\\ref{mylab}.\n"
                                   "\\enbtable[caption={Table, with comma}]{perf:ratio}\n\\end{document}\n")
        result, = enb.reports.build_report("mine", manifest=project.manifest, project_root=project.root)
        self.assertTrue(result.ok, result.messages)
        text = subprocess.run(["pdftotext", result.pdfs[0], "-"], capture_output=True, text=True, check=False).stdout
        for caption in ("Plain caption", "Spaces around", "Second wins", "Ratio [dB], and", "Mine", "Alias", "Labelled",
                        "Table, with comma"):
            self.assertIn(caption, text)
        self.assertNotIn("First", text)  # the last caption wins
        self.assertIn("Figure 8", text)  # the empty caption also makes a float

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


class TestRobustness(unittest.TestCase):
    """References written in several lines, kinds that contradict the macro, file names with characters that LaTeX, Markdown
    or a URL read as something else, and figures of different stages with the same file name."""

    def odd_project(self):
        """A project with two figures of the same file name in different folders and a figure and a table with `%`, `#`, `&`
        and spaces in their names, as the `name=` of a plot can give them."""
        project = Project(self)
        folder = os.path.join(project.root, "output", "s1 x")
        os.makedirs(folder)
        twin, odd, odd_tex = (os.path.join(folder, name) for name in ("ratio.pdf", "50% & #1_a.pdf", "50% & #1_a.tex"))
        shutil.copy(project.pdf, twin)
        shutil.copy(project.pdf, odd)
        shutil.copy(project.tex, odd_tex)
        project.manifest["plots"] += [
            dict(title="Twin", name="twin", plot_type="Scatter", analyzer="TwoNumericAnalyzer", columns="a vs b", group_by=None,
                 stage="other", stage_number="3", figures=[dict(title="Twin", pdf=twin)], tables=[]),
            dict(title="50% of *a_b* [x] & #1", name="odd", plot_type="Histogram", analyzer="ScalarNumericAnalyzer",
                 columns="a", group_by=None, stage="other", stage_number="3",
                 figures=[dict(title="50% of *a_b* [x] & #1", pdf=odd)], tables=[dict(title="Odd (table)", tex=odd_tex)])]
        keys.assign_keys(project.manifest["plots"])
        return project

    def test_a_reference_written_in_several_lines_is_found(self):
        project = Project(self)
        project.source("main.tex", "Text\n\\enbfigure[width=3cm]\n  {perf:ratio\n  }\n% \\enbplot{\n\\enbplot{perf:b}\n")
        project.source("notes.md", "A\n{{figure\n   perf:ratio }}\n")
        self.assertEqual([("main.tex", 2, "perf:ratio"), ("main.tex", 6, "perf:b"), ("notes.md", 2, "perf:ratio")],
                         [(os.path.basename(f.path), f.line, f.reference) for f in refs.find_references(project.folder)])

    def test_a_kind_that_contradicts_the_macro_is_an_error(self):
        project = Project(self)
        project.source("main.tex", "\\enbfigure{perf:ratio@table}\n\\enbtable{perf:ratio@figure}\n\\enbtable{perf:ratio@table}\n"
                                   "\\enbplot{perf:ratio@figure}\n")
        found = refs.problems(project.folder, project.manifest["plots"])
        self.assertEqual([("error", "main.tex:1"), ("error", "main.tex:2")],
                         [(severity, text.split(": ")[0].split("/")[-1]) for severity, text in found])
        self.assertIn("asks for the table", found[0][1])

    def test_the_figures_of_a_plot_with_several_have_different_labels(self):
        project = Project(self)
        shutil.copy(project.pdf, os.path.join(project.root, "plots", "missing.pdf"))
        text = refs.latex_text(project.manifest["plots"], ["perf:*"], project.root)
        self.assertIn("{performance-b_hist-b}", text)
        self.assertIn("{performance-b_hist-b_2}", text)
        self.assertIn("{performance-ratio_vs_time}", text)  # a plot with one figure: the key, as it was

    def test_names_that_differ_only_in_replaced_characters_get_different_copies(self):
        project = Project(self)
        for name in ("a b.pdf", "a_b.pdf"):
            shutil.copy(project.pdf, os.path.join(project.root, "plots", name))
        project.manifest["plots"][0]["figures"] = [dict(title=name, pdf=os.path.join(project.root, "plots", name), id=str(i))
                                                   for i, name in enumerate(("a b.pdf", "a_b.pdf"))]
        project.source("main.tex", "\\input{_generated/enbplots}\\enbgallery{perf:ratio}\n")
        refs.write_latex(project.folder, project.manifest["plots"], project.root)
        self.assertEqual(["a_b.pdf", "a_b_2.pdf"],
                         sorted(os.listdir(os.path.join(project.folder, "_generated", "files", "plots"))))

    def test_a_markdown_report_gets_no_latex_files(self):
        project = Project(self)
        project.source("a.md", "{{figure perf:ratio}}\n")
        result, = enb.reports.build_report("mine", manifest=project.manifest, project_root=project.root, compile_pdf=False)
        self.assertTrue(result.ok)
        self.assertEqual(["a.html.md", "a.md"],  # (and `img`, with the figures as SVG, if they can be converted)
                         sorted(set(os.listdir(os.path.join(project.folder, "_generated"))) - {"img"}))

    def test_markdown_images_have_safe_destinations_and_plain_captions(self):
        project = self.odd_project()
        base = os.path.join(project.folder, "_generated")
        text = refs.resolve_markdown("{{gallery other:odd}}\n\n{{frames other:odd}}\n\n{{table other:odd}}",
                                     project.manifest["plots"], project.root, base, run_folder=project.folder)
        self.assertIn(r"![50% of \*a\_b\* \[x\] \& #1](../../../output/s1%20x/50%25%20%26%20%231_a.pdf)", text)
        self.assertIn("## 50% of \\*a\\_b\\* \\[x\\] \\& #1\n", text)
        # The table is read by LaTeX, from the folder where pandoc runs, with its special characters written for it
        self.assertIn(r"\input{../../output/s1 x/50\enbpathchar{p} \enbpathchar{a} \enbpathchar{h}1_a.tex}", text)
        self.assertIn(refs.PATH_MACROS, text)
        plain = refs.resolve_markdown("{{table perf:ratio}}", project.manifest["plots"], project.root, base)
        self.assertNotIn("enbpathchar", plain)

    @unittest.skipUnless(HAS_LATEX and shutil.which("pdftocairo"), "needs pdflatex and pdftocairo")
    def test_figures_with_the_same_file_name_are_different_images_in_html_and_old_ones_are_removed(self):
        project = self.odd_project()
        project.source("a.md", "{{figure perf:ratio}}\n\n{{figure other:twin}}\n\n{{figure other:odd}}\n")
        images = os.path.join(project.folder, "_generated", "img")
        refs.write_markdown(project.folder, project.manifest["plots"], project.root)
        self.assertEqual(["output__s1_x__50_____1_a.svg", "output__s1_x__ratio.svg", "plots__ratio.svg"],
                         sorted(os.listdir(images)))
        html = project.read(os.path.join(project.folder, "_generated", "a.html.md"))
        self.assertIn("(img/plots__ratio.svg)", html)
        self.assertIn("(img/output__s1_x__ratio.svg)", html)
        project.source("a.md", "{{figure other:twin}}\n")
        refs.write_markdown(project.folder, project.manifest["plots"], project.root)
        self.assertEqual(["output__s1_x__ratio.svg"], os.listdir(images))

    def test_paths_for_latex(self):
        self.assertEqual("../../output/s1 x/a_b.pdf", refs.latex_path("../../output/s1 x/a_b.pdf"))
        self.assertFalse(refs.needs_path_macros("../../output/s1 x/a_b.pdf"))
        self.assertEqual(r"50\enbpathchar{p}\enbpathchar{h}\enbpathchar{a}\enbpathchar{d}\enbpathchar{t}\enbpathchar{c}.pdf",
                         refs.latex_path("50%#&$~^.pdf"))
        self.assertTrue(refs.needs_path_macros("a#b.pdf"))

    @unittest.skipUnless(HAS_LATEX, "pdflatex is not installed")
    def test_the_default_documents_compile_with_special_characters_in_the_file_names(self):
        project = self.odd_project()
        for name in ("default_report", "default_slides"):
            folder = os.path.join(project.root, "report", name)
            context = enb.reports.ReportContext(project.manifest, project.root, name, folder)
            text = enb.reports.default_report_tex(context) if name == "default_report" else enb.reports.default_slides_tex(context)
            self.assertIn(refs.PATH_MACROS, text)
            result, = enb.reports.build_report(name, manifest=project.manifest, project_root=project.root)
            self.assertTrue(result.ok and result.pdfs, result.messages)
        # Nothing is added to the documents of a project whose files have ordinary names
        plain = Project(self)
        context = enb.reports.ReportContext(plain.manifest, plain.root, "default_report", plain.folder)
        self.assertNotIn("enbpathchar", enb.reports.default_report_tex(context) + enb.reports.default_slides_tex(context))

    @unittest.skipUnless(HAS_LATEX, "pdflatex is not installed")
    def test_a_table_keeps_its_size_unless_it_is_wider_than_the_line(self):
        project = Project(self)
        wide = os.path.join(project.root, "analysis", "wide.tex")
        project.write(wide, "\\begin{tabular}{" + "l" * 30 + "}" + " & ".join(["column"] * 30) + "\\\\\\end{tabular}")
        project.manifest["plots"][1]["tables"] = [dict(title="Wide", tex=wide)]
        project.source("main.tex", "\\documentclass{article}\n\\input{_generated/enbplots}\n\\begin{document}\n"
                                   "\\enbtable{perf:ratio}\n\\enbtable{perf:b}\n\\end{document}\n")
        result, = enb.reports.build_report("mine", manifest=project.manifest, project_root=project.root)
        self.assertTrue(result.ok and result.pdfs, result.messages)
        generated = project.read(os.path.join(project.folder, "_generated", "enbplots.tex"))
        self.assertIn(r"\enb@fit{\input", generated)
        self.assertNotIn(r"\resizebox{\linewidth}{!}{\input", generated)

    def test_a_reference_to_a_plot_told_apart_only_by_its_order_is_warned(self):
        project = Project(self)
        twin = dict(project.manifest["plots"][0], name=None)
        project.manifest["plots"][0]["name"] = None
        project.manifest["plots"].append(twin)
        keys.assign_keys(project.manifest["plots"])
        project.source("main.tex", "\\enbfigure{perf:scatter_a_vs_b_2}\n\\enbgallery{perf:scatter*}\n\\enbplot{perf:b_hist/b}\n")
        found = refs.problems(project.folder, project.manifest["plots"])
        self.assertEqual([("warning", "main.tex:1")], [(severity, text.split(": ")[0].split("/")[-1]) for severity, text in found])
        self.assertIn("give the plot a `name=`", found[0][1])

    def test_the_files_found_on_disk_can_be_chosen_by_their_names(self):
        project = Project(self)
        plots = enb.reports.scan_manifest(project.root)["plots"]
        self.assertEqual(["files:plots"], [plot["key"] for plot in plots])
        self.assertEqual(["b", "ratio"], keys.variants_of(plots[0]))
        chosen, = keys.resolve("files:plots/ratio", plots)
        self.assertEqual([project.pdf], keys.files_of(chosen, "figure", "ratio"))

    def test_checking_a_report_that_does_not_exist_is_an_error(self):
        project = Project(self)
        lines, ok = enb.reports.check_reports(project.root, project.manifest, ["nothing_here"])
        self.assertFalse(ok)
        self.assertIn("there is no folder", lines[0])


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