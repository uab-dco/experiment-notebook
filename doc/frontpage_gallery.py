#!/usr/bin/env python3
"""Generate the panels of the front page of the documentation.

The banner of the front page has one button per strong point of enb; each one selects a carousel of examples. Here
the examples are defined, and the plots of the code examples are produced by running exactly the code that is shown
(so code and figure always match).

Usage (from this folder, with enb importable):
    python3 frontpage_gallery.py
    FRONTPAGE_ONLY=scatter,rep_run python3 frontpage_gallery.py   # rewrite the png/gif files of those slides only

The data are synthetic and generated here: 6 small raw images, 12 small text files and the codecs of the `zip` plugin
(`enb install zip`). Writes source/_static/frontpage/gallery/<name>.png and source/_frontpage_carousel.html (which
index.rst includes).
"""
import glob
import os
import time
import atexit
import html
import os
import re
import subprocess
import sys
import tempfile

import pygments
import pygments.formatters
import pygments.lexers
from PIL import Image

import frontpage_reports

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "source", "_static", "frontpage", "gallery")
HTML_PATH = os.path.join(HERE, "source", "_frontpage_carousel.html")
WIDTH = 1000

# Not shown in the page: the imports and the codecs of the zip plugin (installed with `enb install zip plugins`).
PRELUDE = '''\
import glob
import os
import socket
import numpy as np
import pandas as pd
import enb
from plugins import LZ77Huffman, LZMA, BZIP2
'''

