#!/usr/bin/env python3
"""Generate the panels of the front page of the documentation.

The banner of the front page has one button per strong point of enb; each one selects a carousel of examples. Here
the examples are defined, and the plots of the code examples are produced by running exactly the code that is shown
(so code and figure always match).

Usage (from this folder, with enb importable):
    python3 frontpage_gallery.py

The data are synthetic and generated here: 6 small raw images, 12 small text files and the codecs of the `zip` plugin
(`enb install zip`). Writes source/_static/frontpage/gallery/<name>.png and source/_frontpage_carousel.html (which
index.rst includes).
"""
import glob
import html
import os
import subprocess
import sys
import tempfile

import pygments
import pygments.formatters
import pygments.lexers
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "source", "_static", "frontpage", "gallery")
HTML_PATH = os.path.join(HERE, "source", "_frontpage_carousel.html")
WIDTH = 1000

# Not shown in the page: the imports and the codecs of the zip plugin (installed with `enb install zip plugins`).
PRELUDE = '''\
import glob
import enb
from plugins import LZ77Huffman, LZMA, BZIP2
'''

# Code slides that produce a figure. They run in order, in one folder, sharing the persistence and the variables.
# name, caption, output file pattern, code (what the reader sees is exactly what runs, after the prelude).
CODE_SLIDES = [
    ("texts", "Your own experiment: columns are methods", "*scatter*", '''\
class TextStats(enb.atable.ATable):
    def column_lines(self, index, row):
        return len(open(index).read().splitlines())

    def column_words(self, index, row):
        return len(open(index).read().split())

df = TextStats().get_df(target_indices=glob.glob("texts/*.txt"))

enb.aanalysis.TwoNumericAnalyzer().get_df(
    full_df=df, target_columns=[("lines", "words")],
    selected_render_modes="scatter")
'''),
    ("hbar", "Provided experiments: lossless compression of your images", "*hbar*", '''\
codecs = [LZ77Huffman(), LZMA(), BZIP2()]
df = enb.icompression.LosslessCompressionExperiment(codecs=codecs).get_df()

enb.aanalysis.ScalarNumericAnalyzer().get_df(
    full_df=df, target_columns=["bpppc"], group_by="task_label",
    selected_render_modes="hbar")
'''),
    ("scatter", "Any two columns: rate against time, one color per codec", "*scatter*", '''\
enb.aanalysis.TwoNumericAnalyzer().get_df(
    full_df=df, target_columns=[("bpppc", "compression_time_seconds")],
    group_by="task_label", legend_column_count=3,
    selected_render_modes="scatter")
'''),
    ("boxplot", "Extend them: subclass and add your own columns", "*boxplot*", '''\
class MyExperiment(enb.icompression.LosslessCompressionExperiment):
    def column_space_saving_percent(self, index, row):
        return 100 * (1 - 1 / row["compression_ratio_dr"])

df = MyExperiment(codecs=codecs).get_df()  # only the new column is computed

analyzer = enb.aanalysis.ScalarNumericAnalyzer()
analyzer.show_individual_samples = True
analyzer.get_df(
    full_df=df, target_columns=["space_saving_percent"],
    group_by="task_label", selected_render_modes="boxplot")
'''),
    ("histogram", "Distributions, grouped by any column", "*histogram*", '''\
enb.aanalysis.ScalarNumericAnalyzer().get_df(
    full_df=df, target_columns=["space_saving_percent"],
    group_by="type_name", combine_groups=True,
    selected_render_modes="histogram")
'''),
    ("table", "Tables for your paper, as an image and as LaTeX", "*table*", '''\
enb.aanalysis.ScalarNumericJointAnalyzer().get_df(
    full_df=df,
    target_columns=[("task_label", "type_name", "compression_ratio")])
'''),
]

