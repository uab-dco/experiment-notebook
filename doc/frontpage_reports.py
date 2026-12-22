"""Front page: the slides about the automatic reports (the "Automatic analysis & reports" button).

`frontpage_gallery.py` calls `build`, which makes a real project (the data of the gallery, a stage that declares two plots
and four documents made with `enb report new`: a LaTeX report, a Markdown report, Beamer slides and an IEEE paper), runs
and builds it, and returns the html of the slides. Everything that the slides show is what that project holds or what its
commands printed: the texts below are written to its files, the command outputs are captured, the pages are those of the
PDF files that were built and the GIF is a recording of `enb run` in a terminal.

The documents are built by the container of the documents (`enb report`: image `enb-docs`, see `enb report docs`) and the
kits listed are those of enb only (a folder of the user configuration without personal kits is used).
"""
import json
import os
import re
import shutil
import subprocess

from PIL import Image

#: The stage of the project: declares two named plots, so that the documents can ask for them by key (analysis:rate_time)
STAGE = '''\
import enb
from enb.analysis import Scatter, Boxplot
from plugins import LZ77Huffman, LZMA, BZIP2

experiment = enb.compression.LosslessCompressionExperiment(
    codecs=[LZ77Huffman(), BZIP2(), LZMA()])

analysis = enb.Analysis(experiment)
analysis.plot(Scatter("bpppc", "compression_time_seconds",
                      group_by="task_label", name="rate_time"))
analysis.plot(Boxplot("compression_ratio", group_by="task_label",
                      name="ratios"))
'''

#: report/summary/main.tex (kit report-latex, after `enb report new report-latex summary`)
LATEX_REPORT = r'''\documentclass{style/enbreport}
\input{style/style}
\input{_generated/enbplots}
\begin{document}
\maketitle

\section{Results}
Figure~\ref{fig:analysis-rate_time} and Table~\ref{tab:analysis-ratios}
compare the three codecs on the same images.

\enbfigure[width=.8\linewidth,caption={Rate and time}]{analysis:rate_time}

\enbtable[caption={Compression ratio}]{analysis:ratios}
\end{document}
'''

#: report/notes/report.md (kit report-md)
MD_REPORT = '''\
---
title: "Lossless codecs"
author: "A. Author"
---

# Results

The compression ratio of each codec:

{{figure analysis:ratios}}

{{table analysis:ratios | Mean ratio, images}}
'''

#: report/talk/slides.tex (kit slides-beamer)
BEAMER = r'''\documentclass[usenames,dvipsnames]{beamer}
\usepackage[utf8]{inputenc}
\input{style/style}
\input{_generated/enbplots}
\begin{document}
\begin{frame}\titlepage\end{frame}

\begin{frame}{Compression ratio}
  \centering\enbfigure[height=0.78\textheight]{analysis:ratios}
\end{frame}
\end{document}
'''

#: The files of the paper (kit paper-ieee) that are written by hand
PAPER_FILES = {
    "abstract.tex": r'''\begin{abstract}
Three lossless codecs are compared on the same set of images.
\end{abstract}
\begin{IEEEkeywords}
lossless compression, codecs
\end{IEEEkeywords}
''',
    "sections/introduction.tex": r'''\section{Introduction}
The LZ77 family~\cite{ziv1977} is compared with two other lossless codecs.
Figure~\ref{fig:analysis-ratios} shows their compression ratios.
''',
    "sections/conclusions.tex": r'''\section{Conclusions}
The figures and tables are refreshed from the experiment each time the paper is built.
''',
    "sections/results.tex": r'''\section{Results}
\enbfigure[width=\linewidth,caption={Compression ratio}]{analysis:ratios}
\enbtable[caption={Rate and time}]{analysis:rate_time}
''',
    "references.bib": '''\
@article{ziv1977,
  author  = {Ziv, J. and Lempel, A.},
  title   = {A universal algorithm for sequential data compression},
  journal = {IEEE Transactions on Information Theory},
  volume  = {23},
  number  = {3},
  pages   = {337--343},
  year    = {1977}
}
''',
}