# Everything that runs, in order, in one folder, sharing the persistence and the variables. Each entry:
# name, caption, code (what the reader sees is exactly what runs, after the prelude), the pattern of the png it
# produces (or None), and an expression whose value is shown as the output (or None).
RUNS = [
    ("music", "A music folder: the artist of every mp3, and the top 5", "*boxplot*", "df.artist.value_counts().head(5)", '''\
class Music(enb.Table):
    def column_artist(self, sample, row):
        with open(sample, "rb") as file:
            file.seek(-128, 2)  # the ID3v1 tag: the last 128 bytes
            return file.read(128)[33:63].rstrip(b"\\0 ").decode("latin-1")

    def column_size_kb(self, sample, row):
        return os.path.getsize(sample) / 1024

df = Music(dataset=enb.Dataset("music")).get_df()
#--plot--
top5 = df[df.artist.isin(df.artist.value_counts().head(5).index)]
analysis = enb.Analysis(df=top5)
analysis.plot(enb.analysis.Boxplot("size_kb", group_by="artist", sort_by_average=True))
'''),
    ("ports", "A port scan of this computer, one row per port", None, "open_ports[['index', 'open']].reset_index(drop=True)", '''\
class PortScan(enb.Table):
    def column_open(self, sample, row):
        with socket.socket() as connection:
            return connection.connect_ex(("127.0.0.1", sample)) == 0

df = PortScan().get_df(target_indices=range(40000, 60000))
# The result is a regular pandas DataFrame
open_ports = df[df.open]
'''),
    ("birthday", "A probability experiment: the birthday paradox", "*line*", "(lambda df: df[df.group_size.isin([10, 23, 40, 60])].reset_index(drop=True)[['group_size', 'shared_probability']])(table.get_df())", '''\
class Birthdays(enb.Table):
    def column_group_size(self, sample, row):
        return sample

    def column_shared_probability(self, sample, row):
        days = np.random.randint(365, size=(200000, sample))
        days.sort(axis=1)
        return np.mean((np.diff(days, axis=1) == 0).any(axis=1))

table = Birthdays(dataset=range(2, 100))
#--plot--
analysis = enb.Analysis(table)
analysis.plot(enb.analysis.Line("group_size", "shared_probability"))
'''),
    ("pi", "Not only files: an experiment can be anything computable", "*line*", "table.get_df().reset_index(drop=True)[['index', 'estimate']].tail(3)", '''\
class MonteCarloPi(enb.Table):
    def column_estimate(self, sample, row):
        points = np.random.rand(sample, 2)
        return 4 * np.mean(np.hypot(*points.T) < 1)

    def column_samples(self, sample, row):
        return sample

table = MonteCarloPi(dataset=range(10**4, 4 * 10**6, 10**4))
#--plot--
analysis = enb.Analysis(table)
analysis.plot(enb.analysis.Line("samples", "estimate"))
'''),
    ("texts", "A table whose rows are files and whose columns are Python methods", "*scatter*", "table.get_df().reset_index(drop=True)[['index', 'lines', 'words', 'unique_words']].head(4)", '''\
class TextStats(enb.Table):
    def column_lines(self, sample, row):
        return len(open(sample).read().splitlines())

    def column_words(self, sample, row):
        return len(open(sample).read().split())

    def column_unique_words(self, sample, row):
        return len(set(open(sample).read().split()))

table = TextStats(dataset=enb.Dataset("texts"))
#--plot--
analysis = enb.Analysis(table)
analysis.plot(enb.analysis.Scatter("words", "unique_words"))
'''),
    ("compression", "Lossy compression: a rate-distortion plot, one line per codec family", "*line*", "lossy.get_df().assign(qstep=lambda d: d.param_dict.map(lambda p: p['qstep']), "
     "codec=lambda d: d.task_label.str.split(',').str[0]).pipe(lambda d: d.pivot_table("
     "index='qstep', columns='codec', values='bpppc').assign(psnr_dr=d.groupby('qstep').psnr_dr.mean()))", '''\
Quantize = enb.compression.QuantizationWrapperCodec
codecs, families = [], []
for codec in (LZ77Huffman(), BZIP2(), LZMA()):
    family = enb.experiments.TaskFamily(label=codec.label)
    for qstep in (2, 4, 8, 16, 32):  # quantize first
        codecs.append(Quantize(codec, qstep))
        family.add_task(codecs[-1].name)
    families.append(family)

images = enb.Dataset(
    "datasets", cohorts={"8bit": "*-u8be-*.raw"})["8bit"]
lossy = enb.compression.LossyCompressionExperiment(
    codecs=codecs, dataset=images, task_families=families)
#--plot--
analysis = enb.Analysis(lossy)
analysis.plot(enb.analysis.Line("bpppc", "psnr_dr",
    group_by=families, x_min=1, y_min=25))
'''),
    ("rows", "Rows in parallel, without parallel code", None, "df.nlargest(3, 'longest_chain')[['index', 'longest_chain']].to_string(index=False)", '''\
class Collatz(enb.Table):
    def column_longest_chain(self, sample, row):
        longest = 0
        for n in range(100 * sample + 1, 100 * sample + 101):
            steps = 0
            while n != 1:
                n = 3 * n + 1 if n % 2 else n // 2
                steps += 1
            longest = max(longest, steps)
        return longest

# The inputs: one row per block of 100 integers
df = Collatz().get_df(target_indices=range(30_000))
'''),
    ("hbar", "Bars: the mean of a column for each group", "*meanbars*", None, '''\
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.MeanBars("bpppc", group_by="task_label"))
'''),
    ("scatter", "Any two columns: rate against time, one color per codec", "*scatter*", None, '''\
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.Scatter("bpppc", "compression_time_seconds", group_by="task_label",
                                   show_individual_samples=False, legend_column_count=3))
'''),
    ("boxplot", "Boxplots, with the individual samples", "*boxplot*", None, '''\
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.Boxplot("space_saving_percent", group_by="task_label",
                                   show_individual_samples=True))
'''),
    ("histogram", "Distributions, grouped by any column", "*histogram*", None, '''\
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.Histogram("space_saving_percent", group_by="type_name", combine_groups=True))
'''),
    ("baseline", "Each codec against a baseline", "*line*", None, '''\
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.Line("size_bytes", "bpppc", group_by="task_label", baseline="LZMA level 5",
                                average_identical_x=True, fig_width=8, legend_column_count=4,
                                y_min=-0.3, y_max=1.1, x_tick_label_angle=30),
              transform=lambda df: df[df.task_label.isin(
                  ["BZIP2 level 5", "LZ77 Huffman level 5", "LZMA level 1", "LZMA level 5"])])
'''),
    ("line", "Lines, one per group", "*line*", None, '''\
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.Line("entropy_1B_bps", "bpppc", group_by="task_label"),
              transform=lambda df: df[(df.size_bytes == df.size_bytes.min())
                                      & df.task_label.isin(["BZIP2 level 5", "LZMA level 9"])])
'''),
    ("colormap", "Colormaps of a value over two columns", "*colormap*", None, '''\
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.Colormap("entropy_1B_bps", "size_bytes", "bpppc", bin_count=8))
'''),
    ("cdf", "Cumulative distributions: what fraction of the images reach a given rate", "*cdf*", None, '''\
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.CDF("bpppc", group_by="task_label", legend_column_count=2))
'''),
    ("facets", "Facets: one panel per value of a column, with shared axes", "*scatter*", None, '''\
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.Scatter("bpppc", "compression_time_seconds", group_by="task_label",
                                   facet_by="type_name", show_individual_samples=False,
                                   fig_width=7, legend_column_count=3))
'''),
    ("surface", "3D surface: an efficiency measured over two parameters", "*surface*", None, '''\
grid_x, grid_y = np.meshgrid(np.linspace(0, 10, 21), np.linspace(0, 5, 11))
profile = pd.DataFrame({"Parameter A": grid_x.ravel(), "Parameter B": grid_y.ravel(),
                        "Efficiency": np.exp(-((grid_x - 4) ** 2 + (grid_y - 2) ** 2) / 8).ravel()})
analysis = enb.Analysis(df=profile)
analysis.plot(enb.analysis.Surface("Parameter A", "Parameter B", "Efficiency", elev=28, azim=-60))
'''),
    ("contour", "Contour lines: the same efficiency profile", "*contour*", None, '''\
analysis = enb.Analysis(df=profile)
analysis.plot(enb.analysis.Contour("Parameter A", "Parameter B", "Efficiency", filled=True, levels=8))
'''),
    ("table", "Tables for your paper, as an image and as LaTeX", "*table*", None, '''\
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.JointTable("task_label", "type_name", "compression_ratio"))
'''),
    ("dict", "Dictionaries: a line for every group, plus anything you want to add", "*line*", None, '''\
class PixelValues(enb.Table):
    @enb.tables.column_function(
        enb.tables.ColumnProperties("pixel_values", label="Pixel value", has_dict_values=True), "kind")
    def set_pixel_values(self, sample, row):
        counts = np.bincount(np.fromfile(sample, dtype="u1") // 16, minlength=16)
        row["pixel_values"] = {16 * k: 100 * count / counts.sum() for k, count in enumerate(counts)}
        row["kind"] = os.path.basename(sample).split("-")[0].rstrip("0123456789")

images = enb.Dataset("datasets", cohorts={"8bit": "*-u8be-*.raw"})["8bit"]
analysis = enb.Analysis(PixelValues(dataset=images))
analysis.plot(enb.analysis.Line("pixel_values", group_by="kind", fig_width=8,
                                x_label="Pixel value", y_label="Pixels (%)",
                                extra=[enb.analysis.HorizontalLine(6.25, line_style="--", color="black"),
                                       enb.analysis.Arrow((130, 30), (72, 6.25), "all values equally frequent")]))
'''),
    ("ieee", "Styles: the same plot for an IEEE paper", "*boxplot*", None, '''\
analysis = enb.Analysis(experiment, style="ieee")
analysis.plot(enb.analysis.Boxplot("space_saving_percent", group_by="task_label", fig_width=3.5))
'''),
]

