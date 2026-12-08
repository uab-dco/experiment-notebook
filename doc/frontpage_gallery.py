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
import numpy as np
import enb
from plugins import LZ77Huffman, LZMA, BZIP2
'''

# Everything that runs, in order, in one folder, sharing the persistence and the variables. Each entry:
# name, caption, code (what the reader sees is exactly what runs, after the prelude), the pattern of the png it
# produces (or None), and an expression whose value is shown as the output (or None).
RUNS = [
    ("pi", "Not only files: an experiment can be anything computable", None, "df.reset_index(drop=True)[['index', 'estimate']]", '''\
class MonteCarloPi(enb.atable.ATable):
    def column_estimate(self, index, row):
        points = np.random.rand(index, 2)
        return 4 * np.mean(np.hypot(*points.T) < 1)

df = MonteCarloPi().get_df(target_indices=[10, 1000, 100000])
'''),
    ("texts", "A table whose rows are files and whose columns are Python methods", None, "df.reset_index(drop=True)[['index', 'lines', 'words']].head(5)", '''\
class TextStats(enb.atable.ATable):
    def column_lines(self, index, row):
        return len(open(index).read().splitlines())

    def column_words(self, index, row):
        return len(open(index).read().split())

df = TextStats().get_df(target_indices=glob.glob("texts/*.txt"))
'''),
    ("provided", "Provided experiments: codecs on your images, measured for you", None, "df.reset_index(drop=True)[['task_label', 'bpppc', 'compression_ratio', 'compression_time_seconds']].head(6)", '''\
codecs = [LZ77Huffman(), LZMA(), BZIP2()]
df = enb.icompression.LosslessCompressionExperiment(codecs=codecs).get_df()
'''),
    ("sweep", "Sweep a parameter: one task per value", None, "sweep.reset_index(drop=True)[['task_label', 'bpppc']].groupby('task_label').mean()", '''\
levels = [LZMA(compression_level=level) for level in (1, 5, 9)]
sweep = enb.icompression.LosslessCompressionExperiment(codecs=levels).get_df()
'''),
    ("subclass", "Extend them: subclass and add your own columns", None, "df.reset_index(drop=True)[['task_label', 'compression_ratio', 'space_saving_percent']].head(6)", '''\
class MyExperiment(enb.icompression.LosslessCompressionExperiment):
    def column_space_saving_percent(self, index, row):
        return 100 * (1 - 1 / row["compression_ratio_dr"])

df = MyExperiment(codecs=codecs).get_df()  # only the new column is computed
'''),
    ("hbar", "Bars: the mean of a column for each group", "*hbar*", None, '''\
enb.aanalysis.ScalarNumericAnalyzer().get_df(
    full_df=df, target_columns=["bpppc"], group_by="task_label",
    selected_render_modes="hbar")
'''),
    ("scatter", "Any two columns: rate against time, one color per codec", "*scatter*", None, '''\
enb.aanalysis.TwoNumericAnalyzer().get_df(
    full_df=df, target_columns=[("bpppc", "compression_time_seconds")],
    group_by="task_label", legend_column_count=3,
    selected_render_modes="scatter")
'''),
    ("boxplot", "Boxplots, with the individual samples", "*boxplot*", None, '''\
analyzer = enb.aanalysis.ScalarNumericAnalyzer()
analyzer.show_individual_samples = True
analyzer.get_df(
    full_df=df, target_columns=["space_saving_percent"],
    group_by="task_label", selected_render_modes="boxplot")
'''),
    ("histogram", "Distributions, grouped by any column", "*histogram*", None, '''\
enb.aanalysis.ScalarNumericAnalyzer().get_df(
    full_df=df, target_columns=["space_saving_percent"],
    group_by="type_name", combine_groups=True,
    selected_render_modes="histogram")
'''),
    ("line", "Lines, one per group", "*line*", None, '''\
enb.aanalysis.TwoNumericAnalyzer().get_df(
    full_df=df, target_columns=[("entropy_1B_bps", "bpppc")],
    group_by="task_label", selected_render_modes="line")
