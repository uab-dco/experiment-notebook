#!/usr/bin/env python3
"""Tests of `enb report` and enb.build_report: the default report and slides written from what a declarative project
produced (relative references, the marker line), the folders of the users (build.py, never overwritten), the command
line, the template that installs the editable skeletons and the checklist of `enb check`."""
__author__ = "Miguel Hernández-Cabronero"

import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

import enb
import enb.reports
from test_cli_help import enb_cli

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HAS_LATEX = shutil.which("latexmk") is not None or shutil.which("pdflatex") is not None

STAGE = """
import os
import enb

class T(enb.Table):
    def column_size(self, index, row):
        return os.path.getsize(index)

    def column_half(self, index, row):
        return row["size"] / 2

    def column_kind(self, index, row):
        return "mask" if "mask" in index else "scene"

data = enb.Dataset("datasets", cohorts={"scenes": "raw/*.raw", "masks": "mask*/*.raw"})
analysis = enb.Analysis(T())
analysis.plot(enb.analysis.Scatter("size", "half", group_by="kind"))
analysis.plot(enb.analysis.Histogram("half", name="halves"))
"""


def run_python(folder, *args, env=None):
    return subprocess.run([sys.executable, *args], cwd=folder, capture_output=True, text=True, timeout=900,
                          env=dict(os.environ, PYTHONPATH=ENB_ROOT, NO_COLOR="1", **(env or {})), check=False)


DEFAULTS = ("default_report", "default_slides")  # the generated documents, built when they are asked for


def enb_report(folder, *args):
    return run_python(folder, "-m", "enb", "report", *args)


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as file:
        return file.read()


class ProjectTestCase(unittest.TestCase):
    """A project with a stage script whose experiment was run once (shared by the tests, which only change report/)."""
    stage_name = "s0_experiment.py"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.folder = cls.tmp.name
        for name, size in (("raw/a.raw", 3000), ("raw/b.raw", 4000), ("mask1/m.raw", 1000), ("mask1/n.raw", 6000)):
            path = os.path.join(cls.folder, "datasets", name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as file:
                file.write(os.urandom(size))
        with open(os.path.join(cls.folder, cls.stage_name), "w", encoding="utf-8") as file:
            file.write(textwrap.dedent(STAGE))
        result = run_python(cls.folder, cls.stage_name)
        assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-1500:]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        shutil.rmtree(os.path.join(self.folder, "report"), ignore_errors=True)

    def path(self, *parts):
        return os.path.join(self.folder, "report", *parts)