# What we are trying to do in each example (shown above it, in plain words)
GOALS = {
    "music": "Top 5 artists of a music folder, by number of tracks",
    "ports": "Which ports of this computer are open?",
    "birthday": "How many people until two share a birthday? (Monte Carlo)",
    "pi": "Estimate pi with more and more random points",
    "texts": "Describe a corpus",
    "compression": "Which codec gives the best quality for a given rate?",
    "hbar": "Compare the codecs at a glance",
    "baseline": "Each codec against a baseline: the difference to LZMA level 5, by image size",
    "scatter": "Declare a plot, enb draws it: rate against time, one color per codec",
    "boxplot": "The spread over the images, not only the mean",
    "histogram": "Do 8-bit and 16-bit images behave differently?",
    "line": "Does the entropy predict what a codec reaches?",
    "colormap": "Bits per sample against two image properties; empty bins are transparent",
    "cdf": "What fraction of the images are compressed to at most a given rate?",
    "facets": "The same comparison, one panel per image type",
    "surface": "How efficient is each pair of parameters? A 3D surface over two continuous columns",
    "contour": "The same profile as filled contour lines, as in an efficiency map",
    "table": "LaTeX tables for the paper, and CSV",
    "dict": "Which pixel values does each kind of image use? Cells holding dictionaries, plus a reference line",
    "ieee": "The same figure, IEEE journal style, ready for the paper",
    "rep_latex": "Reports: a LaTeX text that asks for the plots and tables by key",
    "rep_md": "The same in Markdown: PDF and a single HTML page",
    "rep_slides": "Slides: a Beamer frame with a plot, always the current one",
    "rep_paper": "Papers: start from a kit (IEEE, ACM, Elsevier) and ask for the plots by key",
    "rep_run": "enb run rebuilds only the reports whose plots changed",
    "store_blocks": "Standard Parquet, saved as you compute",
    "csv": "CSV for any spreadsheet",
    "store_copy": "Copy the folder; read it on any platform",
    "layout": "Anyone can run it again, in the same container",
    "resume": "New datasets or new stages: only what is new is computed",
    "sessions": "Run, add data, run again: only what is new is computed",
    "rows": "30,000 rows on every core, without a line of parallel code",
    "cluster": "@EX@ Several computers: add a file with their addresses",
    "limits": "@EX@ CPU and memory limits: set them in the command",
    "dispatcher": "A dispatcher that learns its memory use, within the limits you set",
    "interrupted": "Interrupted? Run it again: it continues from what was saved",
}

GIF = '<img src="_static/frontpage/live_report.gif" alt="The live progress box of enb: two stages and one increment">'

# Slides that do not run code: their own code-like text (lexer: text, or bash) and html at the side.
OTHER_SLIDES = {
    "layout": dict(
        title="A project is a folder, run in a container",
        lexer="text", label="Project and command",
        code='''\
my_project/
    dependencies.txt     # versions, pinned once
    s0_experiment.py
    datasets/
    report/              # your papers and slides
    output/              # Parquet tables, PDF and PNG plots

$ enb run                # in a container, the same everywhere
''',
        side='''<ul class="enb-points">
  <li><strong>Containerized runs:</strong> the same podman or docker image, built from <code>dependencies.txt</code>, for everyone.</li>
  <li><strong>Multiplatform results:</strong> Parquet and CSV open on Linux, macOS and Windows, in pandas, R, Spark or DuckDB.</li>
  <li><strong>Standard formats and libraries:</strong> Parquet, CSV and LaTeX; pandas, numpy and matplotlib.</li>
</ul>'''),
    "resume": dict(
        title="New datasets or new stages: reuse everything already computed",
        lexer="bash", label="Commands",
        code='''\
$ enb run         # the first 1200 images
$ cp more/* datasets/
$ enb run         # 1200 rows loaded at once,
                  # only the 100 new ones computed
$ enb run         # a new column or stage? only it is computed
$ enb clean       # when you are done: free the disk
''',
        side='''<ul class="enb-points">
  <li>Work in sessions: run a part, look at it, add more.</li>
  <li><strong>New datasets or new stages:</strong> only what is new is computed.</li>
  <li><strong>New column:</strong> only that column is computed.</li>
</ul>'''),
    "cluster": dict(
        title="Several computers: add a file with their addresses",
        lexer="python", side="", execution="cluster.gif",
        files=[("cluster.csv", "address,node_ip\nnode1,192.168.1.10\nnode2,192.168.1.11\n"),
               ("Command", "$ enb run -vv --ssh_csv cluster.csv\n")],
        code='''\
# Rows larger than on one computer, so that sending them pays off
class Collatz(enb.Table):
    def column_longest_chain(self, sample, row):
        longest = 0
        for n in range(20_000 * sample + 1, 20_000 * (sample + 1) + 1):
            steps = 0
            while n != 1:
                n = 3 * n + 1 if n % 2 else n // 2
                steps += 1
            longest = max(longest, steps)
        return longest

df = Collatz().get_df(target_indices=range(1_200))
'''),
    "limits": dict(
        title="CPU and memory limits: set them in the command",
        lexer="python", side="", execution="limits.gif",
        files=[("Command: at most 4 CPUs and half of the RAM", "$ enb run -vv --cpu_limit 4 --memory_limit 50%\n")],
        code='''\
class Collatz(enb.Table):
    def column_longest_chain(self, sample, row):
        longest = 0
        for n in range(100 * sample + 1, 100 * sample + 101):
            steps = 0
            while n != 1:
                n = 3 * n + 1 if n % 2 else n // 2
                steps += 1
            longest = max(longest, steps)
        return longest

df = Collatz().get_df(target_indices=range(15_000))
'''),
    "dispatcher": dict(
        title="An automatic job dispatcher that calibrates itself",
        lexer=None, code=None,
        side='''<ul class="enb-points enb-points-wide">
  <li><strong>Cache-friendly order:</strong> the jobs that read the same file run together, so they share it in the cache of the operating system.</li>
  <li><strong>Memory self-calibration:</strong> every job measures the RAM it needs. From the finished ones, enb learns what each kind of job needs (a fixed part plus a part proportional to its input) and starts a new job only if the expected total fits in <code>memory_limit</code> (90% of the RAM by default).</li>
  <li><strong>Parallel by default:</strong> the rows of your tables are computed by worker processes, and all the figures of an analysis are drawn in one parallel batch.</li>
  <li><strong>Configurable limits:</strong> the maximum number of CPUs (<code>--cpu_limit</code>) and, where the system reports it, the memory that jobs may use (<code>--memory_limit</code>), per computer.</li>
  <li><strong>Careful start:</strong> until it has measured a kind of job, only 2 run at once, a number that doubles every 30 s. No out-of-memory crashes, and no idle cores once it has learned.</li>
</ul>'''),
    "interrupted": dict(
        title="Interrupted? Run it again",
        lexer=None, code=None,
        side='''<p class="enb-session-line">Stopped with Ctrl-C part way (here at 542 of 1200 rows): nothing is lost; run it again and it continues from what was saved</p>
<img class="enb-execution" src="_static/frontpage/interrupted.gif" alt="enb run -v interrupted at 542 of 1200 rows, then run again: it ends with all 1200 rows">
<p class="enb-session-line">Results are saved every 15 minutes by default; change it with <code>enb run --save_period 60</code> (seconds). A shorter period loses less work if a run is killed, a longer one spends less time saving.</p>'''),
    "sessions": dict(
        title="Add data, run again",
        lexer=None, code=None,
        side='''<p class="enb-session-line">Session 1: 1200 images, all computed</p>
<img class="enb-execution" src="_static/frontpage/session1.png" alt="enb run -v: 1200 rows computed (final state)">
<p class="enb-session-line">Session 2: 100 new images, 1200 rows loaded, 100 computed</p>
<img class="enb-execution" src="_static/frontpage/session2.gif" alt="enb run -v: 1200 rows loaded, 100 computed">'''),
}