'''),
    ("colormap", "Colormaps of a value over two columns", "*colormap*", None, '''\
enb.aanalysis.ScalarNumeric2DAnalyzer().get_df(
    full_df=df,
    target_columns=[("entropy_1B_bps", "compression_time_seconds", "bpppc")])
'''),
    ("table", "Tables for your paper, as an image and as LaTeX", "*table*", None, '''\
enb.aanalysis.ScalarNumericJointAnalyzer().get_df(
    full_df=df,
    target_columns=[("task_label", "type_name", "compression_ratio")])
'''),
    ("ieee", "Styles: the same plot for an IEEE paper", "*boxplot*", None, '''\
analyzer.get_df(
    full_df=df, target_columns=["space_saving_percent"],
    group_by="task_label", style_list=["ieee"],
    fig_width=3.5, selected_render_modes="boxplot")
'''),
]

# What we are trying to do in each example (shown above it, in plain words)
GOALS = {
    "pi": "Goal: estimate pi with random points, using more points each time. The row index is the number of points; each column is something computed from it.",
    "texts": "Goal: describe a folder of text files. Each file is a row, each method that starts with column_ is a measurement.",
    "provided": "Goal: which of three lossless codecs compresses our images best? enb runs every codec on every image, checks that the image is recovered exactly, and times it.",
    "sweep": "Goal: does a higher LZMA level pay off? One task per level, the same images, the same measurements.",
    "subclass": "Goal: add a measure of our own, the space saved, to that experiment. Only the new column is computed.",
    "hbar": "Goal: compare the codecs at a glance: the mean bits per sample of each.",
    "scatter": "Goal: look at the trade-off: bits per sample against compression time, one color per codec.",
    "boxplot": "Goal: see the spread over the images, not only the mean, and every individual image.",
    "histogram": "Goal: do 8-bit and 16-bit images behave differently? Distribution of the space saved, per image type.",
    "line": "Goal: does the entropy of an image predict what a codec reaches? One line per codec.",
    "colormap": "Goal: see how the compression time depends on two properties of the images at once.",
    "table": "Goal: the numbers for the paper: compression ratio of each codec on each image type.",
    "ieee": "Goal: the same figure with the style of an IEEE journal, one column wide.",
    "store_blocks": "Goal: results you can keep and share. Every table is saved as a folder of Parquet files while it is computed.",
    "store_copy": "Goal: use the results elsewhere. Copy the folder; pandas, R, Spark or DuckDB read it, and enb continues from it.",
    "layout": "Goal: a project that anyone can run again: the same stages, in the same container, in the same order.",
    "progress": "Goal: know what is happening while it runs, on every computer of a cluster.",
    "resume": "Goal: do not recompute. Run a part first, add data later, and only the new work is done.",
    "resume_gif": "Goal: see the same thing as it runs: two stages, then more images and a third.",
}

GIF = '<img src="_static/frontpage/live_report.gif" alt="The live progress box of enb: two stages and one increment">'

# Slides that do not run code: their own code-like text (lexer: text, or bash) and html at the side.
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

# Panels: key, the slides each button of the banner shows (names of RUNS, OTHER_SLIDES, or the store slides)
PANELS = [
    ("flexible", ["pi", "texts", "provided", "sweep", "subclass"]),
    ("reproducible", ["layout", "progress"]),
    ("disseminable", ["store_blocks", "store_copy", "table"]),
    ("plotting", ["hbar", "scatter", "boxplot", "histogram", "line", "colormap", "table", "ieee"]),
    ("progress", ["progress", "resume_gif"]),
    ("resumable", ["resume", "resume_gif"]),
]

SVG_BLOCKS = '''<svg viewBox="0 0 560 270" role="img" aria-label="A table is a folder with a manifest and immutable Parquet blocks" class="enb-diagram">
  <rect x="8" y="8" width="544" height="254" rx="12" fill="#faf7fc" stroke="#835b96" stroke-width="2"/>
  <text x="24" y="36" class="d-title">persistence/@STORE@/</text>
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
  <rect x="24" y="86" width="158" height="52" rx="8" fill="#f3ac05"/><text x="36" y="108" class="d-strong">my_project/</text><text x="36" y="127" class="d-small">persistence/ plots/</text>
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
             "text": pygments.lexers.TextLexer()}[lexer]
    return pygments.highlight(code, lexer, pygments.formatters.HtmlFormatter(cssclass="highlight")).rstrip("\n")