class TestDefaultDocuments(ProjectTestCase):
    def test_report_and_slides_are_written_with_relative_references(self):
        result = enb_report(self.folder, "--no-pdf", *DEFAULTS)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr[-1500:])
        report = read(self.path("default_report", "report.tex"))
        slides = read(self.path("default_slides", "slides.tex"))
        for text in (report, slides):
            self.assertIn(enb.reports.MARKER, text.splitlines()[0])
            self.assertNotIn(self.folder, text)  # relative paths only
        # The figures of both plots, referenced from report/default_report/ (not copied)
        pdfs = re.findall(r"\\includegraphics\[[^\]]*\]\{([^}]*)\}", report)
        self.assertEqual(2, len(pdfs), pdfs)
        for reference in pdfs:
            self.assertTrue(reference.startswith("../../output/"), reference)
            self.assertTrue(os.path.isfile(os.path.normpath(self.path("default_report", reference))), reference)
        self.assertEqual(pdfs, re.findall(r"\\includegraphics\[[^\]]*\]\{([^}]*)\}", slides))
        self.assertFalse([n for n in os.listdir(self.path("default_report")) if n.endswith(".pdf")])
        # The analysis tables, the stored table with its rows and columns, the dataset, the plot names
        tables = re.findall(r"\\input\{([^}]*)\}", report)
        self.assertEqual(2, len(tables), tables)
        for reference in tables:
            self.assertTrue(os.path.isfile(os.path.normpath(self.path("default_report", reference))), reference)
        self.assertIn(r"T & 4 & ", report)
        self.assertIn("size, half, kind", report)
        self.assertIn("scenes 2, masks 2", report)
        self.assertIn(r"\subsection{halves}", report)
        self.assertIn(r"\begin{frame}{halves}", slides)
        self.assertIn("Half vs size, by kind", slides)
        # Slides: one figure per slide, no table, and no text but the title of the plot
        self.assertEqual(2, slides.count(r"\includegraphics"))
        self.assertNotIn(r"\input", slides)
        self.assertEqual(3, slides.count(r"\begin{frame}"))  # title slide and two figures
        self.assertTrue(os.path.isfile(self.path("default_report", "enbreport.cls")))

    def test_the_names_choose_what_is_built_and_unknown_names_fail(self):
        result = enb_report(self.folder, "--no-pdf", "default_slides")
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertTrue(os.path.isfile(self.path("default_slides", "slides.tex")))
        self.assertFalse(os.path.exists(self.path("default_report")))
        result = enb_report(self.folder, "--no-pdf", "no_such_report")
        self.assertEqual(1, result.returncode)
        self.assertIn("no_such_report", result.stdout)
        self.assertIn("default_report", result.stdout)  # the available ones are listed

    def test_running_again_refreshes_the_generated_files(self):
        enb_report(self.folder, "--no-pdf", *DEFAULTS)
        with open(self.path("default_slides", "slides.tex"), "a", encoding="utf-8") as file:
            file.write("% my edit\n")
        enb_report(self.folder, "--no-pdf", *DEFAULTS)
        self.assertNotIn("% my edit", read(self.path("default_slides", "slides.tex")))

    def test_without_the_marker_the_file_is_not_regenerated(self):
        enb_report(self.folder, "--no-pdf", *DEFAULTS)
        main = self.path("default_slides", "slides.tex")
        text = "\n".join(read(main).splitlines()[1:]).replace("Frankfurt", "Madrid") + "\n"
        with open(main, "w", encoding="utf-8") as file:
            file.write(text)
        result = enb_report(self.folder, "--no-pdf", *DEFAULTS)
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertEqual(text, read(main))
        self.assertIn("not rewritten", result.stdout)
        # the report, whose marker is still there, is regenerated
        self.assertIn(enb.reports.MARKER, read(self.path("default_report", "report.tex")))

    def test_the_class_of_the_report_is_never_overwritten(self):
        enb_report(self.folder, "--no-pdf", "default_report")
        cls_path = self.path("default_report", "enbreport.cls")
        with open(cls_path, "a", encoding="utf-8") as file:
            file.write("% my class\n")
        enb_report(self.folder, "--no-pdf", "default_report")
        self.assertIn("% my class", read(cls_path))

    def test_the_default_documents_are_the_checklist_items_to_build(self):
        env = {enb._stages.CHECK_ENV: "1"}
        result = run_python(self.folder, self.stage_name, env=env)
        self.assertIn("[?] no report or slides", result.stdout)
        self.assertIn("enb report", result.stdout)
        enb_report(self.folder, "--no-pdf", *DEFAULTS)
        result = run_python(self.folder, self.stage_name, env=env)
        self.assertIn("[ ] report/default_report/report.tex built (no PDF yet; run `enb report`)", result.stdout)
        self.assertIn("[ ] report/default_slides/slides.tex built (no PDF yet; run `enb report`)", result.stdout)
        for name, main in (("default_report", "report"), ("default_slides", "slides")):
            with open(self.path(name, main + ".pdf"), "wb") as file:
                file.write(b"%PDF")
        result = run_python(self.folder, self.stage_name, env=env)
        self.assertIn("[x] report/default_report/report.tex built (up to date)", result.stdout)
        # a figure that is newer than the PDF makes the document old
        for base, _, names in os.walk(os.path.join(self.folder, "output")):
            for name in names:
                if name.endswith(".pdf"):
                    os.utime(os.path.join(base, name), (4102444800, 4102444800))  # year 2100
        result = run_python(self.folder, self.stage_name, env=env)
        self.assertIn("[ ] report/default_report/report.tex built (its PDF is older than the source or the figures; "
                      "run `enb report`)", result.stdout)

    @unittest.skipUnless(HAS_LATEX, "LaTeX is not installed")
    def test_the_pdfs_are_built(self):
        result = enb_report(self.folder, *DEFAULTS)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr[-1500:])
        for name, main in (("default_report", "report"), ("default_slides", "slides")):
            pdf = self.path(name, main + ".pdf")
            self.assertTrue(os.path.isfile(pdf), result.stdout)
            with open(pdf, "rb") as file:
                self.assertTrue(file.read(5).startswith(b"%PDF"))
            self.assertIn(os.path.join("report", name, main + ".pdf"), result.stdout)
            self.assertEqual([], [n for n in os.listdir(self.path(name)) if n.endswith((".aux", ".log"))])

    def test_without_latex_the_tex_files_are_written_and_the_command_is_told(self):
        env = {"PATH": os.path.dirname(sys.executable)}  # no latexmk nor pdflatex
        result = subprocess.run([sys.executable, "-m", "enb", "report", "default_slides"], cwd=self.folder,
                                capture_output=True, text=True, timeout=900, check=False,
                                env=dict(os.environ, PYTHONPATH=ENB_ROOT, NO_COLOR="1", **env))
        if shutil.which("latexmk", path=env["PATH"]) or shutil.which("pdflatex", path=env["PATH"]):
            self.skipTest("LaTeX in the venv folder")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr[-1500:])
        self.assertTrue(os.path.isfile(self.path("default_slides", "slides.tex")))
        self.assertIn("latexmk -pdf slides.tex", result.stdout)