#: The edit of the capture of `enb run`: one option of the first plot (only the documents that show it are rebuilt)
EDIT_COMMAND = '''sed -i 's/"rate_time"/"rate_time", y_label="Seconds"/' s1_analysis.py'''
LIST_COMMAND = "enb report list | awk '{print $1, $2}'"
KITS_COMMAND = "enb report kits | grep paper | cut -c1-46"


def _run(arguments, folder, environment, shell=False):
    """Run a command in the project and return its standard output; a failure stops the generation."""
    done = subprocess.run(arguments, cwd=folder, env=environment, shell=shell, check=False, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"{arguments} failed ({done.returncode}):\n{done.stdout}\n{done.stderr}")
    return done.stdout


def _write(folder, relative, text):
    with open(os.path.join(folder, relative), "w", encoding="utf-8") as file:
        file.write(text)


def page_image(pdf, page, destination, width, crop=True, footer=0.07):
    """The `page` (from 1) of the PDF as a png of that `width`, cut to the part that has something on it (without its
    page number), with a thin border, and with few colors."""
    import numpy as np
    base = destination[:-4] + "_page"
    subprocess.run(["pdftoppm", "-r", "130", "-png", "-f", str(page), "-l", str(page), "-singlefile", pdf, base],
                   check=True)
    image = Image.open(base + ".png").convert("RGB")
    os.remove(base + ".png")
    if crop:
        gray = np.array(image.convert("L"))
        usable = gray[:int(gray.shape[0] * (1 - footer))]
        rows, columns = np.where((usable < 245).any(axis=1))[0], np.where((gray < 245).any(axis=0))[0]
        margin = 10
        image = image.crop((max(int(columns.min()) - margin, 0), max(int(rows.min()) - margin, 0),
                            min(int(columns.max()) + margin, image.width), min(int(rows.max()) + margin, usable.shape[0])))
    image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
    bordered = Image.new("RGB", (image.width + 2, image.height + 2), "#9a9a9a")
    bordered.paste(image, (1, 1))
    bordered.quantize(colors=96, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(destination, optimize=True)


def build(workdir, environment, gallery):
    """Make the project, build its documents, and return the html of the slides of the panel: {name: html}.
    `gallery` is the module frontpage_gallery (its functions and the names of the slides whose files are written)."""
    here = os.path.join(workdir, "reports_project")
    os.makedirs(here)
    for name in ("datasets", "plugins"):
        shutil.copytree(os.path.join(workdir, name), os.path.join(here, name))
    # the kits of enb only (not the personal ones of the user that builds the page); the same container image of the documents
    config = os.path.join(workdir, "config_without_kits")
    os.makedirs(config)
    environment = dict(environment, XDG_CONFIG_HOME=config)
    gallery.build_image(here, environment)
    out = gallery.OUT_DIR

    # the stage and the documents
    _write(here, "s1_analysis.py", STAGE)
    _run(["enb", "run", "-q", "s1_analysis.py"], here, environment)
    _run(["enb", "report", "new", "report-latex", "summary", "--title", "Lossless codecs", "--authors", "A. Author"], here, environment)
    _write(here, "report/summary/main.tex", LATEX_REPORT)
    _run(["enb", "report", "new", "report-md", "notes"], here, environment)
    _write(here, "report/notes/report.md", MD_REPORT)
    _run(["enb", "report", "new", "slides-beamer", "talk", "--title", "Lossless codecs", "--authors", "A. Author"], here, environment)
    _write(here, "report/talk/slides.tex", BEAMER)
    _run(["enb", "report", "new", "paper-ieee", "paper", "--title", "Lossless codecs", "--authors", "A. Author"], here, environment)
    for relative, text in PAPER_FILES.items():
        _write(here, os.path.join("report", "paper", relative), text)
    keys = _run(LIST_COMMAND, here, environment, shell=True).rstrip("\n")
    kits = _run(KITS_COMMAND, here, environment, shell=True).rstrip("\n")
    _run(["enb", "run", "-v"], here, environment)  # the stage again, and the four documents are built when it ends

    # the pages of the PDF files that were built
    pages = {"rep_latex": ("summary/main.pdf", 1, 520, True), "rep_md": ("notes/report.pdf", 2, 520, True),
             "rep_slides": ("talk/slides.pdf", 2, 520, False), "rep_paper": ("paper/main.pdf", 1, 520, True)}
    for name, (pdf, page, width, crop) in pages.items():
        if gallery.selected(name):
            page_image(os.path.join(here, "report", pdf), page, os.path.join(out, name + ".png"), width, crop)

    # `enb run` after an edit: a real recording
    if gallery.selected("rep_run"):
        gallery.EXECUTIONS["rep_run"] = "92x16"
        steps = ["type:clear", "mark:", f"type:{EDIT_COMMAND}", gallery.PROMPT, "type:enb run -v", gallery.PROMPT, "sleep:1"]
        gallery.record_steps("rep_run", here, steps, environment, keep_stages=True)
        _check_capture(os.path.join(here, "rep_run.cast"))

    def slide(name, title, code, label, sections, side_label, lexer="python"):
        side = f'<img class="enb-doc" src="_static/frontpage/gallery/{name}.png" alt="{title}">'
        return gallery.slide_html(title, gallery.highlight(code, lexer), side, goal="@EX@ " + gallery.GOALS[name], label=label,
                                  side_label=side_label, sections=sections, extra_class="enb-slide-doc")

    show = lambda text, lexer="text": gallery.highlight(text, lexer)
    slides = {}
    slides["rep_latex"] = slide(
        "rep_latex", "A LaTeX report with the plots chosen by key", STAGE, "Stage: s1_analysis.py",
        [("Keys of the plots", show(f"$ {LIST_COMMAND}\n" + keys)),
         ("Report: report/summary/main.tex", show(LATEX_REPORT, "latex"))], "Built: report/summary/main.pdf")
    slides["rep_md"] = slide(
        "rep_md", "A Markdown report with the plots chosen by key", MD_REPORT, "Report: report/notes/report.md",
        [("Commands", show("$ enb report new report-md notes\n$ enb run\n", "bash"))], "Built: report/notes/report.pdf (page 2) and report.html",
        lexer="markdown")
    slides["rep_slides"] = slide(
        "rep_slides", "Slides with the plots chosen by key", BEAMER, "Slides: report/talk/slides.tex",
        [("Commands", show("$ enb report new slides-beamer talk\n$ enb run\n", "bash"))], "Built: report/talk/slides.pdf (slide 2)",
        lexer="latex")
    slides["rep_paper"] = slide(
        "rep_paper", "A paper from a kit", f"$ {KITS_COMMAND}\n{kits}\n\n$ enb report new paper-ieee paper\n",
        "Kits", [("Paper: report/paper/sections/results.tex", show(PAPER_FILES["sections/results.tex"], "latex"))],
        "Built: report/paper/main.pdf (page 1)", lexer="text")
    side = ('<p class="enb-session-line">Edit one option of the first plot and run again: only the reports that show that plot are '
            'rebuilt, the others are up to date</p>'
            '<img class="enb-execution" src="_static/frontpage/gallery/rep_run.gif" '
            'alt="enb run after an edit: the reports that show the edited plot are rebuilt, the others are up to date">')
    slides["rep_run"] = gallery.slide_html(
        "enb run builds the reports that changed", "", side, wide=True, goal="@EX@ " + gallery.GOALS["rep_run"],
        stack=True, extra_class="enb-slide-run")
    return slides


def _check_capture(cast_path):
    """The text of the final screen of the capture says what the slide says: two reports rebuilt, two up to date."""
    with open(cast_path, encoding="utf-8") as file:
        events = json.load(file)["events"]
    final = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", events[-1][1])
    states = {}
    for line in final.splitlines():
        found = re.search(r"([☑☐])\s+(summary|notes|talk|paper)\s+(up to date|⏱)", line)
        if found:
            states[found.group(2)] = "up to date" if found.group(3) == "up to date" else "built"
    expected = {"summary": "built", "paper": "built", "notes": "up to date", "talk": "up to date"}
    if states != expected:
        raise RuntimeError(f"the capture of enb run does not show what the slide says ({states}, expected {expected}):\n{final}")
