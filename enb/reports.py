#!/usr/bin/env python3
"""Reports and slides built from what an experiment produced (`enb report`, :func:`enb.build_report`).

A report is a folder `report/<name>/` of the project. Two of them are built by enb itself, from the figures (PDF) and
the tables (`.tex`) that the declared plots wrote, the persisted tables and the settings of the run:

- `report/default_report/report.tex`: a technical report with an overview, the persisted tables and every figure with
  its table, on the class `enbreport.cls` (copied next to it, yours to edit).
- `report/default_slides/slides.tex`: slides with one figure per slide and the name of its plot as the only text.

The figures and tables are referenced by relative path, never copied, so running the experiment again and then
`enb report` refreshes them. These two files start with a line that says that they are regenerated: delete it, or copy
the folder to another name, to write them by hand. Any other folder `report/<name>/` is yours: `enb report <name>`
never writes in it except through its optional `build.py`, which defines ``build(context)`` and receives a
:class:`ReportContext` (the figures, the tables, the settings and the output folder) to write whatever it wants.
After that, the `.tex` files of the folder that have a `\\documentclass` are compiled to PDF with latexmk or pdflatex,
if LaTeX is installed.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/08"

from typing import TYPE_CHECKING
import dataclasses
import datetime
import glob
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import traceback

import enb
from enb import _docs_image, _report_keys, _report_kits, _report_refs
from enb.config import options

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from typing import Any

#: Name of the folder of a project that holds the reports (one folder per report)
REPORT_FOLDER = "report"
#: Default documents: the name of their folder in `report/`, their main file and which generator writes it
DEFAULT_REPORT, DEFAULT_SLIDES = "default_report", "default_slides"
DEFAULT_MAIN_FILES = {DEFAULT_REPORT: "report.tex", DEFAULT_SLIDES: "slides.tex"}
#: Text that the first line of the files written by `enb report` contains (the file is regenerated while it is there)
MARKER = "enb-report-generated"
MARKER_LINE = (f"% {MARKER}: this file is rewritten by `enb report`. To customize it, copy this folder to "
               f"report/<new name>/ (or delete this line and `enb report` will only compile it).")

#: LaTeX files that the compilation leaves next to the source and that are removed after it, if no PDF is left behind
_LATEX_BY_PRODUCTS = ("aux", "log", "out", "toc", "nav", "snm", "vrb", "fls", "fdb_latexmk", "synctex.gz")


# ---------------------------------------------------------------------------------------------------------------
# What a report is made of

@dataclasses.dataclass
class ReportFigure:
    """A figure (PDF) of a plot: its `title`, the absolute `path` and the `relative_path` from the output folder of
    the report (use it in `\\includegraphics`), and the title of its `plot`."""
    title: str
    path: str
    relative_path: str
    plot: str


@dataclasses.dataclass
class ReportTable:
    """A table (`.tex`, a `tabular` that can be `\\input`) written by the analysis of a plot, with the same fields as
    :class:`ReportFigure`."""
    title: str
    path: str
    relative_path: str
    plot: str


@dataclasses.dataclass
class ReportPlot:
    """A plot of the experiment: its `title` (its name, if it has one), the `analyzer` that draws it, its `columns`,
    its `group_by` column(s), the `figures` and `tables` that it wrote, its `key` (`<stage>:<name>`, the short text that
    chooses it, see :mod:`enb._report_keys`), the `stage` that declares it and its `name`, if it has one."""
    title: str
    analyzer: str | None
    columns: str
    group_by: str | None
    figures: list
    tables: list
    key: str = ""
    stage: str | None = None
    name: str | None = None


class ReportContext:
    """What `enb report` knows about the project, given to the `build(context)` function of a `build.py`.

    - `project_root`, `name` (of the report) and `output_folder` (absolute path of `report/<name>/`).
    - `title` (the project's name) and `date` (ISO, when the report is built).
    - `settings`: the settings of the run (see :class:`enb.Settings`, as a dictionary).
    - `data_tables`: the persisted tables, as dicts with `name`, `rows` and `columns`.
    - `plots`: the :class:`ReportPlot` of the experiment; `figures` and `tables` are all their figures and tables, in
      order. Only files that exist are listed.
    - `missing`: the number of figure and table files that the plots should have written and are not there.
    - `skipped_tables`: the number of table files that are left out because they are not a single `tabular` that
      can be `\\input` as it is.
    - `relpath(path)`: `path` relative to the output folder, as LaTeX likes it.
    """

    def __init__(self, manifest: Mapping[str, Any], project_root: str, name: str, output_folder: str) -> None:
        self.project_root, self.name, self.output_folder = project_root, name, output_folder
        self.title = manifest.get("project") or os.path.basename(os.path.abspath(project_root))
        self.date = manifest.get("date") or datetime.date.today().isoformat()
        self.settings = manifest.get("settings") or {}
        self.data_tables = list(manifest.get("tables") or [])
        self.plots, self.missing, self.skipped_tables = [], 0, 0
        for plot in manifest.get("plots") or []:
            figures, tables = [], []
            for figure in plot.get("figures", []):
                if os.path.isfile(figure["pdf"]):
                    figures.append(ReportFigure(figure["title"], figure["pdf"], self.relpath(figure["pdf"]),
                                                plot["title"]))
                else:
                    self.missing += 1
            for table in plot.get("tables", []):
                if os.path.isfile(table["tex"]) and not _is_single_tabular(table["tex"]):
                    self.skipped_tables += 1  # not a table that can be \\input as it is (e.g. the Table plot)
                elif os.path.isfile(table["tex"]):
                    tables.append(ReportTable(table["title"], table["tex"], self.relpath(table["tex"]), plot["title"]))
                else:
                    self.missing += 1
            if figures or tables:
                self.plots.append(ReportPlot(plot["title"], plot.get("analyzer"), plot.get("columns", ""),
                                             plot.get("group_by"), figures, tables, key=plot.get("key", ""),
                                             stage=plot.get("stage"), name=plot.get("name")))
        self._manifest_plots = list(manifest.get("plots") or [])
        self.figures = [f for plot in self.plots for f in plot.figures]
        self.tables = [t for plot in self.plots for t in plot.tables]

    def find(self, reference: str) -> list[ReportPlot]:
        """The :class:`ReportPlot` chosen by a reference such as `performance:ratio`, `perf:*` or `perf:ratio[group=codec]`
        (see :mod:`enb._report_keys`); :class:`enb._report_keys.ReferenceError` if none or several (for a name without `*`)."""
        keys = {p["key"] for p in _report_keys.resolve(reference, self._manifest_plots)}
        return [plot for plot in self.plots if plot.key in keys]

    def relpath(self, path: str) -> str:
        """`path` relative to the output folder of the report (with `/`, also on Windows)."""
        return os.path.relpath(path, self.output_folder).replace(os.sep, "/")

    @property
    def datasets(self) -> dict:
        """The datasets of the run as a dict: root folder -> {cohort: number of files} (None: all the files)."""
        return {root: dict(counts) for root, counts in (self.settings.get("datasets") or {}).items()}

    def __repr__(self) -> str:
        return (f"ReportContext({self.name!r}: {len(self.figures)} figures, {len(self.tables)} tables, "
                f"{len(self.data_tables)} data tables)")


@dataclasses.dataclass
class ReportResult:
    """What `enb report` did with one report folder: its `name`, `folder`, the `files` that it wrote, the `pdfs` that it
    built, a `status` ("built", "written" if it could not compile, "kept" if there was nothing to do, "failed") and
    the `messages` for the user."""
    name: str
    folder: str
    status: str = "built"
    files: list = dataclasses.field(default_factory=list)
    pdfs: list = dataclasses.field(default_factory=list)
    messages: list = dataclasses.field(default_factory=list)

    @property
    def ok(self) -> bool:
        """False if the report could not be built (a missing LaTeX installation is not a failure)."""
        return self.status != "failed"


# ---------------------------------------------------------------------------------------------------------------
# Finding what the experiment produced

def latex_escape(text: object) -> str:
    """`text` as plain LaTeX text (special characters escaped)."""
    table = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{",
             "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(table.get(c, c) for c in str(text))


def _is_single_tabular(path: str) -> bool:
    """True if the `.tex` file is exactly one `tabular` (and comments), which can be `\\input` inside a float."""
    try:
        with open(path, encoding="utf-8", errors="replace") as file:
            lines = [line.strip() for line in file if line.strip() and not line.strip().startswith("%")]
    except OSError:
        return False
    text = "\n".join(lines)
    return (text.count("\\begin{tabular}") == 1 and text.count("\\end{tabular}") == 1
            and text.startswith("\\begin{tabular}") and text.endswith("\\end{tabular}"))


def _persisted_tables(project_root: str) -> list[dict[str, Any]]:
    """The tables stored in the persistence folders of the project, as dicts with `name`, `rows` and `columns`."""
    import enb.tables._storage  # pylint: disable=import-outside-toplevel
    found = []
    folders = [f for base in _scan_dirs(project_root, "persistence", options.persistence_dir)
               for f in sorted(glob.glob(os.path.join(base, "**", "*.parquet"), recursive=True)) if os.path.isdir(f)]
    for folder in folders:
        try:
            store = enb.tables._storage.ParquetStore(folder, key_column="__atable_index")
            if store.exists():
                found.append(dict(name=os.path.basename(folder)[:-len(".parquet")], rows=store.row_count,
                                  columns=[c for c in store.columns if not c.startswith("__")
                                           and c not in ("row_created", "row_updated")]))
        except Exception:  # pylint: disable=broad-except
            continue
    return found


def _scan_dirs(project_root: str, conventional: str, configured: str | None) -> list[str]:
    """The existing folders where outputs are looked for on disk: `<project>/<conventional>` and the configured one
    (the options of `enb report` do not know what the stage scripts use, e.g., their default is per script)."""
    found = []
    for folder in (os.path.join(project_root, conventional), configured):
        if folder and os.path.isdir(folder) and os.path.realpath(folder) not in [os.path.realpath(f) for f in found]:
            found.append(folder)
    return found


def scan_manifest(project_root: str) -> dict[str, Any]:
    """The manifest (see :func:`enb._stages.report_manifest`) of what is on disk: every PDF of the plots folder
    is a plot of its own, with the `.tex` of the same name in the analysis folder; the stored tables are those of the
    persistence folder. It is what `enb report` uses when no script declares any plot."""
    by_folder = {}
    for bases, extension, kind in ((_scan_dirs(project_root, "plots", options.plot_dir), ".pdf", "figures"),
                                   (_scan_dirs(project_root, "analysis", options.analysis_dir), ".tex", "tables")):
        for base in bases:
            for path in sorted(glob.glob(os.path.join(base, "**", "*" + extension), recursive=True)):
                folder = os.path.dirname(os.path.relpath(path, base))
                plot = by_folder.setdefault(folder, dict(
                    title=folder or "Plots", analyzer=None, columns="", group_by=None, folder=folder or None,
                    figures=[], tables=[]))
                title = os.path.basename(path)[:-len(extension)]
                plot[kind].append(dict(title=title, pdf=path) if kind == "figures" else dict(title=title, tex=path))
    plots = list(by_folder.values())
    _report_keys.assign_keys(plots)
    return dict(project=os.path.basename(os.path.abspath(project_root)), project_root=os.path.abspath(project_root),
                date=datetime.date.today().isoformat(), settings={}, tables=_persisted_tables(project_root),
                plots=plots)


def _merge_manifests(manifests: list[dict[str, Any]]) -> dict[str, Any]:
    """One manifest out of those of the stage scripts: their tables and plots (each once), their datasets together."""
    merged = dict(manifests[0])
    merged["settings"] = json.loads(json.dumps(manifests[0].get("settings") or {}))
    datasets = merged["settings"].setdefault("datasets", {})
    tables = {t["name"]: t for t in merged.get("tables", [])}
    plots = {tuple(f["pdf"] for f in p["figures"]) + (p["title"],): p for p in merged.get("plots", [])}
    for other in manifests[1:]:
        for root, counts in ((other.get("settings") or {}).get("datasets") or {}).items():
            datasets.setdefault(root, counts)
        tables.update({t["name"]: t for t in other.get("tables", [])})
        for plot in other.get("plots", []):  # the stage that declares a plot first keeps it (the key of the plot)
            plots.setdefault(tuple(f["pdf"] for f in plot["figures"]) + (plot["title"],), plot)
    merged["tables"], merged["plots"] = list(tables.values()), list(plots.values())
    _report_keys.assign_keys(merged["plots"])
    return merged


def collect_manifest(project_root: str, scripts: Iterable[str] | None = None,
                     messages: list[str] | None = None) -> dict[str, Any]:
    """The manifest of a project: run its stage scripts in check mode (they compute nothing: they stop where the first
    table would be computed, and at the end they write what they declared), and merge what they tell. If no script is
    found or none declares a plot, what is on disk is used instead (see :func:`scan_manifest`).
    `messages`: if a list, the problems found are appended to it."""
    messages = messages if messages is not None else []
    if scripts is None:
        from enb._cli import project  # pylint: disable=import-outside-toplevel
        try:
            scripts = [name for _, name in project.list_stages(project_root)]
        except ValueError as error:
            messages.append(str(error))
            scripts = []
    manifests = []
    with tempfile.TemporaryDirectory(prefix="enb_report_") as tmp:
        for number, script in enumerate(scripts):
            path = os.path.join(tmp, f"manifest_{number}.json")
            result = subprocess.run(
                [sys.executable, script], cwd=project_root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                env=dict(os.environ, **{enb._stages.CHECK_ENV: "1", enb._stages.REPORT_MANIFEST_ENV: path}),
                check=False)
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as file:
                    manifests.append(json.load(file))
            if result.returncode != 0:
                messages.append(f"{script} failed in check mode (run `enb check` to see why)")
    manifests = [m for m in manifests if m.get("plots")]
    if manifests:
        return _merge_manifests(manifests)
    messages.append("no stage script declares a plot: the figures and tables are those found in the plots and "
                    "analysis folders")
    return scan_manifest(project_root)


# ---------------------------------------------------------------------------------------------------------------
# The default documents

def _datasets_text(context: ReportContext) -> str:
    lines = []
    for root, counts in context.datasets.items():
        if not counts or list(counts.values()) == [None]:
            lines.append(f"{latex_escape(root)} (all files)")
        else:
            lines.append(latex_escape(root) + ": " + ", ".join(
                f"{latex_escape(name)} {count}" for name, count in counts.items()))
    return r"\newline ".join(lines) if lines else "not declared"


def overview_latex(context: ReportContext) -> str:
    """A `tabular` with the project, the date, the datasets and how many tables and figures the experiment has."""
    return "\n".join([r"\begin{tabular}{@{}ll@{}}", r"\toprule",
                      rf"Project & {latex_escape(context.title)} \\",
                      rf"Date & {latex_escape(context.date)} \\",
                      rf"Datasets & \parbox[t]{{0.7\linewidth}}{{{_datasets_text(context)}}} \\",
                      rf"Stored tables & {len(context.data_tables)} \\",
                      rf"Figures & {len(context.figures)} \\", r"\bottomrule", r"\end{tabular}"])


def overview_markdown(context: ReportContext) -> str:
    """The overview (see :func:`overview_latex`) as a Markdown table."""
    return "\n".join(["| | |", "|---|---|", f"| Project | {context.title} |", f"| Date | {context.date} |",
                      f"| Datasets | {'; '.join(_datasets_plain(context)) or 'not declared'} |",
                      f"| Stored tables | {len(context.data_tables)} |", f"| Figures | {len(context.figures)} |"])


def _datasets_plain(context: ReportContext) -> list[str]:
    lines = []
    for root, counts in context.datasets.items():
        if not counts or list(counts.values()) == [None]:
            lines.append(f"{root} (all files)")
        else:
            lines.append(f"{root}: " + ", ".join(f"{name} {count}" for name, count in counts.items()))
    return lines


def _stage_title(stage: str | None) -> str:
    """The title of the section of the plots of a stage (`performance` is `Performance`)."""
    return (stage or "Other plots").replace("_", " ").capitalize()


def default_report_tex(context: ReportContext) -> str:
    """The text of `report.tex` for a :class:`ReportContext`: an overview (project, date, datasets), the persisted
    tables with their rows and columns, and every plot with its figures and tables, all by relative path."""
    lines = [MARKER_LINE, r"\documentclass{enbreport}",
             rf"\renewcommand{{\documentTitle}}{{{latex_escape(context.title)}}}",
             r"\renewcommand{\documentSubtitle}{Experiment report}",
             rf"\renewcommand{{\documentDate}}{{{latex_escape(context.date)}}}",
             r"\begin{document}", r"\maketitle", "", r"\section{Overview}", overview_latex(context), ""]
    if context.data_tables:
        lines += [r"\section{Stored tables}", r"\begin{longtable}{@{}lrp{0.65\linewidth}@{}}", r"\toprule",
                  r"Table & Rows & Columns \\", r"\midrule", r"\endhead"]
        for table in context.data_tables:
            lines.append(rf"{latex_escape(table['name'])} & {table['rows']} & "
                         rf"{latex_escape(', '.join(table['columns']))} \\")
        lines += [r"\bottomrule", r"\end{longtable}", ""]
    stages = list(dict.fromkeys(plot.stage for plot in context.plots))
    if context.plots and len(stages) < 2:
        lines += [r"\section{Figures}", ""]
    previous_stage = None
    for plot in context.plots:
        if len(stages) > 1 and plot.stage != previous_stage:  # one section per stage that declares plots
            lines += [rf"\section{{{latex_escape(_stage_title(plot.stage))}}}", ""]
            previous_stage = plot.stage
        lines.append(rf"\subsection{{{latex_escape(plot.title)}}}")
        facts = []
        if plot.columns:
            facts.append(f"Columns: {latex_escape(plot.columns)}")
        if plot.group_by:
            facts.append(f"grouped by {latex_escape(plot.group_by)}")
        if facts:
            lines.append(", ".join(facts) + ".")
        for figure in plot.figures:
            lines += [r"\begin{figure}[htbp]", r"\centering",
                      rf"\includegraphics[width=\linewidth,height=0.7\textheight,keepaspectratio]{{{figure.relative_path}}}",
                      rf"\caption{{{latex_escape(figure.title)}}}", r"\end{figure}"]
        for table in plot.tables:
            lines += [r"\begin{table}[htbp]", r"\centering", r"\small",
                      rf"\fitwidth{{\input{{{table.relative_path}}}}}",
                      rf"\caption{{{latex_escape(table.title)}}}", r"\end{table}"]
        lines += [r"\FloatBarrier", ""]
    lines.append(r"\end{document}")
    return "\n".join(lines) + "\n"


def default_slides_tex(context: ReportContext) -> str:
    """The text of `slides.tex` for a :class:`ReportContext`: a title slide and one slide per figure, whose only text
    is the title of its plot."""
    lines = [MARKER_LINE, r"\documentclass[usenames,dvipsnames]{beamer}", r"\usepackage[utf8]{inputenc}",
             r"\mode<presentation>{", r"\usetheme{Frankfurt}", r"\usecolortheme{dove}", r"\setbeamercovered{invisible}",
             r"\setbeamertemplate{navigation symbols}{}", r"}",
             rf"\title{{\textbf{{{latex_escape(context.title)}}}}}", rf"\date{{{latex_escape(context.date)}}}",
             r"\begin{document}", r"\begin{frame}", r"\titlepage", r"\end{frame}", ""]
    stages = list(dict.fromkeys(plot.stage for plot in context.plots))
    previous_stage = None
    for plot in context.plots:
        if len(stages) > 1 and plot.stage != previous_stage:  # sections of the stages (they make no frame)
            lines += [rf"\section{{{latex_escape(_stage_title(plot.stage))}}}", ""]
            previous_stage = plot.stage
        for figure in plot.figures:
            lines += _slide_lines(figure)
    lines.append(r"\end{document}")
    return "\n".join(lines) + "\n"


def _slide_lines(figure: ReportFigure) -> list[str]:
    """The lines of the frame of one figure of the default slides: its title and the figure."""
    return [rf"\begin{{frame}}{{{latex_escape(figure.title)}}}", r"\centering",
            rf"\includegraphics[width=\linewidth,height=0.78\textheight,keepaspectratio]{{{figure.relative_path}}}",
            r"\end{frame}", ""]


_GENERATORS = {DEFAULT_REPORT: default_report_tex, DEFAULT_SLIDES: default_slides_tex}


def bundled_folder(name: str) -> str:
    """The folder of the skeleton of a default document that ships with enb (the files of `enb install default-report`)."""
    return os.path.join(os.path.dirname(os.path.abspath(enb.plugins.__file__)), "template_default_report",
                        REPORT_FOLDER, name)


def is_generated(path: str) -> bool:
    """True if the file does not exist or its first line has the marker of the files that `enb report` rewrites."""
    if not os.path.isfile(path):
        return True
    with open(path, encoding="utf-8", errors="replace") as file:
        return MARKER in file.readline()


# ---------------------------------------------------------------------------------------------------------------
# Building

def latex_tools() -> str | None:
    """The LaTeX tool that is installed: "latexmk", "pdflatex" or None."""
    return "latexmk" if shutil.which("latexmk") else "pdflatex" if shutil.which("pdflatex") else None


class ToolsUnavailable(RuntimeError):
    """The programs that build the document are neither on this machine nor can they be run in the docs container."""


def run_tool(argv: list[str], folder: str, project_root: str, tools: str = "auto") -> subprocess.CompletedProcess:
    """Run `argv` in `folder` (a folder of the project) with the programs of the host (`tools="host"`), of the docs
    container (`"container"`) or, `"auto"`, the host's if it has `argv[0]` and the container's otherwise.
    ToolsUnavailable if it cannot be run."""
    on_host = shutil.which(argv[0]) is not None
    if tools == "host" and not on_host:
        raise ToolsUnavailable(f"{argv[0]} is not installed on this machine")
    if tools == "host" or (tools == "auto" and on_host):
        return subprocess.run(argv, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1200,
                              check=False)
    try:
        return _docs_image.run(argv, project_root, folder)
    except _docs_image.DocsImageError as error:
        raise ToolsUnavailable(str(error)) from error


def compile_tex(folder: str, tex_name: str, project_root: str | None = None, tools: str = "auto") -> tuple[str | None, str]:
    """Compile `folder/tex_name` to a PDF next to it with latexmk (else pdflatex, twice) and return `(pdf path or None,
    message)`. The files that LaTeX leaves are removed if it succeeds; if it fails, the log is kept. `tools` says where
    LaTeX runs, see :func:`run_tool` (the container needs `project_root`, by default the folder two levels above)."""
    project_root = project_root or os.path.dirname(os.path.dirname(os.path.abspath(folder)))
    stem = tex_name[:-len(".tex")]
    host_tool = latex_tools()
    tool = "latexmk" if tools == "container" or (tools == "auto" and host_tool is None) else (host_tool or "latexmk")
    if tools == "host" and host_tool is None or tools == "auto" and host_tool is None and _docs_image.find_engine() is None:
        return None, (f"LaTeX (latexmk or pdflatex) is not installed: compile with "
                      f"`cd {os.path.relpath(folder)} && latexmk -pdf {tex_name}`, or install podman to build in a container")
    commands = ([["latexmk", "-pdf", "-interaction=nonstopmode", "-halt-on-error", tex_name]] if tool == "latexmk"
                else [["pdflatex", "-interaction=nonstopmode", "-halt-on-error", tex_name]] * 2)
    try:
        for command in commands:
            result = run_tool(command, folder, project_root, tools)
            if result.returncode != 0:
                errors = [line for line in result.stdout.splitlines() if line.startswith("!") or "Error" in line]
                return None, (f"{tool} failed on {tex_name} (see {os.path.join(os.path.relpath(folder), stem + '.log')}): "
                              + "; ".join(errors[:3]))
        if tool == "latexmk":
            run_tool(["latexmk", "-c", tex_name], folder, project_root, tools)
    except ToolsUnavailable as error:
        return None, str(error)
    pdf = os.path.join(folder, stem + ".pdf")
    for extension in _LATEX_BY_PRODUCTS:
        try:
            os.remove(os.path.join(folder, f"{stem}.{extension}"))
        except OSError:
            pass
    return (pdf if os.path.isfile(pdf) else None), f"{tool} built {os.path.relpath(pdf)}"


def build_markdown(folder: str, settings: dict, project_root: str, tools: str = "auto") -> tuple[list[str], list[str]]:
    """Build the outputs (`pdf`, `html`) that `report.ini` of a Markdown report asks for with pandoc, from the copy of the
    source whose references were resolved (in `_generated`). Return `(files built, messages)`."""
    main = settings["main"]
    stem = os.path.splitext(main)[0]
    resolved = {"pdf": os.path.join(_report_refs.GENERATED_FOLDER, main.replace(os.sep, "__")),
                "html": os.path.join(_report_refs.GENERATED_FOLDER, stem.replace(os.sep, "__") + ".html.md")}
    built, messages = [], []
    for extension in ("pdf", "html"):
        if not settings.get(extension):
            continue
        command = shlex.split(settings[extension].format(src=resolved[extension], stem=stem))
        try:
            result = run_tool(command, folder, project_root, tools)
        except ToolsUnavailable as error:
            messages.append(f"{extension}: {error}")
            continue
        target = os.path.join(folder, f"{stem}.{extension}")
        if result.returncode == 0 and os.path.isfile(target):
            built.append(target)
            messages.append(f"pandoc built {os.path.relpath(target)}")
        else:
            messages.append(f"{extension}: {command[0]} failed: " + "; ".join(result.stdout.strip().splitlines()[-3:]))
    return built, messages


def _document_sources(folder: str) -> list[str]:
    """The `.tex` files directly in folder that are documents (they have a `\\documentclass`)."""
    found = []
    for entry in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        path = os.path.join(folder, entry)
        if entry.endswith(".tex") and os.path.isfile(path):
            with open(path, encoding="utf-8", errors="replace") as file:
                if "\\documentclass" in file.read(20000):
                    found.append(entry)
    return found


#: Words of `enb report <word>` that are commands, not the names of reports
RESERVED_NAMES = ("list", "check", "new", "kits", "docs", "export")


def normalize_name(name: str) -> str:
    """The name of a report folder (`report/<name>/` or `<name>` as it is given). ValueError if it cannot be the name of one."""
    return _normalize_name(name)


def _normalize_name(name: str) -> str:
    name = str(name).replace(os.sep, "/").strip("/")
    if name in RESERVED_NAMES:
        raise ValueError(f"{name!r} is the command `enb report {name}`, not a name that a report can have")
    if name.startswith(REPORT_FOLDER + "/"):
        name = name[len(REPORT_FOLDER) + 1:]
    if not name or "/" in name or name in (".", "..") or name.startswith("."):
        raise ValueError(f"Not the name of a report: {name!r}. Reports are the folders report/<name>/ of the project.")
    return name


def available_reports(project_root: str) -> list[str]:
    """The names of the reports of a project: the two defaults and the folders of `report/` that have a LaTeX document,
    a Markdown source or a `build.py`."""
    base = os.path.join(project_root, REPORT_FOLDER)
    names = [DEFAULT_REPORT, DEFAULT_SLIDES]
    if os.path.isdir(base):
        for entry in sorted(os.listdir(base)):
            folder = os.path.join(base, entry)
            if (entry not in names and os.path.isdir(folder)
                    and (_document_sources(folder) or os.path.isfile(os.path.join(folder, "build.py"))
                         or _report_refs.sources(folder))):
                names.append(entry)
    return names


def _run_build_py(path: str, context: ReportContext) -> None:
    """Run the `build(context)` function defined in the `build.py` at `path`."""
    spec = importlib.util.spec_from_file_location(f"enb_report_build_{context.name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "build", None)):
        raise AttributeError(f"{path} must define a function build(context)")
    module.build(context)


def _write_generated(folder: str, context: ReportContext, result: ReportResult) -> bool:
    """For a report of the user whose sources choose plots (see :mod:`enb._report_refs`): say what is wrong with the references
    and write its `_generated` folder (the LaTeX macros and the Markdown with the references resolved). False if some
    reference is wrong: the report is not compiled then."""
    if not _report_refs.uses_references(folder):
        return True
    plots = context._manifest_plots  # pylint: disable=protected-access
    issues = _report_refs.problems(folder, plots)
    for severity, text in issues:
        result.messages.append(("ERROR: " if severity == "error" else "") + text)
    if any(severity == "error" for severity, _ in issues):
        result.status = "failed"
        return False
    datasets_md = "\n".join(f"- {line}" for line in _datasets_plain(context))
    for written in (_report_refs.write_latex(folder, plots, context.project_root, overview_latex(context),
                                             _datasets_text(context)),
                    *_report_refs.write_markdown(folder, plots, context.project_root, overview_markdown(context),
                                                 datasets_md)):
        if written:
            result.files.append(written)
    return True


def check_reports(project_root: str, manifest: Mapping[str, Any], names: Iterable[str] = ()) -> tuple[list[str], bool]:
    """Check, without building anything, the references to plots in the sources of the reports `names` (by default, all those
    of the project that have any): the lines to print (one per problem, with file and line) and whether there is no error."""
    context_plots = list(manifest.get("plots") or [])
    names = [_normalize_name(n) for n in names] or available_reports(project_root)
    lines, ok = [], True
    for name in names:
        folder = os.path.join(project_root, REPORT_FOLDER, name)
        if name in DEFAULT_MAIN_FILES or not os.path.isdir(folder) or not _report_refs.uses_references(folder):
            continue
        count = len(_report_refs.find_references(folder))
        issues = _report_refs.problems(folder, context_plots)
        lines.append(f"{name}: {count} reference(s), {sum(1 for sev, _ in issues if sev == 'error')} error(s), "
                     f"{sum(1 for sev, _ in issues if sev == 'warning')} warning(s)")
        lines += [("  ERROR " if severity == "error" else "  warning ") + text for severity, text in issues]
        ok = ok and not any(severity == "error" for severity, _ in issues)
    if not lines:
        lines.append("no report of the project chooses plots (see `enb report list` for the keys that can be used)")
    return lines, ok


#: Extensions of the files that a LaTeX build writes: they are not part of the sources that are exported
_BUILD_EXTENSIONS = (".aux", ".log", ".out", ".toc", ".bbl", ".blg", ".bcf", ".run.xml", ".fls", ".fdb_latexmk", ".synctex.gz",
                     ".nav", ".snm", ".vrb", ".pdf")
#: Folder of the exported project that has the plots and tables of the experiment
EXPORT_FILES_FOLDER = "files"


def _safe_export_path(relative: str) -> str:
    """The path `relative` (of a plot or table) with only the characters that LaTeX includes without trouble."""
    return EXPORT_FILES_FOLDER + "/" + re.sub(r"[^A-Za-z0-9_./-]", "_", relative).lstrip("./")


def export_report(name: str, project_root: str, manifest: Mapping[str, Any], output: str | None = None) -> tuple[str, list[str]]:
    """Write a zip with the LaTeX report `report/<name>/` that can be uploaded as a project to Overleaf or similar services, or
    sent to a coauthor: the sources of the report (without what a build writes) with the plots and tables that it chooses copied
    into `files/` (`\\enbroot` is `files`), so that it compiles anywhere with a standard TeX distribution. Return the path of
    the zip and what to tell the user. ValueError if the report is not a LaTeX report of the user."""
    import zipfile  # pylint: disable=import-outside-toplevel
    name = _normalize_name(name)
    folder = os.path.join(project_root, REPORT_FOLDER, name)
    if not os.path.isdir(folder):
        raise ValueError(f"There is no report/{name}/ in this project")
    sources = [path for path in _document_sources(folder) if path.endswith(".tex")]
    if name in DEFAULT_MAIN_FILES or any(is_generated(os.path.join(folder, path)) for path in sources):
        raise ValueError("Only the reports of your own can be exported: start one with `enb report new <kit> <name>`")
    if not sources:
        raise ValueError(f"report/{name}/ has no LaTeX document: only LaTeX reports can be uploaded to Overleaf")
    messages, copies = [], {}
    plots = list(manifest.get("plots") or [])

    def path_of(relative: str) -> str:
        copies[relative] = _safe_export_path(relative)
        return copies[relative][len(EXPORT_FILES_FOLDER) + 1:]

    generated = None
    if _report_refs.uses_references(folder):
        issues = _report_refs.problems(folder, plots)
        errors = [text for severity, text in issues if severity == "error"]
        if errors:
            raise ValueError("The plots that the report chooses have errors, run `enb report check`:\n  " + "\n  ".join(errors))
        messages += [text for severity, text in issues if severity == "warning"]
        references = [f.reference for f in _report_refs.find_references(folder)]
        generated = _report_refs.latex_text(plots, references, project_root, "", "", root=EXPORT_FILES_FOLDER, path_of=path_of)
    target = output or os.path.join(project_root, REPORT_FOLDER, f"{name}-overleaf.zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for current, folders, files in os.walk(folder):
            folders[:] = sorted(d for d in folders if d != _report_refs.GENERATED_FOLDER and not d.startswith("."))
            for file_name in sorted(files):
                if file_name.endswith(_BUILD_EXTENSIONS) or file_name.startswith(".") and file_name != ".latexmkrc":
                    continue
                archive.write(os.path.join(current, file_name),
                              os.path.relpath(os.path.join(current, file_name), folder).replace(os.sep, "/"))
        if generated is not None:
            archive.writestr(f"{_report_refs.GENERATED_FOLDER}/{_report_refs.LATEX_FILE}.tex", generated)
        for relative, exported in sorted(copies.items()):
            archive.write(os.path.join(project_root, relative), exported)
    messages.insert(0, f"{len(copies)} plot or table file(s) of the experiment are inside, in {EXPORT_FILES_FOLDER}/; upload the zip "
                       f"as a new project (Overleaf: New Project > Upload Project) and set {os.path.basename(sources[0])} as the "
                       f"main document if it asks")
    return target, messages


def _build_one(name: str, project_root: str, manifest: Mapping[str, Any], compile_pdf: bool,
               tools: str = "auto") -> ReportResult:
    folder = os.path.join(project_root, REPORT_FOLDER, name)
    result = ReportResult(name=name, folder=folder)
    build_py = os.path.join(folder, "build.py")
    context = ReportContext(manifest, project_root, name, folder)
    is_default = name in DEFAULT_MAIN_FILES
    if not is_default and not os.path.isdir(folder):
        result.status = "failed"
        result.messages.append(f"there is no folder {os.path.relpath(folder)}: create it with a .tex document or a "
                               f"build.py (reports: {', '.join(available_reports(project_root))})")
        return result
    if not is_default and not _write_generated(folder, context, result):
        return result
    if os.path.isfile(build_py):
        try:
            _run_build_py(build_py, context)
            result.messages.append(f"ran {os.path.relpath(build_py)}")
        except Exception as error:  # pylint: disable=broad-except
            result.status = "failed"
            result.messages.append(f"{os.path.relpath(build_py)} failed: {error!r}\n" + traceback.format_exc())
            return result
    elif is_default:
        os.makedirs(folder, exist_ok=True)
        bundled = bundled_folder(name)
        for entry in sorted(os.listdir(bundled)) if os.path.isdir(bundled) else []:
            destination = os.path.join(folder, entry)
            if entry != DEFAULT_MAIN_FILES[name] and not os.path.exists(destination):
                shutil.copy(os.path.join(bundled, entry), destination)  # the class of the report: yours from now on
                result.files.append(destination)
        main = os.path.join(folder, DEFAULT_MAIN_FILES[name])
        if is_generated(main):
            with open(main, "w", encoding="utf-8") as file:
                file.write(_GENERATORS[name](context))
            result.files.append(main)
            result.messages.append(
                f"wrote {os.path.relpath(main)} ({len(context.figures)} figures"
                + (f", {len(context.tables)} tables" if name == DEFAULT_REPORT else "") + ")")
            if context.skipped_tables and name == DEFAULT_REPORT:
                result.messages.append(f"{context.skipped_tables} analysis table file(s) are not a single tabular "
                                       f"(e.g. those of enb.analysis.JointTable plots): left out of the report")
            if context.missing:
                result.messages.append(f"{context.missing} figure files of the declared plots do not exist yet "
                                       f"(run the experiment): they are not in the document")
            if not context.figures and not context.tables:
                result.messages.append("there are no figures nor tables yet: run the experiment first")
        else:
            result.messages.append(f"{os.path.relpath(main)} has no `{MARKER}` first line: it is not rewritten, only "
                                   f"compiled")
    settings = _report_kits.read_report_ini(folder)
    if compile_pdf and settings and settings.get("main") and not is_default:
        _build_from_settings(folder, settings, project_root, tools, result)
    elif compile_pdf:
        sources = _document_sources(folder)
        for source in sources:
            pdf, message = compile_tex(folder, source, project_root, tools)
            result.messages.append(message)
            if pdf:
                result.pdfs.append(pdf)
            elif latex_tools() is not None or tools == "container":
                result.status = "failed"
        if sources and not result.pdfs and result.ok:
            result.status = "written"
    return result


def _build_from_settings(folder: str, settings: dict, project_root: str, tools: str, result: ReportResult) -> None:
    """Build a report that has a `report.ini` (made by `enb report new`): its main LaTeX file, or the pandoc outputs."""
    main = settings["main"]
    if settings.get("build"):  # the template has its own build system (e.g. buildDoc.sh): run it, then look for its PDFs
        try:
            done = run_tool(shlex.split(settings["build"]), folder, project_root, tools)
        except ToolsUnavailable as error:
            result.messages.append(str(error))
            result.status = "written"
            return
        pdfs = sorted(glob.glob(os.path.join(folder, settings.get("output", "*.pdf"))))
        if done.returncode == 0 and pdfs:
            result.pdfs += pdfs
            result.messages.append(f"{settings['build']} built {', '.join(os.path.relpath(p) for p in pdfs)}")
        else:
            result.status = "failed"
            result.messages.append(f"{settings['build']} failed: " + "; ".join(done.stdout.strip().splitlines()[-3:]))
        return
    if settings.get("format", "latex") == "latex":
        pdf, message = compile_tex(folder, main, project_root, tools)
        result.messages.append(message)
        if pdf:
            result.pdfs.append(pdf)
        else:
            result.status = "failed" if (latex_tools() is not None or tools == "container") else "written"
        return
    built, messages = build_markdown(folder, settings, project_root, tools)
    result.messages += messages
    result.pdfs += [b for b in built if b.endswith(".pdf")]
    result.files += [b for b in built if not b.endswith(".pdf")]
    if not built:
        result.status = "failed" if shutil.which("pandoc") or tools == "container" else "written"


def build_report(*names: str, manifest: Mapping[str, Any] | None = None, project_root: str | None = None,
                 compile_pdf: bool = True, tools: str = "auto") -> list[ReportResult]:
    """Build reports of the project: the folders `report/<name>/` of `names` (by default, `default_report` and
    `default_slides`). Return one :class:`ReportResult` per report.

    - A default report is written from what the experiment produced (it needs its `.tex` to carry the first line that
      `enb report` writes, or not to exist). Another folder is never written by enb: if it has a `build.py`, its
      ``build(context)`` is run (see :class:`ReportContext`).
    - Then the `.tex` documents of the folder are compiled to PDF, if `compile_pdf` and LaTeX is installed.
    - `manifest`: what the project produced (see :func:`enb._stages.report_manifest`). If None, it is what the
      current script declared (call :func:`enb.run_stage` first so that the figures exist) or, if it declared no
      plot, what is found in the plots and analysis folders.
    - `project_root`: the project folder (by default, that of the script).
    - `tools`: where LaTeX and pandoc run: `"host"`, `"container"` (the shared `enb-docs` image, built once) or `"auto"`
      (the host's if it has them, else the container).
    """
    if enb.tables._failures.skip_outputs():  # some rows failed: the documents would show incomplete data
        return []
    project_root = os.path.abspath(project_root or enb._stages._project_folder())  # pylint: disable=protected-access
    if manifest is None:
        manifest = enb._stages.report_manifest()
        if not manifest["plots"]:
            manifest = scan_manifest(project_root)
    names = [_normalize_name(n) for n in names] or [DEFAULT_REPORT, DEFAULT_SLIDES]
    return [_build_one(name, project_root, manifest, compile_pdf, tools) for name in names]