class TestUserDocuments(ProjectTestCase):
    def test_a_folder_with_a_build_py_is_run_with_the_context(self):
        os.makedirs(self.path("mine"))
        with open(self.path("mine", "build.py"), "w", encoding="utf-8") as file:
            file.write(textwrap.dedent("""
                import os

                def build(context):
                    lines = [f"title={context.title}", f"name={context.name}",
                             f"folder={os.path.basename(context.output_folder)}",
                             f"datasets={sorted(context.datasets.values())}"]
                    lines += [f"figure={f.title}|{f.relative_path}|{os.path.isfile(os.path.join(context.output_folder, f.relative_path))}"
                              for f in context.figures]
                    lines += [f"table={t.relative_path}" for t in context.tables]
                    lines += [f"data={t['name']}:{t['rows']}:{','.join(t['columns'])}" for t in context.data_tables]
                    with open(os.path.join(context.output_folder, "out.txt"), "w") as file:
                        file.write("\\n".join(lines))
                """))
        result = enb_report(self.folder, "--no-pdf", "mine")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr[-1500:])
        out = read(self.path("mine", "out.txt"))
        self.assertIn("name=mine", out)
        self.assertIn("folder=mine", out)
        self.assertIn("datasets=[{'scenes': 2, 'masks': 2}]", out)
        self.assertEqual(2, out.count("figure="))
        self.assertIn("figure=halves|../../output/", out)
        self.assertNotIn("|False", out)
        self.assertEqual(2, out.count("table=../../output/"))
        self.assertIn("data=T:4:", out)
        # Only the named folder is built: the defaults are not written
        self.assertFalse(os.path.exists(self.path("default_report")))

    def test_a_failing_build_py_is_reported(self):
        os.makedirs(self.path("broken"))
        with open(self.path("broken", "build.py"), "w", encoding="utf-8") as file:
            file.write("def build(context):\n    raise RuntimeError('boom')\n")
        result = enb_report(self.folder, "--no-pdf", "broken")
        self.assertEqual(1, result.returncode)
        self.assertIn("boom", result.stdout)

    def test_a_folder_that_is_not_a_default_is_never_overwritten(self):
        os.makedirs(self.path("talk"))
        text = "\\documentclass{article}\n\\begin{document}\nMine.\\end{document}\n"
        with open(self.path("talk", "talk.tex"), "w", encoding="utf-8") as file:
            file.write(text)
        for name in ("report.tex", "slides.tex"):  # the names of the default files do not make it a default
            with open(self.path("talk", name), "w", encoding="utf-8") as file:
                file.write(text)
        before = sorted(os.listdir(self.path("talk")))
        # even one of them with the marker line is not touched: only default_report and default_slides are written
        with open(self.path("talk", "report.tex"), "w", encoding="utf-8") as file:
            file.write(f"% {enb.reports.MARKER}\n" + text)
        result = enb_report(self.folder, "--no-pdf", "talk", "report/talk")
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertEqual(before, sorted(os.listdir(self.path("talk"))))
        self.assertEqual(text, read(self.path("talk", "talk.tex")))
        self.assertEqual(f"% {enb.reports.MARKER}\n" + text, read(self.path("talk", "report.tex")))
        self.assertFalse(os.path.exists(self.path("default_report")))

    @unittest.skipUnless(HAS_LATEX, "LaTeX is not installed")
    def test_the_tex_of_a_user_folder_is_compiled(self):
        os.makedirs(self.path("talk"))
        with open(self.path("talk", "talk.tex"), "w", encoding="utf-8") as file:
            file.write("\\documentclass{article}\n\\begin{document}\nMine.\\end{document}\n")
        result = enb_report(self.folder, "talk")
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertTrue(os.path.isfile(self.path("talk", "talk.pdf")))
        self.assertIn("talk.pdf", result.stdout)

    def test_the_checklist_knows_the_nested_layout_and_the_flat_ones(self):
        os.makedirs(self.path("talk"))
        os.makedirs(os.path.join(self.folder, "slides"))
        for path in (self.path("talk", "talk.tex"), self.path("flat.tex"), os.path.join(self.folder, "slides", "old.tex"),
                     self.path("talk", "notes.tex")):
            with open(path, "w", encoding="utf-8") as file:
                file.write("\\documentclass{article}\n" if "notes" not in path else "\\section{x}\n")
        result = run_python(self.folder, self.stage_name, env={enb._stages.CHECK_ENV: "1"})
        for label in ("report/talk/talk.tex", "report/flat.tex", "slides/old.tex"):
            self.assertIn(f"[ ] {label} built (no PDF yet)", result.stdout)
        self.assertNotIn("notes.tex", result.stdout)  # no \documentclass: it is not a document
        self.assertNotIn("run `enb report`", result.stdout)  # only the default documents suggest it