def make_data(folder):
    """24 synthetic raw images (8 and 16 bits, named with their geometry as enb expects), twelve text files, and the
    zip plugin."""
    import numpy as np
    rng = np.random.default_rng(3)
    y, x = np.mgrid[0:192, 0:192]
    makers = dict(
        gradient=lambda r: x * r.uniform(0.3, 0.9) + y * r.uniform(0.1, 0.6) + r.normal(0, r.uniform(1, 8), x.shape),
        noisy=lambda r: 128 + r.normal(0, r.uniform(8, 60), x.shape),
        rings=lambda r: 128 + 90 * np.sin(np.hypot(x - 96, y - 96) / r.uniform(4, 14)) + r.normal(0, r.uniform(2, 14), x.shape),
        stripes=lambda r: 128 + 100 * np.sign(np.sin(x / r.uniform(5, 20))) + r.normal(0, r.uniform(1, 10), x.shape))
    os.makedirs(os.path.join(folder, "datasets"))
    for i in range(24):
        kind = list(makers)[i % 4]
        data = makers[kind](rng)
        sixteen = i % 3 == 2
        if sixteen:
            data = data * 250 + rng.normal(0, 40, x.shape)
        dtype, type_name = ("<u2", "u16le") if sixteen else ("u1", "u8be")
        data.clip(0, 2 ** (16 if sixteen else 8) - 1).astype(dtype).tofile(
            os.path.join(folder, "datasets", f"{kind}{i:02d}-{type_name}-1x192x192.raw"))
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


def run_example(name, pattern, code, show, folder, namespace, hidden=""):
    """Execute the code in the shared folder. Return the path of the (png) figure it wrote (or None) and the text
    of the expression `show` (or None)."""
    import enb
    import pandas as pd
    enb.config.options.plot_dir = os.path.join(folder, "plots", name)
    enb.config.options.analysis_dir = os.path.join(folder, "analysis", name)
    enb.config.options.persistence_dir = os.path.join(folder, "persistence")
    enb.config.options.base_dataset_dir = os.path.join(folder, "datasets")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    exec(compile(hidden + code, f"<{name}>", "exec"), namespace)
    output = None
    if show:
        with pd.option_context("display.width", 78, "display.max_columns", 8, "display.precision", 3,
                               "display.max_colwidth", 30):
            output = str(eval(show, namespace))
    figure = None
    if pattern:
        found = sorted(glob.glob(os.path.join(folder, "plots", name, "**", pattern + ".png"), recursive=True))
        if not found:
            raise RuntimeError(f"Example {name} did not write a png matching {pattern}")
        figure = found[0]
    return figure, output


def slide_html(title, code_html, side_html, output=None, wide=False, goal=None):
    """One slide. With code, the title and the goal are the head of the code's own box; without it they go above."""
    head = f'<div class="enb-box-head"><strong>{html.escape(title)}</strong>' \
           + (f'<span>{html.escape(goal)}</span>' if goal else "") + "</div>"
    if code_html:
        code_block = f'<div class="enb-slide-code">{head}{code_html}' \
                     + (f'<pre class="enb-output">{html.escape(output)}</pre>' if output else "") + "</div>"
        outside = ""
    else:
        code_block, outside = "", head.replace("enb-box-head", "enb-box-head enb-box-head-free")
    return f'''<figure class="enb-slide{" enb-slide-wide" if wide else ""}">
  {outside}
  {code_block}
  <div class="enb-slide-plot">{side_html}</div>
</figure>'''


