#!/usr/bin/env python3
"""Plots and tables inside the text of the user: find the references that a report folder makes, resolve them against the
manifest and write what LaTeX or Markdown need (`report/<name>/_generated/`, which enb owns and rewrites).

LaTeX. A report that wants plots has `\\input{_generated/enbplots}` (from its own folder; a document in a subfolder
writes `\\input{../_generated/enbplots}`, and sets `\\newcommand{\\enbroot}{...}` before it: the path from the folder of the
document to the project, `../..` by default) and then uses

- `\\enbfigure[<options>]{ref}`: the image(s) of the plot, with no float. The options are `\\includegraphics` options
  (`width=\\linewidth` by default), `caption={text}` (the text in braces, with commas, brackets or `\\cite` if needed;
  `\\enbtitle` is the title of the plot) which makes it a `figure` float with that caption and the label `fig:<key>`, and
  `label=name` for another label. The last value of an option wins. (`\\enbplot` is the same macro, from the first version.)
- `\\enbtable[caption={text},label=name]{ref}`: the table of the plot, at its size or made smaller to fit the line, centered;
  with `caption=` a `table` float with the caption above it and the label `tab:<key>` (the figures or tables of a plot that
  has several get `fig:<key>-<variant>`); `\\enbtabular{ref}` is the bare table, to put in your own environment;
- `\\enbgallery[<options>]{ref}`: a `figure` float with the title of the plot as caption (or your `caption=`) for every plot
  that the reference chooses (use a glob);
- `\\enbframes[<includegraphics options>]{ref}`: for slides, a Beamer frame for every figure, with the title of its plot;
- `\\enboverview`, `\\enbdatasets`: a table of the project and the settings, and the datasets, to start a report.

`ref` is a reference to the plots (see :mod:`enb._report_keys`): `performance:ratio_vs_time`, `perf:ratio`, `perf:*`.

Markdown. The `.md` files of the folder may contain `{{figure ref}}`, `{{table ref}}`, `{{gallery ref}}`, `{{frames ref}}`,
`{{overview}}` and `{{datasets}}`; :func:`resolve_markdown` returns the Markdown with them replaced. As in LaTeX, a figure is
only the image and a table the bare table, and both get a caption (and are floats) with `{{figure ref | Caption text}}` and
`{{table ref | Caption text}}`; a gallery is a figure with the title of each plot as caption; tables are raw LaTeX for PDF output.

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
#: Folder, inside `_generated`, with the figures as SVG for the HTML output of the Markdown reports
IMAGES_FOLDER = "img"
#: Name (without extension) of the LaTeX file that defines the macros and what the references choose
LATEX_FILE = "enbplots"
#: Extensions of the sources that are read for references
LATEX_EXTENSIONS, MARKDOWN_EXTENSIONS = (".tex",), (".md", ".markdown")

_LATEX_MACROS = ("plot", "figure", "table", "tabular", "gallery", "frames")
_LATEX_START_RE = re.compile(r"\\enb(" + "|".join(_LATEX_MACROS) + r")(?![A-Za-z@])")
_MARKDOWN_RE = re.compile(r"\{\{\s*(" + "|".join(_LATEX_MACROS) + r")\s+([^{}]*?)\s*\}\}")  # `{{figure ref | Caption}}`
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


def _balanced(text: str, start: int, opening: str, closing: str) -> int | None:
    """The position after the group of `text` that opens with `opening` at `start` and its closing character, counting the
    braces: a `]` inside `{...}` (as in `caption={Ratio [dB]}`) does not end an optional argument. None if it is not closed."""
    depth, braces, position = 0, 0, start
    while position < len(text):
        char = text[position]
        if char == "\\":
            position += 2
            continue
        if char == "{":
            braces += 1
        elif char == "}":
            braces -= 1
            if opening == "{" and braces == 0:
                return position + 1
        elif opening == "[" and braces == 0:
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    return position + 1
        position += 1
    return None


def latex_calls(text: str) -> list[tuple[str, int, str]]:
    """The uses of the macros of enb in `text` (without comments): `(macro, position, reference)`. The optional argument may
    hold braces and brackets (`caption={See \\cite[p.~3]{x}}`), and a use whose reference has a `#` (the body of your
    own macro, `\\newcommand{\\myfigure}[1]{\\enbfigure{#1}}`) is not a reference to a plot."""
    calls = []
    for match in _LATEX_START_RE.finditer(text):
        position = match.end()
        while position < len(text) and text[position].isspace():
            position += 1
        if position < len(text) and text[position] == "[":
            position = _balanced(text, position, "[", "]")
            if position is None:
                continue
            while position < len(text) and text[position].isspace():
                position += 1
        if position >= len(text) or text[position] != "{":
            continue
        end = _balanced(text, position, "{", "}")
        if end is None:
            continue
        reference = text[position + 1:end - 1]
        if "#" in reference or "{" in reference:
            continue
        calls.append((match.group(1), match.start(), reference))
    return calls


def find_references(folder: str) -> list[Found]:
    """Every reference to a plot that the sources of the folder make."""
    found = []
    for path in sources(folder):
        latex = path.endswith(LATEX_EXTENSIONS)
        # The whole text at once (same lines, without comments or code): a reference may be written in several lines
        text = _strip_comments(_read(path)) if latex else _mask_markdown(_read(path))
        if latex:
            calls = latex_calls(text)
        else:
            calls = [(m.group(1), m.start(), m.group(2).partition("|")[0]) for m in _MARKDOWN_RE.finditer(text)]
        for macro, position, reference in calls:
            found.append(Found(path, text.count("\n", 0, position) + 1, macro, re.sub(r"\s+", "", reference)))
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
        parsed = keys.parse_reference(found.reference)
        variant = parsed.variant
        if "@" in found.reference and parsed.kind != kind:  # it would be ignored: the macro says what is taken
            lines.append(("error", f"{where}: {found.reference} asks for the {parsed.kind} of the plot, but `{found.macro}` "
                                   f"takes its {kind}: use `{'table' if parsed.kind == 'table' else 'figure'}` or drop "
                                   f"`@{parsed.kind}`"))
            continue
        for plot in chosen:
            if plot.get("by_position") and not keys.is_glob(parsed):
                lines.append(("warning", f"{where}: {plot['key']} is told apart from other plots of the same kind and columns "
                                         f"only by the order in which the script declares them: give the plot a `name=` so "
                                         f"that this reference keeps choosing it"))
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


#: Letters that stand for the characters of a file name that LaTeX reads as something else, see :func:`latex_path`
_PATH_CHARACTERS = {"%": "p", "#": "h", "&": "a", "$": "d", "~": "t", "^": "c"}
#: LaTeX (for a preamble or before the first use; it can be repeated) that defines `\enbpathchar`, which :func:`latex_path` uses
PATH_MACROS = (r"\providecommand{\enbpathchar}[1]{\csname enbpathchar@#1\endcsname}"
               r"\expandafter\edef\csname enbpathchar@p\endcsname{\csname @percentchar\endcsname}"
               + "".join(r"\expandafter\edef\csname enbpathchar@%s\endcsname{\string%s}" % (letter, character)
                         for character, letter in _PATH_CHARACTERS.items() if character != "%")
               + "% characters of file names, for \\includegraphics and \\input")


def latex_path(path: str) -> str:
    """`path` as it is written in the argument of `\\includegraphics` or `\\input`: the characters that LaTeX would read as
    something else (`%`, `#`, `&`, `$`, `~`, `^`) are written as `\\enbpathchar{<letter>}`, which is that character of the file
    name, also inside a Beamer frame or the argument of another macro; the document needs :data:`PATH_MACROS` before
    (see :func:`needs_path_macros`). Spaces and `_` need nothing; a path without those characters is returned as it is."""
    return "".join(r"\enbpathchar{%s}" % _PATH_CHARACTERS[c] if c in _PATH_CHARACTERS else c for c in path)


def needs_path_macros(path: str) -> bool:
    """True if :func:`latex_path` changes `path` (the document must then have :data:`PATH_MACROS`)."""
    return any(c in _PATH_CHARACTERS for c in path)


def markdown_escape(text: object) -> str:
    """`text` as plain Markdown text (for pandoc): what would be read as emphasis, a link, math or code is escaped."""
    return re.sub(r"([\\`*_\[\]<>$~^|&])", r"\\\1", str(text))


def markdown_url(path: str) -> str:
    """`path` as the destination of a Markdown image: spaces and what is not safe in a URL are percent-encoded."""
    import urllib.parse  # pylint: disable=import-outside-toplevel
    return urllib.parse.quote(path, safe="/._-")


_STYLE = r"""% enb-generated: written by `enb report` in every build; do not edit (put your own macros in your documents).
% Plots and tables of the experiment chosen by reference, see the documentation of `enb report`:
%   \enbfigure[opts,caption={text},label=name]{ref}  \enbtable[caption={text}]{ref}  \enbtabular{ref}  \enbgallery[opts]{ref}  \enbframes[opts]{ref}
%   \enboverview  \enbdatasets
\makeatletter
\providecommand{\enbroot}{@@ROOT@@}% path from the folder of the document to the project folder
\RequirePackage{graphicx}
\RequirePackage{booktabs}
@@PATH_MACROS@@
\newcommand{\enb@key}[1]{\edef\enb@k{\zap@space#1 \@empty}\edef\enb@k{enb@\detokenize\expandafter{\enb@k}}}
\newcommand{\enb@each}[3]{\enb@key{#3}\expandafter\ifx\csname\enb@k @#1\endcsname\relax
  \PackageError{enbplots}{No plot for the reference '#3'}{Run `enb report` again and read what it says about the references.}%
  \else #2\csname\enb@k @#1\endcsname\fi}
% Options: `caption={text}` and `label=name` are for enb (the text may have commas, brackets or \cite; \enbtitle is the title of the plot);
% every other option goes to \includegraphics. The last value of a key wins; `caption={}` still makes a float.
\newif\ifenb@hascap
\ExplSyntaxOn
\keys_define:nn { enb }
  {
    caption .code:n = { \def\enb@cap{#1}\enb@hascaptrue },
    label   .code:n = { \def\enb@lab{#1} },
  }
\newcommand{\enb@opts}[1]{\enb@hascapfalse\def\enb@cap{}\def\enb@lab{}\keys_set_known:nnN { enb } { #1 } \enb@fopts}
\ExplSyntaxOff
\newcommand{\enb@picture}[3]{\def\enbtitle{#2}\ifenb@hascap
  \begin{figure}[htbp]\centering\expandafter\includegraphics\expandafter[\enb@fopts]{\enbroot/#1}\caption{\enb@cap}\ifx\enb@lab\@empty\label{fig:#3}\else\label{\enb@lab}\fi\end{figure}
  \else\expandafter\includegraphics\expandafter[\enb@fopts]{\enbroot/#1}\par\fi}
\newcommand{\enbfigure}[2][]{\enb@opts{width=\linewidth,#1}\enb@each{figs}{\def\enb@item##1##2##3{\enb@picture{##1}{##2}{##3}}}{#2}}
\newcommand{\enbplot}{\enbfigure}% the same as \enbfigure (the name of the first version)
\newcommand{\enbgallery}[2][]{\enbfigure[caption={\enbtitle},#1]{#2}}
\newcommand{\enbframes}[2][height=0.78\textheight,keepaspectratio]{\enb@each{figs}{\def\enb@item##1##2##3{\begin{frame}{##2}\centering\includegraphics[#1]{\enbroot/##1}\end{frame}}}{#2}}
\newcommand{\enbtabular}[1]{\enb@each{tabs}{\def\enb@item##1##2##3{\input{\enbroot/##1}}}{#1}}
\newsavebox{\enb@box}% a table wider than the line is made smaller to fit; a narrower one keeps its size
\newcommand{\enb@fit}[1]{\sbox{\enb@box}{#1}\ifdim\wd\enb@box>\linewidth\resizebox{\linewidth}{!}{\usebox{\enb@box}}\else\usebox{\enb@box}\fi}
\newcommand{\enb@tabular}[3]{\def\enbtitle{#2}\ifenb@hascap
  \begin{table}[htbp]\centering\caption{\enb@cap}\ifx\enb@lab\@empty\label{tab:#3}\else\label{\enb@lab}\fi\smallskip\small\enb@fit{\input{\enbroot/#1}}\end{table}
  \else\begin{center}\small\enb@fit{\input{\enbroot/#1}}\end{center}\fi}
\newcommand{\enbtable}[2][]{\enb@opts{#1}\enb@each{tabs}{\def\enb@item##1##2##3{\enb@tabular{##1}{##2}{##3}}}{#2}}
"""


def _csname(reference: str) -> str:
    """The text of a control sequence name for a reference as LaTeX reads it back (see `\\enb@id` above)."""
    return "enb@" + reference


def latex_text(plots: Sequence[Mapping[str, Any]], references: Sequence[str], project_root: str, overview: str = "",
               datasets: str = "", root: str = "../..", path_of: Callable[[str], str] | None = None) -> str:
    """The text of `_generated/enbplots.tex` for the plots of the manifest and the (distinct) `references` that the sources make:
    the macros and, for each reference, the figures and tables that it chooses (paths relative to the project folder).
    `root` is the path from the document to the project folder; `path_of` changes the path of each file (see `enb report export`)."""
    lines = [_STYLE.replace("@@ROOT@@", root).replace("@@PATH_MACROS@@", PATH_MACROS)]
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
                        # The label: that of the plot, plus the variant when the plot has several figures (or tables)
                        label = plot["key"].replace(":", "-") + (f"-{entry['id']}" if entry.get("id") else "")
                        items.append(r"\enb@item{%s}{%s}{%s}" % (latex_path(path_of(relative) if path_of else relative),
                                                                  latex_escape(entry.get("title") or plot["title"]), label))
            lines.append(r"\expandafter\gdef\csname %s@%s\endcsname{%s}" % (_csname(reference), name, "".join(items)))
    lines.append(r"\newcommand{\enboverview}{%s}" % overview)
    lines.append(r"\newcommand{\enbdatasets}{%s}" % datasets)
    lines.append(r"\makeatother")
    return "\n".join(lines) + "\n"


def write_latex(folder: str, plots: Sequence[Mapping[str, Any]], project_root: str, overview: str = "",
                datasets: str = "") -> str | None:
    """Write `<folder>/_generated/enbplots.tex` (and the copies of the files that it includes, in `_generated/files`) if the
    LaTeX sources of the folder use enb; return its path or None."""
    if not any(path.endswith(LATEX_EXTENSIONS) and _USES_LATEX_RE.search(_strip_comments(_read(path)))
               for path in sources(folder)):
        return None
    references = [f.reference for f in find_references(folder) if f.path.endswith(LATEX_EXTENSIONS)]
    target = os.path.join(folder, GENERATED_FOLDER, LATEX_FILE + ".tex")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    copies = {}

    def path_of(relative: str) -> str:
        if relative not in copies:
            safe, number = safe_path(relative), 1
            while safe in copies.values():  # two files whose names differ only in characters that are replaced
                number += 1
                stem, extension = os.path.splitext(safe_path(relative))
                safe = f"{stem}_{number}{extension}"
            copies[relative] = safe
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

def svg_of(pdf: str, folder: str, name: str | None = None) -> str | None:
    """The path of an SVG made from the PDF `pdf` in `folder` (`pdftocairo`, from poppler), or None if it cannot be made.
    `name` is the name of the file without extension (by default, that of the PDF)."""
    import shutil  # pylint: disable=import-outside-toplevel
    import subprocess  # pylint: disable=import-outside-toplevel
    if shutil.which("pdftocairo") is None:
        return None
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, (name or os.path.splitext(os.path.basename(pdf))[0]) + ".svg")
    if not os.path.isfile(target) or os.path.getmtime(target) < os.path.getmtime(pdf):
        done = subprocess.run(["pdftocairo", "-svg", pdf, target], capture_output=True, check=False)
        if done.returncode != 0:
            return None
    return target


def resolve_markdown(text: str, plots: Sequence[Mapping[str, Any]], project_root: str, base: str, overview: str = "",
                     datasets: str = "", html: bool = False, images: list | None = None,
                     run_folder: str | None = None) -> str:
    """`text` (Markdown) with the `{{figure ref}}`, `{{gallery ref}}`, `{{frames ref}}`, `{{table ref}}`,
    `{{overview}}` and `{{datasets}}` replaced. Paths are relative to the folder `base` (that of the document that pandoc
    reads); those of the tables, which LaTeX reads, to `run_folder`, the folder where pandoc is run (by default, `base`).
    Figures are images, with no caption unless `| caption` is given (`gallery`: the title of the plot; `frames`: each under a
    `##` heading, one slide for each in pandoc slides); tables are raw LaTeX, a float only with a caption. With `html=True`, the figures are SVG (converted into `base/img`) and the tables,
    which are LaTeX, are left out with a comment. The SVG of a figure is named after its path in the project (two figures with
    the same file name in different folders are different images); if `images` is a list, the SVG files used are added to it."""

    def image(entry: Mapping[str, Any]) -> str | None:
        if not os.path.isfile(entry["pdf"]):
            return None
        path = None
        if html:
            relative = os.path.relpath(entry["pdf"], project_root).replace(os.sep, "/")
            path = svg_of(entry["pdf"], os.path.join(base, IMAGES_FOLDER),
                          name=os.path.splitext(safe_path(relative))[0].replace("/", "__"))
            if path and images is not None:
                images.append(path)
        return markdown_url(os.path.relpath(path or entry["pdf"], base).replace(os.sep, "/"))

    def figures(reference: str, mode: str, caption: str | None) -> str:
        blocks = []
        variant = keys.parse_reference(reference).variant
        for plot in keys.resolve(reference, plots, allow_empty=True):
            for entry in keys.select_variant(plot, plot.get("figures") or [], variant):
                path, title = image(entry), markdown_escape(entry.get("title") or plot["title"])
                if path is None:
                    continue
                if mode == "frames":
                    blocks.append(f"## {title}\n\n![]({path})")
                else:  # a caption written by the user, or the title of the plot in a gallery; none in a figure
                    text = markdown_escape(caption) if caption is not None else (title if mode == "gallery" else "")
                    blocks.append(f"![{text}]({path})")
        return "\n\n".join(blocks)

    def tables(reference: str, caption: str | None) -> str:
        blocks = []
        variant = keys.parse_reference(reference).variant
        for plot in keys.resolve(reference, plots, allow_empty=True):
            for entry in keys.select_variant(plot, plot.get("tables") or [], variant):
                if os.path.isfile(entry["tex"]):
                    if html:
                        blocks.append(f"<!-- table {plot['key']}: the tables of the analysis are LaTeX, not shown in HTML -->")
                    else:
                        path = os.path.relpath(entry["tex"], run_folder or base).replace(os.sep, "/")
                        # Made smaller only if it is wider than the line; a float only if the user gives a caption
                        before = PATH_MACROS + "\n" if needs_path_macros(path) else ""
                        body = (f"\\sbox0{{\\input{{{latex_path(path)}}}}}"
                                "\\ifdim\\wd0>\\linewidth\\resizebox{\\linewidth}{!}{\\usebox0}\\else\\usebox0\\fi")
                        if caption is None:
                            blocks.append("```{=latex}\n" + before + "\\begin{center}\\small" + body + "\\end{center}\n```")
                        else:
                            blocks.append("```{=latex}\n" + before + "\\begin{table}[htbp]\\centering"
                                          f"\\caption{{{latex_escape(caption)}}}\\smallskip\\small" + body
                                          + "\n\\end{table}\n```")
        return "\n\n".join(blocks)

    def replace(match: re.Match) -> str:
        macro = match.group(1)
        reference, separator, caption = match.group(2).partition("|")
        reference, caption = re.sub(r"\s+", "", reference), (caption.strip() if separator else None)
        if macro in ("table", "tabular"):
            return tables(reference, caption)
        return figures(reference, "figure" if macro == "plot" else macro, caption)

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
    written, images = [], []
    base = os.path.join(folder, GENERATED_FOLDER)
    for path in sources(folder):
        if not path.endswith(MARKDOWN_EXTENSIONS):
            continue
        os.makedirs(base, exist_ok=True)
        name = os.path.relpath(path, folder).replace(os.sep, "__")
        for html, target in ((False, os.path.join(base, name)),
                             (True, os.path.join(base, os.path.splitext(name)[0] + ".html.md"))):
            text = resolve_markdown(_read(path), plots, project_root, base, overview, datasets, html, images=images,
                                    run_folder=folder)
            if not os.path.isfile(target) or _read(target) != text:
                with open(target, "w", encoding="utf-8") as file:
                    file.write(text)
            written.append(target)
    image_folder = os.path.join(base, IMAGES_FOLDER)
    if written and os.path.isdir(image_folder):  # the images of figures that are not chosen any more
        kept = {os.path.basename(image) for image in images}
        for entry in os.listdir(image_folder):
            if entry.endswith(".svg") and entry not in kept:
                os.remove(os.path.join(image_folder, entry))
    return written