class TestScriptsAndTemplate(unittest.TestCase):
    def test_build_report_from_a_script_and_the_scan_without_stage_scripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, size in (("raw/a.raw", 3000), ("raw/b.raw", 4000)):
                path = os.path.join(tmp, "datasets", name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as file:
                    file.write(os.urandom(size))
            script = textwrap.dedent(STAGE).replace("mask*/*.raw", "raw/*.raw") + textwrap.dedent("""
                enb.run_stage()
                results = enb.build_report("default_slides", compile_pdf=False)
                print("RESULT", [(r.name, r.status, len(r.files)) for r in results])
                """)
            with open(os.path.join(tmp, "script.py"), "w", encoding="utf-8") as file:
                file.write(script)
            result = run_python(tmp, "script.py")
            self.assertEqual(0, result.returncode, result.stdout[-1500:] + result.stderr[-1500:])
            self.assertIn("RESULT [('default_slides', 'built', 1)]", result.stdout)
            self.assertEqual(2, read(tmp, "report", "default_slides", "slides.tex").count(r"\includegraphics"))
            # `script.py` is not a stage script: enb report finds the figures in the plots folder
            result = enb_report(tmp, "--no-pdf", "default_report")
            self.assertEqual(0, result.returncode, result.stdout + result.stderr[-1500:])
            self.assertIn("found in the output folder", result.stdout)
            report = read(tmp, "report", "default_report", "report.tex")
            self.assertEqual(2, report.count(r"\includegraphics"))
            self.assertIn(r"T & 2 & ", report)  # the stored table is found in the persistence folder

    def test_install_copies_the_editable_skeletons(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_python(tmp, "-m", "enb", "install", "default-report", ".")
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertEqual(["enbreport.cls", "report.tex"], sorted(os.listdir(os.path.join(tmp, "report", "default_report"))))
            self.assertEqual(["slides.tex"], os.listdir(os.path.join(tmp, "report", "default_slides")))
            self.assertIn(enb.reports.MARKER, read(tmp, "report", "default_slides", "slides.tex").splitlines()[0])
            with open(os.path.join(tmp, "report", "default_report", "enbreport.cls"), "a", encoding="utf-8") as file:
                file.write("% my class\n")
            enb_report(tmp, "--no-pdf", "default_report")  # no stage scripts and no figures: it still builds
            self.assertIn("% my class", read(tmp, "report", "default_report", "enbreport.cls"))
            self.assertIn(r"\maketitle", read(tmp, "report", "default_report", "report.tex"))

    def test_the_template_is_listed(self):
        installable = enb.plugins.get_installable_by_name("default-report")
        self.assertIn("template", installable.tags)

    def test_the_bundled_files_have_no_personal_data(self):
        folder = os.path.join(ENB_ROOT, "enb", "plugins", "template_default_report")
        for base, _, names in os.walk(folder):
            for name in names:
                if name.endswith((".tex", ".cls")):
                    text = read(base, name).lower()
                    for word in ("uab", "deic", "hernández", "@", "logo"):
                        self.assertNotIn(word, text, os.path.join(base, name))

    def test_the_command_is_in_the_help(self):
        result = enb_cli("-h")
        self.assertEqual(0, result.returncode)
        self.assertRegex(result.stdout, r"report :")
        self.assertIn("enb report", result.stdout)
        self.assertLess(result.stdout.index("report :"), result.stdout.index("Data and plugins"))  # an Experiments command
        card = enb_cli("report", "-h")
        self.assertEqual(0, card.returncode, card.stdout)
        for expected in ("Syntax: enb report", "new", "build", "kits", "Examples"):
            self.assertIn(expected, card.stdout)


if __name__ == '__main__':
    unittest.main()