# Panels: key, the slides each button of the banner shows (names of RUNS, OTHER_SLIDES, or the store slides)
PANELS = [
    ("flexible", ["birthday", "compression", "texts", "music", "ports", "pi", "surface", "contour", "facets"]),
    ("reproducible", ["layout", "store_blocks", "store_copy", "csv", "table"]),
    # Automatic analysis (the plots and tables that enb draws from the experiment), then their embedding in documents
    ("reports", ["scatter", "boxplot", "baseline", "table", "histogram", "ieee",
                 "rep_latex", "rep_md", "rep_slides", "rep_paper", "rep_run"]),
    ("fast", ["rows", "cluster", "limits", "dispatcher"]),
    ("multisession", ["sessions", "interrupted", "resume"]),
]

SVG_BLOCKS = '''<svg viewBox="0 0 560 270" role="img" aria-label="A table is a folder with a manifest and immutable Parquet blocks" class="enb-diagram">
  <rect x="8" y="8" width="544" height="254" rx="12" fill="#faf7fc" stroke="#835b96" stroke-width="2"/>
  <text x="24" y="36" class="d-title">output/persistence/@STORE@/</text>
  <rect x="24" y="52" width="512" height="52" rx="8" fill="#f3ac05"/>
  <text x="40" y="74" class="d-strong">_manifest.json</text>
  <text x="40" y="94" class="d-small">the live blocks, the columns and their kinds; replaced atomically</text>
  <g class="d-block"><rect x="24" y="124" width="160" height="92" rx="8"/><text x="40" y="152" class="d-strong">block 1</text><text x="40" y="174" class="d-small">rows 1 to 32 768</text><text x="40" y="194" class="d-small">immutable</text></g>
  <g class="d-block"><rect x="200" y="124" width="160" height="92" rx="8"/><text x="216" y="152" class="d-strong">block 2</text><text x="216" y="174" class="d-small">rows 32 769 to 65 536</text><text x="216" y="194" class="d-small">immutable</text></g>
  <g class="d-block d-new"><rect x="376" y="124" width="160" height="92" rx="8"/><text x="392" y="152" class="d-strong">block 3</text><text x="392" y="174" class="d-small">new rows are appended</text><text x="392" y="194" class="d-small">in a new block</text></g>
  <text x="24" y="240" class="d-small">Parquet, zstd-compressed, 32 768 rows per block by default.</text>
  <text x="24" y="256" class="d-small">A run that is killed never leaves a half-written table.</text>
</svg>'''

SVG_COPY = '''<svg viewBox="0 0 560 270" role="img" aria-label="Copy the folder to another computer and read it with any Parquet tool" class="enb-diagram">
  <rect x="8" y="40" width="190" height="190" rx="12" fill="#faf7fc" stroke="#835b96" stroke-width="2"/>
  <text x="24" y="70" class="d-title">your computer</text>
  <rect x="24" y="86" width="158" height="52" rx="8" fill="#f3ac05"/><text x="36" y="108" class="d-strong">my_project/</text><text x="36" y="127" class="d-small">output/ report/</text>
  <text x="24" y="170" class="d-small">computed once,</text><text x="24" y="190" class="d-small">stored as you go</text>
  <path d="M206 135 H 354" stroke="#3f3f3f" stroke-width="3" fill="none" marker-end="url(#arrow)"/>
  <text x="212" y="120" class="d-strong">just copy it</text>
  <text x="212" y="158" class="d-small">cp, rsync, scp,</text><text x="212" y="176" class="d-small">a shared folder...</text>
  <defs><marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 L10 5 L0 10 z" fill="#3f3f3f"/></marker></defs>
  <rect x="362" y="40" width="190" height="190" rx="12" fill="#faf7fc" stroke="#835b96" stroke-width="2"/>
  <text x="378" y="70" class="d-title">anyone else</text>
  <g class="d-block"><rect x="378" y="84" width="158" height="30" rx="6"/><text x="390" y="104" class="d-small">pandas, R, Spark, DuckDB</text></g>
  <g class="d-block"><rect x="378" y="124" width="158" height="30" rx="6"/><text x="390" y="144" class="d-small">any Parquet reader</text></g>
  <g class="d-block d-new"><rect x="378" y="164" width="158" height="30" rx="6"/><text x="390" y="184" class="d-small">enb: continues from it</text></g>
  <text x="378" y="216" class="d-small">no database, no export step</text>
</svg>'''

def highlight(code, lexer="python"):
    lexer = {"python": pygments.lexers.PythonLexer(), "bash": pygments.lexers.BashLexer(),
             "text": pygments.lexers.TextLexer(), "latex": pygments.lexers.TexLexer(),
             "markdown": pygments.lexers.MarkdownLexer()}[lexer]
    return pygments.highlight(code, lexer, pygments.formatters.HtmlFormatter(cssclass="highlight")).rstrip("\n")