def carousel_html(key, slides):
    return (f'<div class="enb-panel" data-panel="{key}">\n<div class="enb-carousel">\n<div class="enb-slides">\n'
            + "\n".join(slides) + '\n</div>\n<div class="enb-controls">\n'
            '<button type="button" class="enb-prev" aria-label="Previous example">&#10094;</button>\n'
            '<div class="enb-dots"></div>\n'
            '<button type="button" class="enb-next" aria-label="Next example">&#10095;</button>\n'
            '</div>\n</div>\n</div>\n')


def store_listing(folder, store):
    """The real content of the persistence folder of a table, as a tree with file sizes."""
    lines = ["persistence/", f"    {store}/"]
    for name in sorted(os.listdir(os.path.join(folder, "persistence", store))):
        if name.endswith(".lock"):
            continue
        size = os.path.getsize(os.path.join(folder, "persistence", store, name))
        lines.append(f"        {name:<34} {size / 1024:6.1f} KB")
    return "\n".join(lines) + "\n"


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    by_name = {}
    with tempfile.TemporaryDirectory(prefix="enb-gallery-") as workdir:
        make_data(workdir)
        os.chdir(workdir)  # the worker processes (created later) inherit it: the shown relative paths work
        namespace = {"__name__": "__main__"}
        for index, (name, title, code_unused, pattern, show, code) in enumerate(
                [(r[0], r[1], None, r[2], r[3], r[4]) for r in RUNS]):
            figure_path, output = run_example(name, pattern, code, show, workdir, namespace,
                                              PRELUDE if index == 0 else "")
            if figure_path:
                figure = Image.open(figure_path).convert("RGBA")
                background = Image.new("RGBA", figure.size, "white")
                background.alpha_composite(figure)
                figure = background.convert("RGB")
                figure = figure.resize((WIDTH, int(figure.height * WIDTH / figure.width)), Image.LANCZOS)
                figure = figure.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
                figure.save(os.path.join(OUT_DIR, f"{name}.png"), optimize=True)
                side = f'<img src="_static/frontpage/gallery/{name}.png" alt="{html.escape(title)}">'
            else:
                side = '<div class="enb-output-note">Result:</div>' if False else ""
            by_name[name] = (title, code, output, side)
        # The persistence folder, as it was really written, and read back with plain pandas
        import pandas as pd
        store = "MyExperiment.parquet"
        read_code = f'import pandas as pd\n\ndf = pd.read_parquet("persistence/{store}")\nprint(df.shape)\n'
        shape = pd.read_parquet(os.path.join(workdir, "persistence", store)).shape
        listing = store_listing(workdir, store)
    html_slides = {}
    for name, (title, code, output, side) in by_name.items():
        if side:
            html_slides[name] = slide_html(title, highlight(code), side, goal=GOALS.get(name))
        else:  # code with its real output, on the left; nothing at the side
            html_slides[name] = slide_html(title, highlight(code), "", output=output, wide=False, goal=GOALS.get(name))
    html_slides["store_blocks"] = slide_html(
        "A table is a folder: a manifest and immutable Parquet blocks (the listing is the real one)",
        highlight(listing, "text"), SVG_BLOCKS.replace("@STORE@", store), goal=GOALS["store_blocks"])
    html_slides["store_copy"] = slide_html(
        "Copy the folder, and anything that reads Parquet can use it",
        highlight(read_code), SVG_COPY, output=f"{shape}", goal=GOALS["store_copy"])
    for name, slide in OTHER_SLIDES.items():
        html_slides[name] = slide_html(slide["title"], highlight(slide["code"], slide["lexer"]) if slide["code"] else "",
                                       slide["side"], wide=not slide["code"], goal=GOALS.get(name))
    with open(HTML_PATH, "w", encoding="utf-8") as file:
        file.write("".join(carousel_html(key, [html_slides[n] for n in names]) for key, names in PANELS))
    print(f"Wrote {len(PANELS)} panels to {HTML_PATH}")


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(HERE))
    main()
