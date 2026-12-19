#!/usr/bin/env python3
"""Plots and tables inside the text of the user: find the references that a report folder makes, resolve them against the
manifest and write what LaTeX or Markdown need (`report/<name>/_generated/`, which enb owns and rewrites).

LaTeX. A report that wants plots has `\\input{_generated/enbplots}` (from its own folder; a document in a subfolder
writes `\\input{../_generated/enbplots}`, and sets `\\newcommand{\\enbroot}{...}` before it: the path from the folder of the
document to the project, `../..` by default) and then uses

- `\\enbplot[<includegraphics options>]{ref}`: the figure(s) of the plot, as images with no float or caption;
- `\\enbfigure[<includegraphics options>]{ref}`: a `figure` float with the image, the title of the plot as caption and the
  label `fig:<key>`;
- `\\enbtable{ref}` (a `table` float with the table of the plot, its title as caption and the label `tab:<key>`) and
  `\\enbtabular{ref}` (the bare table, to put in your own environment);
- `\\enbgallery[<includegraphics options>]{ref}`: a `figure` float for every plot that the reference chooses (use a glob);
- `\\enbframes[<includegraphics options>]{ref}`: for slides, a Beamer frame for every figure, with the title of its plot;
- `\\enboverview`, `\\enbdatasets`: a table of the project and the settings, and the datasets, to start a report.

`ref` is a reference to the plots (see :mod:`enb._report_keys`): `performance:ratio_vs_time`, `perf:ratio`, `perf:*`.

Markdown. The `.md` files of the folder may contain `{{plot ref}}`, `{{figure ref}}`, `{{table ref}}`, `{{gallery ref}}`,
`{{overview}}` and `{{datasets}}`; :func:`resolve_markdown` returns the Markdown with them replaced (figures as images with
the title as caption, tables as raw LaTeX for PDF output).

The references are found by reading the sources of the folder, so a mistake (no plot, ambiguous) is reported with the file
and line, by `enb report check` and when the report is built.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/19"

import dataclasses
import os
import re
from typing import TYPE_CHECKING

from enb import _report_keys as keys

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from typing import Any

#: Name of the folder (in `report/<name>/`) that enb writes and that you never edit
GENERATED_FOLDER = "_generated"
#: Folder, inside `_generated`, with copies of the plots and tables that the report chooses (so that the folder is self-contained)
FILES_FOLDER = "files"
#: Name (without extension) of the LaTeX file that defines the macros and what the references choose
LATEX_FILE = "enbplots"
#: Extensions of the sources that are read for references
LATEX_EXTENSIONS, MARKDOWN_EXTENSIONS = (".tex",), (".md", ".markdown")

_LATEX_MACROS = ("plot", "figure", "table", "tabular", "gallery", "frames")
_LATEX_RE = re.compile(r"\\enb(" + "|".join(_LATEX_MACROS) + r")\*?\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}")
_MARKDOWN_RE = re.compile(r"\{\{\s*(" + "|".join(_LATEX_MACROS) + r")\s+([^{}]*?)\s*\}\}")
_MARKDOWN_PLAIN_RE = re.compile(r"\{\{\s*(overview|datasets)\s*\}\}")
#: What a Markdown source has that is not text to resolve: fenced code, HTML comments and inline code
_MARKDOWN_SKIP_RE = re.compile(r"```.*?```|~~~.*?~~~|<!--.*?-->|`[^`\n]*`", re.S)
_USES_LATEX_RE = re.compile(r"\\enb(?:" + "|".join(_LATEX_MACROS + ("overview", "datasets")) + r")\b|_generated/" + LATEX_FILE)


@dataclasses.dataclass(frozen=True)
class Found:
    """A reference in a source: its `path`, `line` (1-based), the `macro` (`plot`...) and the text of the `reference`
    with the spaces removed."""
    path: str
    line: int
    macro: str
    reference: str


def sources(folder: str) -> list[str]:
    """The LaTeX and Markdown sources of a report folder (not those of `_generated`), in order."""
    found = []
    for base, directories, files in os.walk(folder):
        directories[:] = sorted(d for d in directories if d != GENERATED_FOLDER and not d.startswith("."))
        found += [os.path.join(base, f) for f in sorted(files) if f.endswith(LATEX_EXTENSIONS + MARKDOWN_EXTENSIONS)]
    return found


def uses_references(folder: str) -> bool:
    """True if some source of the folder uses a macro or a `{{...}}` of enb (then enb writes its `_generated` folder)."""
    for path in sources(folder):
        text = _read(path)
        if path.endswith(LATEX_EXTENSIONS) and _USES_LATEX_RE.search(_strip_comments(text)):
            return True
        masked = _mask_markdown(text) if path.endswith(MARKDOWN_EXTENSIONS) else ""
        if path.endswith(MARKDOWN_EXTENSIONS) and (_MARKDOWN_RE.search(masked) or _MARKDOWN_PLAIN_RE.search(masked)):
            return True
    return False


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as file:
        return file.read()


def _mask_markdown(text: str) -> str:
    """`text` with the code and comments (see `_MARKDOWN_SKIP_RE`) replaced by spaces (same length, same lines)."""
    return _MARKDOWN_SKIP_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def _strip_comments(text: str) -> str:
    """The text of a LaTeX source without its comments (a `%` that is not escaped, and the rest of the line)."""
    return "\n".join(re.sub(r"(?<!\\)%.*", "", line) for line in text.splitlines())


def find_references(folder: str) -> list[Found]:
    """Every reference to a plot that the sources of the folder make."""
    found = []
    for path in sources(folder):
        regex = _LATEX_RE if path.endswith(LATEX_EXTENSIONS) else _MARKDOWN_RE
        text = _read(path)
        for number, line in enumerate((text if path.endswith(LATEX_EXTENSIONS) else _mask_markdown(text)).splitlines(),
                                      start=1):
            if path.endswith(LATEX_EXTENSIONS):
                line = re.sub(r"(?<!\\)%.*", "", line)
            for match in regex.finditer(line):
                found.append(Found(path, number, match.group(1), re.sub(r"\s+", "", match.group(2))))
    return found


def problems(folder: str, plots: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """What is wrong with the references of the folder, as `(severity, text)` with the file and line in the text: an
    `error` for a reference that chooses no plot or several (for a name without `*`) and a `warning` for the files that the
    plots they choose should have and do not exist yet."""
    lines = []
    for found in find_references(folder):
        where = f"{os.path.relpath(found.path)}:{found.line}"
        try:
            chosen = keys.resolve(found.reference, plots, allow_empty=True)
        except keys.ReferenceError as error:
            lines.append(("error", f"{where}: {error}"))
            continue
        if not chosen:
            lines.append(("warning", f"{where}: {found.reference} matches no plot yet"))
            continue
        kind = "table" if found.macro in ("table", "tabular") else "figure"
        variant = keys.parse_reference(found.reference).variant
        for plot in chosen:
            try:
                wanted = keys.select_variant(plot, plot.get("tables" if kind == "table" else "figures") or [], variant)
                existing = keys.files_of(plot, kind, variant)
            except keys.ReferenceError as error:
                lines.append(("error", f"{where}: {error}"))
                continue
            if not wanted:
                lines.append(("warning", f"{where}: {plot['key']} has no {kind}s"))
            elif len(existing) < len(wanted):
                lines.append(("warning", f"{where}: {plot['key']}: {len(wanted) - len(existing)} of {len(wanted)} {kind} files "
                                         f"do not exist yet (run the experiment)"))
    return lines


# ---------------------------------------------------------------------------------------------------------------
# LaTeX

def latex_escape(text: object) -> str:
    """`text` as LaTeX text."""
    replacements = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{",
                    "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(replacements.get(c, c) for c in str(text))


_STYLE = r"""% enb-generated: written by `enb report` in every build; do not edit (put your own macros in your documents).
% Plots and tables of the experiment chosen by reference, see the documentation of `enb report`:
%   \enbplot[opts]{ref}  \enbfigure[opts]{ref}  \enbtable{ref}  \enbtabular{ref}  \enbgallery[opts]{ref}  \enbframes[opts]{ref}
%   \enboverview  \enbdatasets
\makeatletter
\providecommand{\enbroot}{@@ROOT@@}% path from the folder of the document to the project folder
\RequirePackage{graphicx}
\RequirePackage{booktabs}
\newcommand{\enb@key}[1]{\edef\enb@k{\zap@space#1 \@empty}\edef\enb@k{enb@\detokenize\expandafter{\enb@k}}}
\newcommand{\enb@each}[3]{\enb@key{#3}\expandafter\ifx\csname\enb@k @#1\endcsname\relax
  \PackageError{enbplots}{No plot for the reference '#3'}{Run `enb report` again and read what it says about the references.}%
  \else #2\csname\enb@k @#1\endcsname\fi}
\newcommand{\enbplot}[2][width=\linewidth]{\enb@each{figs}{\def\enb@item##1##2##3{\includegraphics[#1]{\enbroot/##1}\par}}{#2}}
\newcommand{\enbfigure}[2][width=\linewidth]{\enb@each{figs}{\def\enb@item##1##2##3{\begin{figure}[htbp]\centering\includegraphics[#1]{\enbroot/##1}\caption{##2}\label{fig:##3}\end{figure}}}{#2}}
\newcommand{\enbgallery}[2][width=\linewidth]{\enbfigure[#1]{#2}}
\newcommand{\enbframes}[2][height=0.78\textheight,keepaspectratio]{\enb@each{figs}{\def\enb@item##1##2##3{\begin{frame}{##2}\centering\includegraphics[#1]{\enbroot/##1}\end{frame}}}{#2}}
\newcommand{\enbtabular}[1]{\enb@each{tabs}{\def\enb@item##1##2##3{\input{\enbroot/##1}}}{#1}}
\newcommand{\enbtable}[1]{\enb@each{tabs}{\def\enb@item##1##2##3{\begin{table}[htbp]\centering\small\resizebox{\linewidth}{!}{\input{\enbroot/##1}}\caption{##2}\label{tab:##3}\end{table}}}{#1}}
"""


def _csname(reference: str) -> str:
    """The text of a control sequence name for a reference as LaTeX reads it back (see `\\enb@id` above)."""
    return "enb@" + reference


def latex_text(plots: Sequence[Mapping[str, Any]], references: Sequence[str], project_root: str, overview: str = "",
               datasets: str = "", root: str = "../..", path_of: Callable[[str], str] | None = None) -> str:
    """The text of `_generated/enbplots.tex` for the plots of the manifest and the (distinct) `references` that the sources make:
    the macros and, for each reference, the figures and tables that it chooses (paths relative to the project folder).
    `root` is the path from the document to the project folder; `path_of` changes the path of each file (see `enb report export`)."""
    lines = [_STYLE.replace("@@ROOT@@", root)]
    for reference in sorted(set(references)):
        try:
            chosen = keys.resolve(reference, plots, allow_empty=True)
        except keys.ReferenceError:
            continue  # reported by `problems`; the macro stops the compilation with a message
        variant = keys.parse_reference(reference).variant
        for kind, name, field in (("figures", "figs", "pdf"), ("tables", "tabs", "tex")):
            items = []
            for plot in chosen:
                try:
                    entries = keys.select_variant(plot, plot.get(kind) or [], variant)
                except keys.ReferenceError:
                    continue  # reported by `problems`
                for entry in entries:
                    path = entry[field]
                    if os.path.isfile(path):
                        relative = os.path.relpath(path, project_root).replace(os.sep, "/")
                        items.append(r"\enb@item{%s}{%s}{%s}" % (path_of(relative) if path_of else relative,
                                                                  latex_escape(entry.get("title") or plot["title"]),
                                                                  plot["key"].replace(":", "-")))
            lines.append(r"\expandafter\gdef\csname %s@%s\endcsname{%s}" % (_csname(reference), name, "".join(items)))
    lines.append(r"\newcommand{\enboverview}{%s}" % overview)
    lines.append(r"\newcommand{\enbdatasets}{%s}" % datasets)
    lines.append(r"\makeatother")
    return "\n".join(lines) + "\n"


def write_latex(folder: str, plots: Sequence[Mapping[str, Any]], project_root: str, overview: str = "",
                datasets: str = "") -> str | None:
    """Write `<folder>/_generated/enbplots.tex` if the sources use enb; return its path or None."""
    if not uses_references(folder):
        return None
    references = [f.reference for f in find_references(folder)]
    target = os.path.join(folder, GENERATED_FOLDER, LATEX_FILE + ".tex")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    copies = {}

    def path_of(relative: str) -> str:
        copies[relative] = safe_path(relative)
        return copies[relative]

    text = latex_text(plots, references, project_root, overview, datasets, root=f"{GENERATED_FOLDER}/{FILES_FOLDER}",
                      path_of=path_of)
    if not os.path.isfile(target) or _read(target) != text:
        with open(target, "w", encoding="utf-8") as file:
            file.write(text)
    _sync_files(os.path.join(folder, GENERATED_FOLDER, FILES_FOLDER),
                {safe: os.path.join(project_root, relative) for relative, safe in copies.items()})
    return target


def safe_path(relative: str) -> str:
    """The path `relative` (of a plot or table, from the project folder) with only characters that LaTeX includes without trouble
    and nothing outside its folder (`..` is `up`)."""
    parts = ["up" if part == ".." else re.sub(r"[^A-Za-z0-9_.-]", "_", part) for part in relative.split("/") if part not in ("", ".")]
    return "/".join(parts)


def _sync_files(root: str, files: Mapping[str, str]) -> None:
    """Make the folder `root` have exactly the files `files` (path inside it -> source file): the report folder is then
    self-contained, ready to be uploaded to Overleaf or synchronized with it, and it is updated when the experiment is run again."""
    import filecmp  # pylint: disable=import-outside-toplevel
    import shutil  # pylint: disable=import-outside-toplevel
    for inside, source in files.items():
        destination = os.path.join(root, inside)
        if not os.path.isfile(destination) or not filecmp.cmp(source, destination, shallow=False):
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            shutil.copyfile(source, destination)
    for current, folders, names in os.walk(root, topdown=False):
        for name in names:
            path = os.path.join(current, name)
            if os.path.relpath(path, root).replace(os.sep, "/") not in files:
                os.remove(path)
        if current != root and not os.listdir(current):
            os.rmdir(current)


# ---------------------------------------------------------------------------------------------------------------
# Markdown

def svg_of(pdf: str, folder: str) -> str | None:
    """The path of an SVG made from the PDF `pdf` in `folder` (`pdftocairo`, from poppler), or None if it cannot be made."""
    import shutil  # pylint: disable=import-outside-toplevel
    import subprocess  # pylint: disable=import-outside-toplevel
    if shutil.which("pdftocairo") is None:
        return None
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, os.path.splitext(os.path.basename(pdf))[0] + ".svg")
    if not os.path.isfile(target) or os.path.getmtime(target) < os.path.getmtime(pdf):
        done = subprocess.run(["pdftocairo", "-svg", pdf, target], capture_output=True, check=False)
        if done.returncode != 0:
            return None
    return target


def resolve_markdown(text: str, plots: Sequence[Mapping[str, Any]], project_root: str, base: str, overview: str = "",
                     datasets: str = "", html: bool = False) -> str:
    """`text` (Markdown) with the `{{plot ref}}`, `{{figure ref}}`, `{{gallery ref}}`, `{{frames ref}}`, `{{table ref}}`,
    `{{overview}}` and `{{datasets}}` replaced. Paths are relative to the folder `base` (that of the document that pandoc
    reads). Figures are images with their title as caption (`frames`: each under a `##` heading, one slide for each in
    pandoc slides); tables are raw LaTeX. With `html=True`, the figures are SVG (converted into `base/img`) and the tables,
    which are LaTeX, are left out with a comment."""

    def image(entry: Mapping[str, Any]) -> str | None:
        if not os.path.isfile(entry["pdf"]):
            return None
        path = svg_of(entry["pdf"], os.path.join(base, "img")) if html else entry["pdf"]
        return os.path.relpath(path or entry["pdf"], base).replace(os.sep, "/")

    def figures(reference: str, mode: str) -> str:
        blocks = []
        variant = keys.parse_reference(reference).variant
        for plot in keys.resolve(reference, plots, allow_empty=True):
            for entry in keys.select_variant(plot, plot.get("figures") or [], variant):
                path, title = image(entry), entry.get("title") or plot["title"]
                if path is None:
                    continue
                blocks.append(f"## {title}\n\n![]({path})" if mode == "frames"
                              else f"![{title if mode != 'plot' else ''}]({path})")
        return "\n\n".join(blocks)

    def tables(reference: str) -> str:
        blocks = []
        variant = keys.parse_reference(reference).variant
        for plot in keys.resolve(reference, plots, allow_empty=True):
            for entry in keys.select_variant(plot, plot.get("tables") or [], variant):
                if os.path.isfile(entry["tex"]):
                    if html:
                        blocks.append(f"<!-- table {plot['key']}: the tables of the analysis are LaTeX, not shown in HTML -->")
                    else:
                        path = os.path.relpath(entry["tex"], base).replace(os.sep, "/")
                        blocks.append("```{=latex}\n\\begin{table}[htbp]\\centering\\small\\resizebox{\\linewidth}{!}"
                                      f"{{\\input{{{path}}}}}\\caption{{{latex_escape(entry.get('title') or plot['title'])}}}"
                                      "\n\\end{table}\n```")
        return "\n\n".join(blocks)

    def replace(match: re.Match) -> str:
        macro, reference = match.group(1), re.sub(r"\s+", "", match.group(2))
        if macro in ("table", "tabular"):
            return tables(reference)
        return figures(reference, "figure" if macro == "gallery" else macro)

    masked = _mask_markdown(text)
    pieces, last = [], 0
    for match in sorted(list(_MARKDOWN_RE.finditer(masked)) + list(_MARKDOWN_PLAIN_RE.finditer(masked)),
                        key=lambda m: m.start()):
        pieces.append(text[last:match.start()])
        if match.re is _MARKDOWN_PLAIN_RE:
            pieces.append(overview if match.group(1) == "overview" else datasets)
        else:
            pieces.append(replace(match))
        last = match.end()
    pieces.append(text[last:])
    return "".join(pieces)


def write_markdown(folder: str, plots: Sequence[Mapping[str, Any]], project_root: str, overview: str = "",
                   datasets: str = "") -> list[str]:
    """Write, in `<folder>/_generated/`, every Markdown source of the folder with its references resolved, twice: `<name>.md`
    for PDF output (figures as PDF, tables as raw LaTeX) and `<name>.html.md` for HTML (figures as SVG, no tables), with
    the path of the source (relative to the folder, flattened with `__`) as name. Return the paths. Paths inside them are
    relative to `_generated`."""
    written = []
    base = os.path.join(folder, GENERATED_FOLDER)
    for path in sources(folder):
        if not path.endswith(MARKDOWN_EXTENSIONS):
            continue
        os.makedirs(base, exist_ok=True)
        name = os.path.relpath(path, folder).replace(os.sep, "__")
        for html, target in ((False, os.path.join(base, name)),
                             (True, os.path.join(base, os.path.splitext(name)[0] + ".html.md"))):
            text = resolve_markdown(_read(path), plots, project_root, base, overview, datasets, html)
            if not os.path.isfile(target) or _read(target) != text:
                with open(target, "w", encoding="utf-8") as file:
                    file.write(text)
            written.append(target)
    return written
