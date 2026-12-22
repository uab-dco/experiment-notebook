#!/usr/bin/env python3
"""Tests of `enb report` and enb.build_report with a declarative project: the folders of the users (a `build.py` receives the
context; their sources are never overwritten), the figures found without stage scripts, the command line, the generated
documents that no longer exist and the checklist of `enb check`."""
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
from main_guard import guard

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
            file.write(guard(STAGE))
        result = run_python(cls.folder, cls.stage_name)
        assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-1500:]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        shutil.rmtree(os.path.join(self.folder, "report"), ignore_errors=True)

    def path(self, *parts):
        return os.path.join(self.folder, "report", *parts)


class TestNoGeneratedDocuments(ProjectTestCase):
    def test_nothing_is_generated_and_the_old_names_are_not_reports(self):
        for name in ("default_report", "default_slides"):
            result = enb_report(self.folder, "--no-pdf", name)
            self.assertEqual(1, result.returncode, result.stdout)
            self.assertIn(f"there is no report {name!r}", result.stdout)
        self.assertFalse(os.path.exists(self.path()))
        self.assertEqual([], enb.reports.available_reports(self.folder))
        for gone in ("DEFAULT_REPORT", "DEFAULT_SLIDES", "DEFAULT_MAIN_FILES", "MARKER", "default_report_tex",
                     "default_slides_tex", "bundled_folder", "is_generated"):
            self.assertFalse(hasattr(enb.reports, gone), gone)
        self.assertFalse(os.path.exists(os.path.join(ENB_ROOT, "enb", "plugins", "template_default_report")))

    def test_the_template_to_install_the_defaults_is_gone(self):
        with self.assertRaises(KeyError):
            enb.plugins.get_installable_by_name("default-report")

    def test_the_context_counts_the_missing_figures_and_tables_apart(self):
        manifest = dict(project="p", date="2026-12-20", settings={}, tables=[], plots=[dict(
            title="a", key="s:a", figures=[dict(title="f", pdf="/nowhere/f.pdf")] * 2, tables=[dict(title="t", tex="/nowhere/t.tex")])])
        context = enb.reports.ReportContext(manifest, self.folder, "mine", self.path("mine"))
        self.assertEqual((2, 1, 3), (context.missing_figures, context.missing_tables, context.missing))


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
        # Only the named folder is built
        self.assertEqual(["mine"], os.listdir(self.path()))

    def test_a_failing_build_py_is_reported(self):
        os.makedirs(self.path("broken"))
        with open(self.path("broken", "build.py"), "w", encoding="utf-8") as file:
            file.write("def build(context):\n    raise RuntimeError('boom')\n")
        result = enb_report(self.folder, "--no-pdf", "broken")
        self.assertEqual(1, result.returncode)
        self.assertIn("boom", result.stdout)

    def test_the_sources_of_a_folder_are_never_overwritten(self):
        os.makedirs(self.path("talk"))
        text = "\\documentclass{article}\n\\begin{document}\nMine.\\end{document}\n"
        for name in ("talk.tex", "report.tex", "slides.tex"):
            with open(self.path("talk", name), "w", encoding="utf-8") as file:
                file.write(text)
        before = sorted(os.listdir(self.path("talk")))
        result = enb_report(self.folder, "--no-pdf", "talk", "report/talk")
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertEqual(before, sorted(os.listdir(self.path("talk"))))
        for name in ("talk.tex", "report.tex", "slides.tex"):
            self.assertEqual(text, read(self.path("talk", name)))
        self.assertEqual(["talk"], os.listdir(self.path()))

    @unittest.skipUnless(HAS_LATEX, "LaTeX is not installed")
    def test_the_tex_of_a_user_folder_is_compiled(self):
        os.makedirs(self.path("talk"))
        with open(self.path("talk", "talk.tex"), "w", encoding="utf-8") as file:
            file.write("\\documentclass{article}\n\\begin{document}\nMine.\\end{document}\n")
        result = enb_report(self.folder, "talk")
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertTrue(os.path.isfile(self.path("talk", "talk.pdf")))
        self.assertIn("talk.pdf", result.stdout)

    def check_lines(self):
        result = run_python(self.folder, self.stage_name, env={enb._stages.CHECK_ENV: "1"})
        return [line.replace("\\", "/") for line in result.stdout.splitlines() if line.strip().startswith("[")]  # paths with '/'

    def test_the_checklist_lists_the_reports_by_their_state(self):
        self.assertIn("[?] no report or slides", "\n".join(self.check_lines()))
        os.makedirs(self.path("talk"))
        with open(self.path("talk", "talk.tex"), "w", encoding="utf-8") as file:
            file.write("\\documentclass{article}\n\\begin{document}\nMine.\\end{document}\n")
        with open(self.path("talk", "style.tex"), "w", encoding="utf-8") as file:  # only talks about it: not a document
            file.write("% in main.tex:\n%\\documentclass{article}\n\\newcommand{\\x}{y}  % \\documentclass again\n")
        os.makedirs(self.path("notes"))
        with open(self.path("notes", "report.md"), "w", encoding="utf-8") as file:
            file.write("# Notes\n")
        lines = "\n".join(self.check_lines())
        self.assertIn("[ ] report/talk/talk.tex built (not yet: run `enb report build talk`)", lines)
        self.assertIn("[ ] report/notes/report.md built (not yet: run `enb report build notes`)", lines)
        self.assertNotIn("style.tex", lines)
        self.assertNotIn("run `enb report`", lines.replace("run `enb report build", ""))

    @unittest.skipUnless(HAS_LATEX, "LaTeX is not installed")
    def test_the_checklist_follows_the_state_of_the_last_build_not_the_times_of_the_files(self):
        os.makedirs(self.path("talk"))
        main = self.path("talk", "talk.tex")
        with open(main, "w", encoding="utf-8") as file:
            file.write("\\documentclass{article}\n\\begin{document}\nMine.\\end{document}\n")
        result = enb_report(self.folder, "build", "--host", "talk")
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertIn("[x] report/talk/talk.tex built (up to date)", "\n".join(self.check_lines()))
        os.utime(main, (4102444800, 4102444800))  # a newer file with the same content does not make it old
        self.assertIn("[x] report/talk/talk.tex built (up to date)", "\n".join(self.check_lines()))
        with open(main, "a", encoding="utf-8") as file:
            file.write("% changed\n")
        self.assertIn("[ ] report/talk/talk.tex built (out of date", "\n".join(self.check_lines()))
        with open(main, "w", encoding="utf-8") as file:
            file.write("\\documentclass{article}\n\\begin{document}\\undefined\\end{document}\n")
        enb_report(self.folder, "build", "--host", "talk")
        self.assertIn("[ ] report/talk/talk.tex built (its last build failed", "\n".join(self.check_lines()))