# Slides that do not run code: shown with their own code-like text (lexer: text, or bash) and side content in html.
GIF = '<img src="_static/frontpage/live_report.gif" alt="The live progress box of enb: two stages and one increment">'
OTHER_SLIDES = {
    "layout": dict(
        title="A project is a folder of stages",
        lexer="text",
        code='''\
my_project/
    s0_make_data.py
    s1_experiment.py
    s2_plots.py
    datasets/
    persistence/
    plots/

$ enb run          # every stage, in order, in a container
$ enb run s1       # only one
$ enb clean        # remove what enb run keeps
''',
        side='''<ul class="enb-points">
  <li>Every stage runs in the same container image, with the pinned versions of its dependencies.</li>
  <li>Inputs, results and plots live in the project folder.</li>
  <li>The same project runs on one computer or on a cluster: <code>enb run --ssh_csv</code>.</li>
</ul>'''),
    "persist": dict(
        title="Results are stored as Parquet, and exported on demand",
        lexer="text",
        code='''\
persistence/
    CompressionExperiment.parquet/
analysis/
    ..._table.tex
plots/
    ..._hbar.pdf
    ..._scatter.png

$ enb csv          # tables to CSV
''',
        side='''<ul class="enb-points">
  <li>Parquet: open it with pandas, R, Spark or any other Parquet reader.</li>
  <li>CSV, LaTeX tables and PDF or PNG figures, ready to attach to a paper.</li>
  <li>Share the project folder: whoever gets it can inspect the raw data.</li>
</ul>'''),
    "progress": dict(
        title="A live box while it runs, on every computer",
        lexer=None, code=None, side=GIF),
    "resume": dict(
        title="Run a part, add more, continue",
        lexer="bash",
        code='''\
$ enb run s0     # the first 64 images
$ cp more/* datasets/
$ enb run s0     # only the 32 new ones
$ enb run s1     # analysis of all 96
''',
        side='''<ul class="enb-points">
  <li>Run only what you need: one stage, or a few datasets.</li>
  <li>Add datasets later: only the new rows are computed.</li>
  <li>Add a column to your table: only that column is computed.</li>
  <li>Interrupted? Run it again: it continues from what was already saved.</li>
</ul>'''),
    "resume_gif": dict(
        title="Two stages and one increment, as shown while running",
        lexer=None, code=None, side=GIF),
}

# Panels: key, the slides each button of the banner shows (names of CODE_SLIDES or OTHER_SLIDES)
PANELS = [
    ("flexible", ["texts", "hbar", "boxplot"]),
    ("reproducible", ["layout", "progress"]),
    ("disseminable", ["persist", "table"]),
    ("plotting", ["hbar", "scatter", "boxplot", "histogram", "table"]),
    ("progress", ["progress", "resume_gif"]),
    ("resumable", ["resume", "resume_gif"]),
]


def highlight(code, lexer="python"):
    lexer = {"python": pygments.lexers.PythonLexer(), "bash": pygments.lexers.BashLexer(),
             "text": pygments.lexers.TextLexer()}[lexer]
    return pygments.highlight(code, lexer, pygments.formatters.HtmlFormatter(cssclass="highlight")).rstrip("\n")


def make_data(folder):
    """Six synthetic raw images (8 and 16 bits, named with their geometry as enb expects), twelve text files, and the
    zip plugin."""
    import numpy as np
    rng = np.random.default_rng(3)
    y, x = np.mgrid[0:256, 0:256]
    images = dict(
        gradient=(x * 0.6 + y * 0.4 + rng.normal(0, 3, x.shape), "u1", "u8be"),
        noisy=(128 + rng.normal(0, 40, x.shape), "u1", "u8be"),
        rings=(128 + 90 * np.sin(np.hypot(x - 128, y - 128) / 9) + rng.normal(0, 6, x.shape), "u1", "u8be"),
        stripes=(128 + 100 * np.sign(np.sin(x / 11)) + rng.normal(0, 2, x.shape), "u1", "u8be"),
        smooth16=(20000 + 15000 * np.sin(x / 40) * np.cos(y / 55) + rng.normal(0, 30, x.shape), "<u2", "u16le"),
        sensor16=(9000 + rng.gamma(2, 500, x.shape), "<u2", "u16le"))
    os.makedirs(os.path.join(folder, "datasets"))
    for name, (data, dtype, type_name) in images.items():
        bits = 8 if dtype == "u1" else 16
        data.clip(0, 2 ** bits - 1).astype(dtype).tofile(
            os.path.join(folder, "datasets", f"{name}-{type_name}-1x256x256.raw"))
    os.makedirs(os.path.join(folder, "texts"))
    words = "the of and to in is that for it as was with be by on not he this are or his from at which".split()
    for i in range(12):
        lines = int(rng.integers(5, 60))
        with open(os.path.join(folder, "texts", f"text_{i:02d}.txt"), "w") as file:
            for _ in range(lines):
                file.write(" ".join(rng.choice(words, int(rng.integers(3, 14)))) + "\n")
    subprocess.run([sys.executable, "-m", "enb", "install", "zip", "plugins"], cwd=folder, check=True,
                   env=dict(os.environ, PYTHONPATH=os.path.dirname(HERE)), stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)