def make_data(folder):
    """60 synthetic raw images (8 and 16 bits, three sizes, named with their geometry as enb expects), 150 text files,
    and the zip plugin."""
    import numpy as np
    rng = np.random.default_rng(3)
    os.makedirs(os.path.join(folder, "datasets"))
    for i in range(60):
        side = (160, 224, 288)[i % 3]
        y, x = np.mgrid[0:side, 0:side]
        makers = dict(
            gradient=lambda r: x * r.uniform(0.3, 0.9) + y * r.uniform(0.1, 0.6) + r.normal(0, r.uniform(1, 8), x.shape),
            noisy=lambda r: 128 + r.normal(0, r.uniform(8, 60), x.shape),
            rings=lambda r: 128 + 90 * np.sin(np.hypot(x - side / 2, y - side / 2) / r.uniform(4, 14)) + r.normal(0, r.uniform(2, 14), x.shape),
            stripes=lambda r: 128 + 100 * np.sign(np.sin(x / r.uniform(5, 20))) + r.normal(0, r.uniform(1, 10), x.shape))
        kind = list(makers)[i % 4]
        data = makers[kind](rng)
        sixteen = i % 5 == 4
        if sixteen:
            data = data * 250 + rng.normal(0, 40, x.shape)
        dtype, type_name = ("<u2", "u16le") if sixteen else ("u1", "u8be")
        data.clip(0, 2 ** (16 if sixteen else 8) - 1).astype(dtype).tofile(
            os.path.join(folder, "datasets", f"{kind}{i:02d}-{type_name}-1x{side}x{side}.raw"))
    os.makedirs(os.path.join(folder, "texts"))
    words = np.array("the of and to in is that for it as was with be by on not he this are or his from at which".split()
                     + [f"word{k}" for k in range(6000)])
    zipf = 1 / np.arange(1, len(words) + 1)
    for i in range(150):
        rows = rng.choice(words, (int(rng.integers(300, 8000)), 9), p=zipf / zipf.sum())
        with open(os.path.join(folder, "texts", f"text_{i:03d}.txt"), "w") as file:
            file.write("\n".join(" ".join(row) for row in rows) + "\n")
    os.makedirs(os.path.join(folder, "music"))
    artists = [f"{a} {b}" for a, b in zip(
        ["The Quiet", "Velvet", "Paper", "Midnight", "Copper", "Glass", "Northern", "Slow", "Neon", "Little", "Old", "Wild"] * 5,
        ["Lanterns", "Harbor", "Engines", "Orchard", "Signals", "Gardens", "Rivers", "Parade", "Echoes", "Windows"] * 6)][:60]
    weights = 1 / np.arange(1, 61) ** 0.9
    names = rng.choice(artists, 2500, p=weights / weights.sum())
    for i, artist in enumerate(names):
        tag = b"TAG" + f"Track {i:04d}".encode().ljust(30, b"\0") + artist.encode().ljust(30, b"\0") \
              + b"Album".ljust(30, b"\0") + b"2024" + b"".ljust(30, b"\0") + b"\xff"
        with open(os.path.join(folder, "music", f"track{i:04d}.mp3"), "wb") as file:
            file.write(rng.bytes(int(rng.integers(2000, 6000))) + tag)
    subprocess.run([sys.executable, "-m", "enb", "install", "zip", "plugins"], cwd=folder, check=True,
                   env=dict(os.environ, PYTHONPATH=os.path.dirname(HERE)), stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)


#: Names of the slides whose files (png, gif) are rewritten: by default all; ``FRONTPAGE_ONLY=scatter,rep_run`` (comma-separated)
#: rewrites only those and leaves the files of the others as they are (the examples are all run anyway, and the html is always complete)
ONLY = {name for name in os.environ.get("FRONTPAGE_ONLY", "").split(",") if name} or None


def selected(name):
    """Whether the files of the slide `name` are written in this run (see ONLY)."""
    return ONLY is None or name in ONLY


ENB_GIF = os.environ.get("ENB_GIF", os.path.join(HERE, "enb_gif.py"))  # records a terminal (tmux) and renders the GIF
#: Examples whose execution is captured as a terminal GIF: name -> size of the terminal (columns x rows). The captures are
#: real runs of `enb run <script> -vv` (the live screen of enb run) typed in a terminal (tmux, see enb_gif.py), in a project
#: where the container image of enb run was already built (see `prepare_enb_run`)
EXECUTIONS = {"music": "92x16", "ports": "92x16", "birthday": "92x16", "pi": "92x16", "texts": "92x18", "compression": "92x22", "rows": "92x16"}
#: Options of `enb run` that an example needs (they go before the stage): the port scan looks for the servers of this computer
ENGINE_OPTIONS = {"ports": ' --engine-opts "--network=host"'}
#: Code that the page does not show, before an example (the dummy servers that the port scan finds)
#: Helper process that listens on a few ports, which the port scan example finds
SERVERS = "import socket, time\nservers = []\nfor port in (40123, 45678, 52000, 58008):\n    server = socket.socket()\n    server.bind(('127.0.0.1', port))\n    server.listen()\n    servers.append(server)\ntime.sleep(36000)\n"
#: The lossless experiment that the plotting slides analyze
HIDDEN = {"hbar": '''\
class MyExperiment(enb.compression.LosslessCompressionExperiment):
    def column_space_saving_percent(self, sample, row):
        return 100 * (1 - 1 / row["compression_ratio_dr"])

codecs = [LZ77Huffman(), BZIP2()] + [LZMA(compression_level=l) for l in (1, 5, 9)]
experiment = MyExperiment(codecs=codecs)
'''}


PROMPT = r"wait:^\$ *$"