class TestScripts(unittest.TestCase):
    def test_build_report_from_a_script_and_the_scan_without_stage_scripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, size in (("raw/a.raw", 3000), ("raw/b.raw", 4000)):
                path = os.path.join(tmp, "datasets", name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as file:
                    file.write(os.urandom(size))
            os.makedirs(os.path.join(tmp, "report", "mine"))
            with open(os.path.join(tmp, "report", "mine", "build.py"), "w", encoding="utf-8") as file:
                file.write("import os\n\ndef build(context):\n    with open(os.path.join(context.output_folder, 'out.txt'), 'w') as f:\n"
                           "        f.write(f'{len(context.figures)} figures, {len(context.data_tables)} tables')\n")
            script = guard(STAGE.replace("mask*/*.raw", "raw/*.raw") + textwrap.dedent("""
                enb.run_stage()
                results = enb.build_report("mine", compile_pdf=False)
                print("RESULT", [(r.name, r.status) for r in results])
                """))
            with open(os.path.join(tmp, "script.py"), "w", encoding="utf-8") as file:
                file.write(script)
            result = run_python(tmp, "script.py")
            self.assertEqual(0, result.returncode, result.stdout[-1500:] + result.stderr[-1500:])
            self.assertIn("RESULT [('mine', 'built')]", result.stdout)
            self.assertEqual("2 figures, 1 tables", read(tmp, "report", "mine", "out.txt"))
            # `script.py` is not a stage script: enb report finds the figures in the output folder
            os.remove(os.path.join(tmp, "report", "mine", "out.txt"))
            result = enb_report(tmp, "--no-pdf", "mine")
            self.assertEqual(0, result.returncode, result.stdout + result.stderr[-1500:])
            self.assertIn("found in the output folder", result.stdout)
            self.assertEqual("2 figures, 1 tables", read(tmp, "report", "mine", "out.txt"))  # the stored table is found too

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