def run_example(name, pattern, code, folder, namespace, hidden=""):
    """Execute the code in the shared folder and return the path of the (png) figure it wrote."""
    import enb
    cwd = os.getcwd()
    os.chdir(folder)
    try:
        enb.config.options.plot_dir = os.path.join(folder, "plots", name)
        enb.config.options.analysis_dir = os.path.join(folder, "analysis", name)
        enb.config.options.persistence_dir = os.path.join(folder, "persistence")
        enb.config.options.base_dataset_dir = os.path.join(folder, "datasets")
        sys.path.insert(0, folder)
        exec(compile(hidden + code, f"<{name}>", "exec"), namespace)
    finally:
        os.chdir(cwd)
    found = sorted(glob.glob(os.path.join(folder, "plots", name, "**", pattern + ".png"), recursive=True))
    if not found:
        raise RuntimeError(f"Example {name} did not write a png matching {pattern}")
    return found[0]


def slide_html(title, code_html, side_html, wide=False):
    code_block = f'<div class="enb-slide-code">{code_html}</div>' if code_html else ""
    return f'''<figure class="enb-slide{" enb-slide-wide" if wide else ""}">
  {code_block}
  <div class="enb-slide-plot">{side_html}</div>
  <figcaption>{html.escape(title)}</figcaption>
</figure>'''


def carousel_html(key, slides):
    return (f'<div class="enb-panel" data-panel="{key}">\n<div class="enb-carousel">\n<div class="enb-slides">\n'
            + "\n".join(slides) + '\n</div>\n<div class="enb-controls">\n'
            '<button type="button" class="enb-prev" aria-label="Previous example">&#10094;</button>\n'
            '<div class="enb-dots"></div>\n'
            '<button type="button" class="enb-next" aria-label="Next example">&#10095;</button>\n'
            '</div>\n</div>\n</div>\n')


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    by_name = {}
    with tempfile.TemporaryDirectory(prefix="enb-gallery-") as workdir:
        make_data(workdir)
        os.chdir(workdir)  # the worker processes (created later) inherit it: the shown relative paths work
        namespace = {"__name__": "__main__"}
        for index, (name, title, pattern, code) in enumerate(CODE_SLIDES):
            figure = Image.open(run_example(name, pattern, code, workdir, namespace,
                                            PRELUDE if index == 0 else "")).convert("RGBA")
            background = Image.new("RGBA", figure.size, "white")
            background.alpha_composite(figure)
            figure = background.convert("RGB")
            figure = figure.resize((WIDTH, int(figure.height * WIDTH / figure.width)), Image.LANCZOS)
            figure = figure.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
            figure.save(os.path.join(OUT_DIR, f"{name}.png"), optimize=True)
            by_name[name] = slide_html(
                title, highlight(code),
                f'<img src="_static/frontpage/gallery/{name}.png" alt="{html.escape(title)}">')
    for name, slide in OTHER_SLIDES.items():
        by_name[name] = slide_html(slide["title"], highlight(slide["code"], slide["lexer"]) if slide["code"] else "",
                                   slide["side"], wide=not slide["code"])
    with open(HTML_PATH, "w", encoding="utf-8") as file:
        file.write("".join(carousel_html(key, [by_name[n] for n in names]) for key, names in PANELS))
    print(f"Wrote {len(PANELS)} panels to {HTML_PATH}")


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(HERE))
    main()