def prepare_enb_run(workdir):
    """A folder with an `enb` command (the one that runs this script) for the shell of the captures, and the container image
    of the project built, so that no capture shows the build. Return the environment of the captures."""
    import stat
    bin_dir = os.path.join(workdir, ".bin")
    os.makedirs(bin_dir, exist_ok=True)
    wrapper = os.path.join(bin_dir, "enb")
    with open(wrapper, "w", encoding="utf-8") as file:
        file.write(f'#!/bin/sh\nexec "{sys.executable}" -m enb "$@"\n')
    os.chmod(wrapper, os.stat(wrapper).st_mode | stat.S_IEXEC)
    environment = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"],
                       PYTHONPATH=os.path.dirname(HERE) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    build_image(workdir, environment)
    return environment


def build_image(folder, environment):
    """Run a trivial stage with `enb run` in the project `folder`, which builds its container image (once)."""
    with open(os.path.join(folder, "s0_warm.py"), "w", encoding="utf-8") as file:
        file.write("print('ready')\n")
    subprocess.run(["enb", "run", "s0_warm.py"], cwd=folder, check=True, env=environment, stdout=subprocess.DEVNULL)
    os.rename(os.path.join(folder, "s0_warm.py"), os.path.join(folder, "done_warm.py"))


def record_gif(name, code, show, folder, hidden, environment, command_options="", script=None, title="enb run"):
    """Run the example as a stage script (``s0_<name>.py``) with `enb run <script> -vv` typed in a terminal and render the
    recording as a GIF. Return the file name of the GIF."""
    script = script or f"s0_{name}.py"
    with open(os.path.join(folder, script), "w", encoding="utf-8") as file:
        file.write(hidden + code.split("#--plot--\n")[0] + (f"\nimport sys\nimport pandas as pd\n"
                   f"with pd.option_context('display.width', 78, 'display.max_columns', 8, 'display.precision', 3, "
                   f"'display.max_colwidth', 30):\n    sys.stdout.write(str({show}) + '\\n')\n" if show else ""))
    return record_steps(name, folder, ["type:clear", "mark:", f"type:enb run{command_options} {script} -vv", PROMPT, "sleep:1"],
                        environment, title)


def record_steps(name, folder, steps, environment, title="enb run", keep_stages=False):
    """Type the `steps` in a shell in `folder` (see enb_gif.py) and render the GIF OUT_DIR/<name>.gif. Return its file name."""
    cast = os.path.join(folder, f"{name}.cast")
    gif = os.path.join(OUT_DIR, f"{name}.gif")
    command = [sys.executable, ENB_GIF, "record", "--size", EXECUTIONS[name], "--out", cast, "--cwd", folder]
    for step in steps:
        command += ["--step", step]
    subprocess.run(command, check=True, env=environment, stdout=subprocess.DEVNULL)
    # real time (no speed-up, pauses not shortened): the time counters of the screen are true
    subprocess.run([sys.executable, ENB_GIF, "render", cast, "--out", gif, "--title", title, "--speed", "1",
                    "--max-gap", "3600", "--fps", "6", "--font-size", "16", "--max-kb", "2000", "--hold", "3.5"], check=True, stdout=subprocess.DEVNULL)
    for script in [] if keep_stages else glob.glob(os.path.join(folder, "s[0-9]*_*.py")):  # the stage list of the next capture has only its own script
        os.rename(script, os.path.join(folder, "done_" + os.path.basename(script)))
    return f"{name}.gif"


def record_limits(workdir, environment):
    """The CPU and memory limits example, alone in its project: the command that the slide shows, typed as it is."""
    folder = os.path.join(workdir, "limits")
    os.makedirs(folder)
    with open(os.path.join(folder, "s0_limits.py"), "w", encoding="utf-8") as file:
        file.write("import enb\n\n" + OTHER_SLIDES["limits"]["code"])
    EXECUTIONS["limits"] = "92x16"
    # a first, quick run (its results are kept apart) builds the container image: the capture does not show it
    return record_steps("limits", folder, ["type:enb run -q --persistence_dir warm_persistence", PROMPT, "type:clear", "mark:",
                                           "type:enb run -vv --cpu_limit 4 --memory_limit 50%", PROMPT, "sleep:1"], environment)


