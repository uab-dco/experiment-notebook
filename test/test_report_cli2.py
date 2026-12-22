#!/usr/bin/env python3
"""Tests of the report commands that go through one engine (`enb report build` is what `enb run` uses: incremental, with the
state in `.enb-built`), the strict parsing of `enb report` and `enb init`, the shorthand and the project root."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/20"

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

from test_all import options  # pylint: disable=unused-import

import enb
import enb.reports

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__)))
HAS_LATEX = bool(shutil.which("latexmk") or shutil.which("pdflatex"))
DOCUMENT = "\\documentclass{article}\\begin{document}%s\\end{document}\n"


def enb_cli(folder, *args):
    return subprocess.run([sys.executable, "-m", "enb", *args], cwd=folder, capture_output=True, text=True, timeout=300,
                          env=dict(os.environ, PYTHONPATH=ENB_ROOT, NO_COLOR="1"), check=False)


def write(folder, *path_and_text):
    *path, text = path_and_text
    full = os.path.join(folder, *path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as file:
        file.write(text)
    return full


class TestOneBuildEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def state(self, name="mine"):
        return enb.reports.read_built_state(os.path.join(self.folder, "report", name))

    @unittest.skipUnless(HAS_LATEX, "LaTeX is not installed")
    def test_build_is_incremental_writes_the_state_and_force_ignores_it(self):
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "a")
        result = enb_cli(self.folder, "report", "build", "--host", "mine")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual("built", self.state()["status"])
        self.assertTrue(self.state()["digest"])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "report", "mine", "main.pdf")))
        again = enb_cli(self.folder, "report", "build", "--host", "mine")
        self.assertIn("up to date", again.stdout)
        forced = enb_cli(self.folder, "report", "build", "--host", "--force", "mine")
        self.assertNotIn("up to date", forced.stdout)
        self.assertIn("main.pdf", forced.stdout)

    @unittest.skipUnless(HAS_LATEX, "LaTeX is not installed")
    def test_the_status_says_built_out_of_date_never_built_and_failed(self):
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "a")
        write(self.folder, "report", "other", "main.tex", DOCUMENT % "b")
        listing = enb_cli(self.folder, "report").stdout
        self.assertEqual(2, listing.count("never built"), listing)
        enb_cli(self.folder, "report", "build", "--host", "mine")
        listing = enb_cli(self.folder, "report").stdout
        self.assertRegex(listing, r"mine\s+your own\s+built \(PDF report/mine/main\.pdf\)")
        self.assertRegex(listing, r"other\s+your own\s+never built")
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "changed")
        self.assertRegex(enb_cli(self.folder, "report").stdout, r"mine\s+your own\s+out of date")
        # a document that does not compile is remembered as failed, until its sources change
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "\\undefinedmacro")
        result = enb_cli(self.folder, "report", "build", "--host", "mine")
        self.assertEqual(1, result.returncode)
        self.assertEqual("failed", self.state()["status"])
        self.assertRegex(enb_cli(self.folder, "report").stdout, r"mine\s+your own\s+failed")
        self.assertNotIn("up to date", enb_cli(self.folder, "report", "build", "--host", "mine").stdout)
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "fixed")
        self.assertRegex(enb_cli(self.folder, "report").stdout, r"mine\s+your own\s+out of date")
        self.assertEqual(0, enb_cli(self.folder, "report", "build", "--host", "mine").returncode)
        self.assertEqual("built", self.state()["status"])

    def test_the_old_state_file_without_a_status_is_still_read(self):
        folder = os.path.join(self.folder, "report", "mine")
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "a")
        write(self.folder, "report", "mine", "main.pdf", "pdf")
        manifest = dict(plots=[], tables=[])
        digest = enb.reports.inputs_digest("mine", self.folder, manifest)
        write(self.folder, "report", "mine", ".enb-built", json.dumps(dict(digest=digest, seconds=1, pdfs=["main.pdf"])))
        self.assertEqual(("built", [os.path.join(folder, "main.pdf")]), enb.reports.report_state("mine", self.folder, manifest))
        self.assertEqual((True, [os.path.join(folder, "main.pdf")]), enb.reports.is_up_to_date("mine", self.folder, manifest))

    def test_a_failed_state_is_never_up_to_date(self):
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "a")
        write(self.folder, "report", "mine", "main.pdf", "pdf")
        manifest = dict(plots=[], tables=[])
        enb.reports._write_built_state(  # pylint: disable=protected-access
            os.path.join(self.folder, "report", "mine"), enb.reports.inputs_digest("mine", self.folder, manifest), 1, [],
            status="failed")
        self.assertEqual(("failed", []), enb.reports.report_state("mine", self.folder, manifest))
        self.assertEqual((False, []), enb.reports.is_up_to_date("mine", self.folder, manifest))


class TestStrictCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.realpath(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_unknown_options_are_errors_for_report_and_init(self):
        for args in (("report", "-v"), ("report", "--version"), ("report", "list", "--bogus"),
                     ("report", "new", "report-latex", "zz", "--titel", "X"), ("init", "--bogus"), ("report", "--no-such")):
            result = enb_cli(self.folder, *args)
            self.assertEqual(2, result.returncode, args)
            self.assertIn("unrecognized arguments", result.stderr + result.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "report")))

    def test_a_flag_of_build_alone_is_a_build_but_the_unknown_ones_are_not(self):
        result = enb_cli(self.folder, "report", "--no-pdf")
        self.assertEqual(0, result.returncode)
        self.assertIn("nothing to build", result.stdout)

    def test_run_still_forwards_the_options_that_it_does_not_know(self):
        result = enb_cli(self.folder, "run", "--dry-run", "--some_script_option", "3")
        self.assertNotIn("unrecognized arguments", result.stderr + result.stdout)

    def test_an_unknown_word_is_an_error_with_a_suggestion_and_no_stage_runs(self):
        write(self.folder, "s1_marker.py", "open('ran', 'w').close()\n")
        write(self.folder, "report", "results", "main.tex", DOCUMENT % "a")
        for args, suggestion in ((("report", "lst"), "list"), (("report", "resutls"), "results"), (("report", "zzz"), None)):
            result = enb_cli(self.folder, *args)
            self.assertEqual(1, result.returncode, args)
            self.assertIn("unknown command or report", result.stdout)
            self.assertIn("Commands: new, build, list, check, kits, docs. Reports: results.", result.stdout)
            if suggestion:
                self.assertIn(f"did you mean {suggestion!r}", result.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "ran")))
        # a report of the project is the shorthand of build, with or without its folder prefix
        for word in ("results", "report/results"):
            self.assertEqual(0, enb_cli(self.folder, "report", "--no-pdf", word).returncode, word)
        os.remove(os.path.join(self.folder, "ran"))
        self.assertIn("unknown command or report", enb_cli(self.folder, "report", "nothere").stdout)
        self.assertIn("there is no report 'nothere'", enb_cli(self.folder, "report", "build", "nothere").stdout)
        self.assertIn("there is no report 'nothere'", enb_cli(self.folder, "report", "check", "nothere").stdout)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "ran")))  # the stages were not run to find it out

    def test_the_words_of_the_commands_and_names_with_spaces_are_not_names(self):
        for name in ("build", "help", "all", "list", "a b", "a\tb", "a\\b", "x/y"):
            with self.assertRaises(ValueError, msg=name):
                enb.reports.normalize_name(name)
            if "/" not in name and "\\" not in name:
                self.assertEqual(1, enb_cli(self.folder, "report", "new", "report-latex", name).returncode, name)
        self.assertEqual("report-latex_2", enb.reports.normalize_name("report-latex_2"))
        self.assertEqual("results", enb.reports.normalize_name("report/results"))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "report")))

    def test_a_filter_key_that_does_not_exist_says_which_ones_do(self):
        from enb import _report_keys
        for key in ("grp", "colour"):
            with self.assertRaises(_report_keys.ReferenceError) as context:
                _report_keys.parse_reference(f"perf:ratio[{key}=kind]")
            self.assertIn("unknown filter key", str(context.exception))
            self.assertIn("group, columns, type, analyzer, title", str(context.exception))
        # the old names are still read
        plot = dict(key="perf:ratio", stage="perf", title="t", group_by="codec", columns="a vs b", plot_type="Scatter",
                    figures=[], tables=[])
        for text in ("perf:ratio[group_by=codec]", "perf:ratio[column=a]", "perf:ratio[plot_type=scatter]",
                     "perf:ratio[group=codec,type=scatter,columns=b,analyzer=scat,title=T]"):
            self.assertEqual(["perf:ratio"], [p["key"] for p in _report_keys.resolve(text, [dict(plot, analyzer="Scatter")])], text)

    def test_the_cli_reports_a_wrong_filter_key(self):
        write(self.folder, "report", "results", "main.tex", DOCUMENT % "a")
        result = enb_cli(self.folder, "report", "list", "perf:*[grp=kind]")
        self.assertEqual(1, result.returncode)
        self.assertIn("unknown filter key 'grp'", result.stdout)


class TestProjectRoot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.realpath(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_the_root_is_the_first_folder_upward_with_report_or_stages(self):
        write(self.folder, "outer", "s1_a.py", "")
        deep = os.path.join(self.folder, "outer", "report", "mine", "sub")
        os.makedirs(deep)
        self.assertEqual(os.path.join(self.folder, "outer"), enb.reports.find_project_root(deep))
        write(self.folder, "outer", "inner", "report", "x", "main.tex", "")
        self.assertEqual(os.path.join(self.folder, "outer", "inner"),
                         enb.reports.find_project_root(os.path.join(self.folder, "outer", "inner", "report", "x")))
        self.assertEqual(os.path.join(self.folder, "outer"), enb.reports.find_project_root(os.path.join(self.folder, "outer")))

    def test_without_a_project_the_root_is_where_it_starts(self):
        nowhere = os.path.join(self.folder, "a", "b")
        os.makedirs(nowhere)
        with unittest.mock.patch("os.path.dirname", lambda path: path):  # the filesystem root is "reached" at once
            self.assertEqual(nowhere, enb.reports.find_project_root(nowhere))

    def test_the_commands_work_from_a_subfolder_of_the_project(self):
        write(self.folder, "report", "mine", "main.tex", DOCUMENT % "a")
        sub = os.path.join(self.folder, "report", "mine")
        listing = enb_cli(sub, "report")
        self.assertIn("project in " + self.folder, listing.stdout)
        self.assertRegex(listing.stdout, r"mine\s+your own\s+never built")
        self.assertEqual(0, enb_cli(sub, "report", "build", "--no-pdf", "mine").returncode)
        self.assertIn("1 reference", "1 reference " + enb_cli(sub, "report", "check").stdout)
        # a command that creates something uses the working dir as it is
        os.makedirs(os.path.join(self.folder, "elsewhere"))
        self.assertEqual(0, enb_cli(os.path.join(self.folder, "elsewhere"), "report", "new", "report-latex", "made").returncode)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "elsewhere", "report", "made", "main.tex")))


class TestInitUsesTheKits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.realpath(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def read(self, *path):
        with open(os.path.join(self.folder, *path), encoding="utf-8") as file:
            return file.read()

    def test_the_documents_of_init_are_those_of_the_kits(self):
        result = enb_cli(self.folder, "init", "p", "--title", "Study", "--authors", "A. B.")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        for name, kit_name, main in (("results", "report-latex", "main.tex"), ("slides", "slides-beamer", "slides.tex")):
            other = os.path.join(self.folder, "kit_" + name)
            os.makedirs(other)
            enb.reports._report_kits.new_report(enb.reports._report_kits.find_kit(kit_name), name, other,  # pylint: disable=protected-access
                                                title="Study", authors="A. B.")
            for entry in sorted(os.listdir(os.path.join(other, "report", name))):
                if entry != "report.ini" and os.path.isfile(os.path.join(other, "report", name, entry)):
                    self.assertEqual(self.read("kit_" + name, "report", name, entry),
                                     self.read("p", "report", name, entry), entry)
            self.assertIn("kit = " + kit_name, self.read("p", "report", name, "report.ini"))
        self.assertIn("A. B.", self.read("p", "report", "results", "style", "style.tex"))
        self.assertIn("A. B.", self.read("p", "report", "slides", "style", "style.tex"))
        self.assertIn("\\documentAuthors", self.read("p", "report", "results", "style", "enbreport.cls"))

    @unittest.skipUnless(HAS_LATEX and shutil.which("pdftotext"), "LaTeX or pdftotext is not installed")
    def test_the_authors_show_in_the_title_block_of_the_report(self):
        enb_cli(self.folder, "init", "p", "--authors", "Ada Lovelace")
        result = enb_cli(os.path.join(self.folder, "p"), "report", "build", "--host", "results")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        text = subprocess.run(["pdftotext", os.path.join(self.folder, "p", "report", "results", "main.pdf"), "-"],
                              capture_output=True, text=True, check=True).stdout
        self.assertIn("Ada Lovelace", text)

    def test_the_stage_text_names_a_key_that_exists(self):
        enb_cli(self.folder, "init", "p")
        text = self.read("p", "s1_experiment.py")
        self.assertIn("experiment:ratio_vs_variety", text)
        self.assertNotIn("size_vs_variety", text)
        for key in ("experiment:ratio_vs_variety", "experiment:size_hist"):
            self.assertIn(f'{key.split(":")[1]}"', text)  # the name= of the plot that makes that key

    def test_next_is_only_for_what_was_created_and_stage_scripts_are_warned_about(self):
        first = enb_cli(self.folder, "init", "p")
        self.assertIn("Next:", first.stdout)
        self.assertIn("report/results/main.pdf", first.stdout.replace("\\", "/"))
        self.assertNotIn("warning", first.stdout)
        second = enb_cli(self.folder, "init", "p")
        self.assertNotIn("Next:", second.stdout)
        self.assertIn("kept", second.stdout)
        # only the documents are new: no stage is promised
        os.remove(os.path.join(self.folder, "p", "report", "slides", "slides.tex"))
        shutil.rmtree(os.path.join(self.folder, "p", "report", "slides"))
        third = enb_cli(self.folder, "init", "p")
        self.assertIn("Next:", third.stdout)
        self.assertIn("report/slides/slides.pdf", third.stdout)
        self.assertNotIn("report/results/main.pdf", third.stdout)
        self.assertNotIn("s1_experiment.py", third.stdout.split("Next:")[1])
        # a folder that has stages of its own
        write(self.folder, "q", "s0_mine.py", "")
        fourth = enb_cli(self.folder, "init", "q")
        self.assertIn("warning: the folder already has stage scripts (s0_mine.py)", fourth.stdout)


class TestDocumentsAndGitignore(unittest.TestCase):
    def test_one_test_for_a_document_everywhere(self):
        from enb import _report_kits
        with tempfile.TemporaryDirectory() as tmp:
            texts = {"doc.tex": "  \\documentclass{article}\n", "late.tex": "\\usepackage{x}\n\n\\documentclass[a]{b}\n",
                     "comment.tex": "% \\documentclass{article}\n%\\documentclass{x}\n", "inline.tex": "\\newcommand{\\a}{b} \\documentclass\n",
                     "empty.tex": ""}
            for name, text in texts.items():
                write(tmp, name, text)
            self.assertEqual(["doc.tex", "late.tex"], enb.reports._document_sources(tmp))  # pylint: disable=protected-access
            self.assertEqual([name for name in sorted(texts) if name in ("doc.tex", "late.tex")],
                             [name for name in sorted(texts) if _report_kits.is_latex_document(os.path.join(tmp, name))])
            os.remove(os.path.join(tmp, "late.tex"))
            self.assertEqual(("doc.tex", "latex"), _report_kits._infer_main(tmp))  # pylint: disable=protected-access

    def test_every_new_report_ignores_the_state_file_and_only_latex_ignores_its_leftovers(self):
        from enb import _report_kits
        with tempfile.TemporaryDirectory() as tmp:
            for kit_name, latex in (("report-latex", True), ("slides-beamer", True), ("report-md", False), ("slides-md", False)):
                folder = _report_kits.new_report(_report_kits.find_kit(kit_name), kit_name, tmp)
                with open(os.path.join(folder, ".gitignore"), encoding="utf-8") as file:
                    lines = file.read().splitlines()
                self.assertIn(".enb-built", lines, kit_name)
                self.assertEqual(latex, "*.aux" in lines, kit_name)
                self.assertNotIn("_generated/", lines)

    def test_the_warnings_of_a_build_have_the_prefix_of_the_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(tmp, "report", "mine", "main.tex", "\\documentclass{article}\n\\input{_generated/enbplots}\n"
                  "\\begin{document}\n\\enbfigure{perf:ratio}\n\\end{document}\n")
            figure = os.path.join(tmp, "output", "ratio.pdf")
            manifest = dict(project="p", date="2026-12-20", settings={}, tables=[], plots=[dict(
                title="Ratio", key="perf:ratio", stage="perf", figures=[dict(title="r", pdf=figure)], tables=[])])
            result, = enb.reports.build_report("mine", manifest=manifest, project_root=tmp, compile_pdf=False)
            self.assertTrue(result.ok, result.messages)
            self.assertTrue(any(m.startswith("warning: ") and "do not exist yet" in m for m in result.messages), result.messages)


class TestHelpAndMessages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.realpath(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_the_help_of_report_and_list_explain_the_references(self):
        for args in (("report", "-h"), ("report", "list", "-h")):
            text = enb_cli(self.folder, *args).stdout
            self.assertIn("References", text)
            self.assertIn("[stage:]name[/variant][[k=v,...]]", text)
            for example in ("perf:ratio_vs_time", "perf:ratio_vs_time/ratio", "perf:*[type=line]"):
                self.assertIn(example, text)
            self.assertNotIn("@figure", text)
            self.assertNotIn("@table", text)

    def test_the_help_of_docs_names_its_choices(self):
        text = enb_cli(self.folder, "report", "docs", "-h").stdout
        for choice in ("status", "build", "remove"):
            self.assertIn(choice, text)

    def test_the_kits_come_with_the_folder_of_the_user_and_their_style_folder(self):
        text = enb_cli(self.folder, "report", "kits").stdout
        self.assertIn("your kits folder:", text)
        self.assertRegex(text, r"report-latex\s+report\s+latex\s+enb\s+style/")
        self.assertRegex(text, r"slides-md\s+slides\s+markdown\s+enb\s+style/")

    def test_the_message_after_new_names_the_style_folder_and_gives_an_example_of_the_format(self):
        latex = enb_cli(self.folder, "report", "new", "report-latex", "tex").stdout
        self.assertIn("report/tex/style/", latex.replace("report\\tex", "report/tex"))  # the separator of the system
        self.assertIn("\\enbfigure[caption={\\enbtitle}]{stage:plot}", latex)
        self.assertNotIn("{{figure", latex)
        markdown = enb_cli(self.folder, "report", "new", "report-md", "md").stdout.replace("\\", "/")
        self.assertIn("report/md/style/", markdown)
        self.assertIn("{{figure stage:plot}}", markdown)
        self.assertNotIn("\\enbfigure", markdown)
        self.assertIn("report build", enb_cli(self.folder, "-h").stdout)

    def test_a_long_example_has_its_description_on_its_own_line(self):
        import enb._cli.cli_help as cli_help
        import io
        import rich.console
        buffer = io.StringIO()
        console = rich.console.Console(file=buffer, width=70, highlight=False, color_system=None)
        long_command = "enb report new paper-ieee my_paper --authors 'A. B.'"
        console.print(cli_help.examples_renderable([("enb report build", "short one"), (long_command, "the description of it")]))
        lines = buffer.getvalue().splitlines()
        self.assertEqual("enb report build # short one", lines[0].rstrip())
        self.assertEqual(long_command, lines[1].rstrip())
        self.assertEqual("    # the description of it", lines[2].rstrip())


class TestKitStyleFolder(unittest.TestCase):
    def test_every_kit_keeps_its_styling_in_a_style_folder(self):
        from enb import _report_kits
        for kit in _report_kits.list_kits():
            if kit.source != "enb":
                continue
            with self.subTest(kit=kit.name):
                self.assertTrue(os.path.isdir(os.path.join(kit.folder, "style")), kit.name)
                self.assertTrue(os.listdir(os.path.join(kit.folder, "style")))
                loose = [f for f in os.listdir(kit.folder) if f.endswith((".cls", ".sty", ".css", ".latex"))
                         or f in ("style.tex", "header.tex")]
                self.assertEqual([], loose)

    def test_the_style_folder_is_copied_with_its_values_and_the_documents_are_the_only_documents(self):
        from enb import _report_kits
        with tempfile.TemporaryDirectory() as tmp:
            for kit_name in ("report-latex", "slides-beamer", "paper-ieee", "report-md", "slides-md"):
                kit = _report_kits.find_kit(kit_name)
                folder = _report_kits.new_report(kit, kit_name, tmp, title="My title", authors="Ada")
                self.assertTrue(os.path.isdir(os.path.join(folder, "style")), kit_name)
                texts = []
                for base, _, files in os.walk(folder):
                    for name in files:
                        if name.endswith((".tex", ".cls", ".md", ".latex", ".css")):
                            with open(os.path.join(base, name), encoding="utf-8", errors="replace") as file:
                                texts.append(file.read())
                self.assertNotIn("@@", "".join(texts))
                if kit.format == "latex":
                    self.assertEqual([kit.main], enb.reports._document_sources(folder), kit_name)  # pylint: disable=protected-access
                    with open(os.path.join(folder, kit.main), encoding="utf-8") as file:
                        self.assertNotIn("\\input{style}", file.read())


if __name__ == '__main__':
    unittest.main()
