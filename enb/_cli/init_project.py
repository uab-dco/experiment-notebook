#!/usr/bin/env python3
"""`enb init [dir]`: a small project that runs as it is and that you complete: a stage that prepares sample data, a stage with a
table and its plots, a LaTeX report and Beamer slides that choose those plots by key. Nothing to configure: the project uses
the defaults of enb (`output/` for the results, `report/<name>/` for the documents)."""

from __future__ import annotations

import os
import random

DATA_STAGE = '''#!/usr/bin/env python3
"""Prepare the data of the experiment (here, a few sample files: replace this with your own).

This stage runs first (s0_): it does not use enb tables. Make it repeatable (running it twice changes nothing).
Real data is better linked than copied: `ln -s /path/to/my/data datasets/mine` (enb run mounts what the links point to).
"""
import os
import random

if __name__ == "__main__":
    # TODO: delete this and put your files (or links to them) in datasets/
    folder = os.path.join("datasets", "sample")
    os.makedirs(folder, exist_ok=True)
    for number in range(6):
        path = os.path.join(folder, f"sample_{number}.bin")
        if not os.path.exists(path):
            generator = random.Random(number)
            alphabet = 2 ** (number + 3)  # the more distinct values, the less compressible
            with open(path, "wb") as output:
                output.write(bytes(generator.randrange(alphabet) for _ in range(5000 + 1000 * number)))
'''

EXPERIMENT_STAGE = '''#!/usr/bin/env python3
"""Measure each file of the dataset and plot the results (replace what is measured with your own columns).

Inputs: the files below datasets/.
Outputs: the table, kept in output/persistence/, and the figures and their tables, in output/s1_experiment/.
Usage: `enb run` (all the stages), or `enb run 1` (this one).
The plots are chosen by key (here, experiment:size_vs_variety) in the documents of report/.
"""
import os
import zlib

import enb


class Properties(enb.Table):
    """One row per file. Every method column_<name> computes the column <name> of a row; add yours here."""

    def column_size(self, file_path, row):
        """The size of the file, in bytes."""
        return os.path.getsize(file_path)

    def column_distinct_bytes(self, file_path, row):
        """The number of different byte values in the file."""
        with open(file_path, "rb") as input_file:
            return len(set(input_file.read()))

    def column_zlib_ratio(self, file_path, row):
        """The size of the file divided by the size of its zlib compression (higher is better)."""
        with open(file_path, "rb") as input_file:
            data = input_file.read()
        return len(data) / len(zlib.compress(data))

    # TODO: more columns, e.g. the result of a codec with `enb.compression` or a measure of your own


# 1. The samples: every file below the folder (use cohorts= to group them)
dataset = enb.Dataset("datasets")

# 2. The table and the plots that it gets. Declare the plots before get_df(): `enb report list` and `enb check` stop where
# the first table would be computed, so a plot declared after it is not seen by them. `name=` makes the key of a plot
# (experiment:<name>) yours.
table = Properties(dataset=dataset)
analysis = enb.Analysis(table)
analysis.plot(enb.analysis.Scatter("distinct_bytes", "zlib_ratio", name="ratio_vs_variety"))
analysis.plot(enb.analysis.Histogram("size", name="size_hist"))

# 3. The values: computed in parallel once and kept (running again only computes what is missing). enb draws the plots (and
# the tables behind them) when the script ends.
table.get_df()
'''

REPORT_LATEX = r'''\documentclass{enbreport}
% The look is in style.tex (title, subtitle, date) and in enbreport.cls (fonts, page, captions): both are yours.
\input{style}
% The plots and tables of the experiment, which enb refreshes at each build (do not edit _generated/)
\input{_generated/enbplots}
\begin{document}
\maketitle

\section{Overview}
\enboverview

\section{Method}
% TODO: what was measured and how.

\section{Results}
% Plots and tables are chosen by key: `enb report list` prints them.
%   \enbfigure[width=0.8\linewidth]{key}                       only the image
%   \enbfigure[caption={Your text}]{key}                       a figure with caption and label
%   \enbtable[caption={Your text}]{key}                        the table behind the plot
% A plot with several figures has them as key/variant; [type=line] picks among plots of the same columns.
\enbfigure[width=0.8\linewidth,caption={\enbtitle}]{experiment:ratio_vs_variety}
\enbtable[caption={Statistics behind the plot above}]{experiment:ratio_vs_variety}
\enbfigure[width=0.8\linewidth,caption={Sizes of the files}]{experiment:size_hist}

\section{Conclusions}
% TODO

\end{document}
'''

SLIDES_LATEX = r'''\documentclass[usenames,dvipsnames]{beamer}
\usepackage[utf8]{inputenc}
% The look (theme, colors, title) is in style.tex
\input{style}
% The plots and tables of the experiment, which enb refreshes at each build (do not edit _generated/)
\input{_generated/enbplots}
\begin{document}
\begin{frame}\titlepage\end{frame}

\begin{frame}{Overview}
  % TODO: what was done, in a few words
  \enboverview
\end{frame}

% A slide per plot, with the key that `enb report list` prints:
\begin{frame}{Compression ratio}
  \centering\enbplot[height=0.78\textheight,keepaspectratio]{experiment:ratio_vs_variety}
\end{frame}

\begin{frame}{File sizes}
  \centering\enbplot[height=0.78\textheight,keepaspectratio]{experiment:size_hist}
\end{frame}

% \enbframes{experiment:*}   % one frame per plot that the key chooses, titled with the plot

\end{document}
'''

GITIGNORE = """# What enb and the containers write; the stages and report/ are what you keep
output/
.enb/
.cache/
.config/
__pycache__/
"""

def _write(path: str, text: str, created: list[str], skipped: list[str], root: str, executable: bool = False) -> None:
    """Write the file unless it exists (never overwrite what the user has)."""
    relative = os.path.relpath(path, root)
    if os.path.exists(path):
        skipped.append(relative)
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)
    if executable:
        os.chmod(path, 0o755)
    created.append(relative)


def init_project(target: str = ".", title: str | None = None, authors: str = "Author") -> tuple[list[str], list[str]]:
    """Make the project in the folder `target` (created if needed): return the files created and those that already existed
    and were left as they are."""
    from enb import _report_kits, reports  # pylint: disable=import-outside-toplevel
    root = os.path.abspath(target)
    os.makedirs(root, exist_ok=True)
    created, skipped = [], []
    _write(os.path.join(root, "s0_data.py"), DATA_STAGE, created, skipped, root, executable=True)
    _write(os.path.join(root, "s1_experiment.py"), EXPERIMENT_STAGE, created, skipped, root, executable=True)
    _write(os.path.join(root, ".gitignore"), GITIGNORE, created, skipped, root)
    # The sample data of s0_data.py is made by `enb run`; the folder exists so that `enb check` finds the dataset
    os.makedirs(os.path.join(root, "datasets"), exist_ok=True)
    for name, kit_name, main, text in (("results", "report-latex", "main.tex", REPORT_LATEX),
                                       ("slides", "slides-beamer", "slides.tex", SLIDES_LATEX)):
        folder = os.path.join(reports.report_root(root), name)
        if os.path.exists(folder):
            skipped.append(os.path.relpath(folder, root) + "/")
            continue
        _report_kits.new_report(_report_kits.find_kit(kit_name), name, root, title=title, authors=authors)
        with open(os.path.join(folder, main), "w", encoding="utf-8") as file:
            file.write(text)
        created.append(os.path.relpath(folder, root) + "/")
    return created, skipped