def spreadsheet_screenshot(folder, store):
    """Export the table with ``enb csv`` and open the CSV in LibreOffice Calc (under a virtual display): a real screenshot.
    Return the file name of the png."""
    done = subprocess.run([sys.executable, "-m", "enb", "csv", f"output/persistence/{store}"], cwd=folder, check=False,
                          env=dict(os.environ, PYTHONPATH=os.path.dirname(HERE)), stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"enb csv failed ({done.returncode}):\n{done.stdout}")
    csv_path = glob.glob(os.path.join(folder, "output", "persistence", "*.csv"))[0]
    with open(csv_path, encoding="utf-8") as file:
        head = [line.rstrip("\n") for _, line in zip(range(5), file)]
    EXTRAS["csv"] = [("CSV output (trimmed)", highlight("\n".join((line[:104] + " ...") if len(line) > 104 else line
                                                                   for line in head), "text"))]
    if not selected("csv"):
        return "csv.png"  # the screenshot is kept as it is
    raw = os.path.join(folder, "calc.png")
    script = os.path.join(folder, "calc.sh")
    with open(script, "w") as file:
        file.write(f'''#!/bin/bash
export HOME=$(mktemp -d)
soffice --calc --norestore --nologo --nolockcheck --infilter="CSV:44,34,76,1,1/9/3/9/4/9" "{csv_path}" >/dev/null 2>&1 &
sleep 14
xdotool mousemove 1335 126 click 1   # closes the notice about the interface plugins
sleep 2
import -window root "{raw}"
kill %1 2>/dev/null
''')
    subprocess.run(["xvfb-run", "-a", "-s", "-screen 0 1400x520x24", "bash", script], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    image = Image.open(raw).convert("RGB")
    import numpy as np  # the virtual screen is larger than the window: crop to the window (no black margins)
    lit = np.array(image).sum(axis=2) > 0
    columns, rows = np.where(lit.mean(axis=0) > 0.3)[0], np.where(lit.mean(axis=1) > 0.3)[0]
    image = image.crop((int(columns.min()), int(rows.min()), int(columns.max()) + 1, int(rows.max()) + 1))
    image.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(
        os.path.join(OUT_DIR, "csv.png"), optimize=True)
    return "csv.png"


def last_box(text):
    """The last progress box (from its top border to its bottom border) of the captured output, without ANSI codes."""
    text = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", text)
    lines = text.splitlines()
    tops = [i for i, line in enumerate(lines) if line.startswith("╭")]
    bottoms = [i for i, line in enumerate(lines) if line.startswith("╰")]
    if not tops or not bottoms or bottoms[-1] < tops[-1]:
        return None
    box = lines[tops[-1]:bottoms[-1] + 1]
    return "\n".join(line.rstrip() for line in box)


def run_example(name, pattern, code, show, folder, namespace, hidden=""):
    """Execute the code in the shared folder. Return the path of the (png) figure it wrote (or None) and the text
    of the expression `show` (or None)."""
    import enb
    import pandas as pd
    enb.config.options.plot_dir = os.path.join(folder, "output", name)
    enb.config.options.analysis_dir = os.path.join(folder, "output", name)
    enb.config.options.persistence_dir = os.path.join(folder, "output", "persistence")
    enb.config.options.base_dataset_dir = os.path.join(folder, "datasets")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    enb.config.options.verbose = 1  # the progress box is printed (its final state, when not in a terminal)
    sys.stdout.flush()
    capture = tempfile.TemporaryFile(mode="w+b")
    saved_fd = os.dup(1)
    os.dup2(capture.fileno(), 1)
    try:
        exec(compile(hidden + code, f"<{name}>", "exec"), namespace)
        enb.run_stage()  # what a script does when it ends: draw the declared plots
    finally:
        sys.stdout.flush()
        os.dup2(saved_fd, 1)
        os.close(saved_fd)
    capture.seek(0)
    progress = last_box(capture.read().decode("utf-8", "replace"))
    output = None
    if show:
        with pd.option_context("display.width", 78, "display.max_columns", 8, "display.precision", 3,
                               "display.max_colwidth", 30):
            output = str(eval(show, namespace))
    figure = None
    if pattern:
        found = sorted(glob.glob(os.path.join(folder, "output", name, "**", pattern + ".png"), recursive=True))
        if not found:
            raise RuntimeError(f"Example {name} did not write a png matching {pattern}; there are "
                               f"{sorted(glob.glob(os.path.join(folder, 'output', '**', '*.png'), recursive=True))}")
        figure = found[0]
    return figure, output, progress


def slide_html(title, code_html, side_html, output=None, wide=False, goal=None, execution=None,
               label="Python code", side_label="Output", stack=False, sections=(), big_plot=False, extra_class=""):
    """One slide. With code: the goal is the title, then the sections "Python code", "Progress" (the final state of the
    "Execution" (a capture of the run in a terminal) and "Output" (the printed result, or the figure at the side). Without code, the
    title goes above."""
    heading = f'<h3 class="enb-slide-title" title="{html.escape(title)}">{html.escape(goal or title)}</h3>'
    if code_html:
        parts = ([] if side_html else [heading]) + [f'<div class="enb-section">{label}</div>', code_html]
        for section_label, section_html in sections:
            parts += [f'<div class="enb-section">{section_label}</div>', section_html]
        if execution:
            parts += ['<div class="enb-section">Execution</div>',
                      f'<img class="enb-execution" src="_static/frontpage/gallery/{execution}" '
                      f'alt="Terminal capture of the run">']
        if output:
            parts += ['<div class="enb-section">Output</div>', f'<pre class="enb-output">{html.escape(output)}</pre>']
        code_block = '<div class="enb-slide-code">' + "".join(parts) + "</div>"
        outside = heading.replace("enb-slide-title", "enb-slide-title enb-slide-title-wide") if side_html else ""
        if side_html and side_label:
            side_html = f'<div class="enb-section">{side_label}</div>' + side_html
    else:
        code_block, outside = "", heading.replace("enb-slide-title", "enb-slide-title enb-slide-title-free")
    return f'''<figure class="enb-slide{" enb-slide-wide" if wide else ""}{" enb-slide-stack" if stack else ""}{" enb-slide-bigplot" if big_plot else ""}{" " + extra_class if extra_class else ""}">
  {outside}
  {code_block}
  <div class="enb-slide-plot">{side_html}</div>
</figure>'''


PANEL_TITLES = {
    "flexible": "Flexible: any computer-based experiment",
    "reproducible": "Reproducible: containers, multiplatform, standard formats",
    "reports": "Easy result reporting: plots and tables declared once, embedded in documents by key",
    "fast": "Fast & self-calibrating: parallel by default, on one computer or a cluster",
    "multisession": "Multisession: results are appended across multiple runs, only what is new is computed",
}


#: Side-by-side slides where the figure gets most of the width (their code lines must be short)
BIG_PLOT = {"compression"}

#: Slides whose output reads better below the code than next to it
STACKED = {"scatter", "boxplot", "hbar", "histogram", "ieee", "cdf", "facets", "surface", "contour", "line", "baseline", "dict", "colormap", "layout", "store_blocks", "store_copy", "table", "csv", "sessions", "interrupted", "cluster", "limits"}


def number_examples(slides):
    """Prefix the examples of a panel with "Example 1:", "Example 2:"..."""
    out, count = [], 0
    for slide in slides:
        if "@EX@" in slide:
            count += 1
            slide = slide.replace("@EX@", f"Example {count}:")
        out.append(slide)
    return out


def carousel_html(key, slides):
    return (f'<div class="enb-panel" data-panel="{key}">\n<h2 class="enb-panel-title">{html.escape(PANEL_TITLES[key])}</h2>\n<div class="enb-carousel">\n<div class="enb-slides">\n'
            + "\n".join(slides) + '\n</div>\n<div class="enb-controls">\n'
            '<button type="button" class="enb-prev" aria-label="Previous example">&#10094;</button>\n'
            '<div class="enb-dots"></div>\n'
            '<button type="button" class="enb-next" aria-label="Next example">&#10095;</button>\n'
            '</div>\n</div>\n</div>\n')


def store_listing(folder, store):
    """The real content of the persistence folder of a table, as a tree with file sizes."""
    lines = ["output/persistence/", f"    {store}/"]
    for name in sorted(os.listdir(os.path.join(folder, "output", "persistence", store))):
        if name.endswith(".lock"):
            continue
        size = os.path.getsize(os.path.join(folder, "output", "persistence", store, name))
        lines.append(f"        {name:<34} {size / 1024:6.1f} KB")
    return "\n".join(lines) + "\n"


EXTRAS = {}  # name -> [(label, html)]: real outputs shown under the code of an example


def main():
    helper = subprocess.Popen([sys.executable, "-c", SERVERS])
    atexit.register(helper.terminate)
    time.sleep(1)
    os.makedirs(OUT_DIR, exist_ok=True)
    by_name = {}
    with tempfile.TemporaryDirectory(prefix="enb-gallery-") as workdir:
        make_data(workdir)
        environment = prepare_enb_run(workdir)
        import enb
        enb.config.options.project_root = workdir  # as in a project: the indices of the tables are relative to it
        os.chdir(workdir)  # the worker processes (created later) inherit it: the shown relative paths work
        namespace = {"__name__": "__main__"}
        for index, (name, title, code_unused, pattern, show, code) in enumerate(
                [(r[0], r[1], None, r[2], r[3], r[4].replace("#--plot--\n", "")) for r in RUNS]):
            if name not in EXECUTIONS:
                gif = None
            elif selected(name):
                gif = record_gif(name, RUNS[index][4], show, workdir, PRELUDE + HIDDEN.get(name, ""), environment,
                                 ENGINE_OPTIONS.get(name, ""))
            else:
                gif = f"{name}.gif"  # kept as it is
            figure_path, output, progress = run_example(name, pattern, code, show, workdir, namespace,
                                              (PRELUDE if index == 0 else "") + HIDDEN.get(name, ""))
            if figure_path:
                if selected(name):
                    figure = Image.open(figure_path).convert("RGBA")  # transparent background, as enb saves it
                    figure = figure.resize((WIDTH, int(figure.height * WIDTH / figure.width)), Image.LANCZOS)
                    figure = figure.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
                    figure.save(os.path.join(OUT_DIR, f"{name}.png"), optimize=True)
                side = f'<img src="_static/frontpage/gallery/{name}.png" alt="{html.escape(title)}">'
            else:
                side = '<div class="enb-output-note">Result:</div>' if False else ""
            if name == "table":
                tex = glob.glob(os.path.join(workdir, "output", name, "**", "*.tex"), recursive=True)
                if tex:
                    lines = open(sorted(tex)[0], encoding="utf-8").read().splitlines()
                    EXTRAS[name] = [("LaTeX output (trimmed)", highlight("\n".join(lines[:14] + (["..."] if len(lines) > 14 else [])), "latex"))]
            by_name[name] = (title, code, output, side, gif)
        # The persistence folder, as it was really written, and read back with plain pandas
        import pandas as pd
        store = "MyExperiment.parquet"
        read_code = f'import pandas as pd\n\ndf = pd.read_parquet("output/persistence/{store}")\nprint(df.shape)\n'
        shape = pd.read_parquet(os.path.join(workdir, "output", "persistence", store)).shape
        listing = store_listing(workdir, store)
        import enb.tables._storage  # pylint: disable=import-outside-toplevel
        enb.tables._storage._release_all_writers()  # the tables of this process hold their locks until it ends; `enb csv` needs it
        csv_png = spreadsheet_screenshot(workdir, store)
        if selected("limits"):
            record_limits(workdir, environment)
        report_slides = frontpage_reports.build(workdir, environment, sys.modules[__name__])
    html_slides = {}
    for name, (title, code, output, side, gif) in by_name.items():
        if side:
            html_slides[name] = slide_html(title, highlight(code), side, goal="@EX@ " + GOALS.get(name, title), stack=name in STACKED, big_plot=name in BIG_PLOT,
                                      sections=EXTRAS.get(name, ()), execution=gif, side_label="Plot" if gif else "Output")
        else:  # code with its real output, on the left; nothing at the side
            html_slides[name] = slide_html(title, highlight(code), "", output=None if gif else output, execution=gif, wide=False, goal="@EX@ " + GOALS.get(name, title))
    html_slides["store_blocks"] = slide_html(
        "A table is a folder: a manifest and immutable Parquet blocks (the listing is the real one)",
        highlight(listing, "text"), SVG_BLOCKS.replace("@STORE@", store), goal=GOALS["store_blocks"],
        label="Files on disk", side_label="How it is stored", stack=True)
    html_slides["store_copy"] = slide_html(
        "Copy the folder, and anything that reads Parquet can use it",
        highlight(read_code), SVG_COPY, output=f"{shape}", goal=GOALS["store_copy"],
        side_label="In short", stack=True)
    html_slides["csv"] = slide_html(
        "CSV on demand: the same table opens in any spreadsheet",
        highlight(f"$ enb csv output/persistence/{store}\n", "bash"),
        f'<img src="_static/frontpage/gallery/{csv_png}" alt="The CSV of the experiment opened in LibreOffice Calc">',
        goal=GOALS["csv"], label="Command", side_label="Opened in a spreadsheet", stack=True,
        sections=EXTRAS.get("csv", ()))
    html_slides.update(report_slides)
    for name, slide in OTHER_SLIDES.items():
        html_slides[name] = slide_html(slide["title"], highlight(slide["code"], slide["lexer"]) if slide["code"] else "",
                                       slide["side"], wide=not slide["code"], goal=GOALS.get(name),
                                       label=slide.get("label", "Python code"), side_label=slide.get("side_label", None),
                                       stack=name in STACKED, execution=slide.get("execution"),
                                       sections=[(label, highlight(text, "text")) for label, text in slide.get("files", ())])
    with open(HTML_PATH, "w", encoding="utf-8") as file:
        file.write("".join(carousel_html(key, number_examples([html_slides[n] for n in names])) for key, names in PANELS))
    print(f"Wrote {len(PANELS)} panels to {HTML_PATH}")


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(HERE))
    main()
