#!/usr/bin/env python3
"""Generate the carousel of the front page of the documentation: for each kind of plot, a minimal example whose
code is executed here to produce the figure shown next to it (so code and figure always match).

Usage (from this folder, with enb importable). The data are generated here (6 small raw images); the first example runs
a lossless compression experiment (provided by enb, with the `zip` plugin codecs) and the others analyze its table:
    python3 frontpage_gallery.py

Writes source/_static/frontpage/gallery/<name>.png and source/_frontpage_carousel.html (included by index.rst).
"""
import glob
import html
import os
import shutil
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

# name, title, analyzer, output file pattern, code (what the reader sees is exactly what runs). The slides run in order
# in one folder, sharing the persistence and the variables: the first one runs the experiment, the others analyze `df`.
# Not shown in the page (see the note under the carousel): the imports. The examples are synthetic: 6 small raw images
# (8 and 16 bits) and the lossless codecs of the `zip` plugin, installed with `enb install zip plugins`.
PRELUDE = '''\
import enb
from plugins import LZ77Huffman, LZMA, BZIP2
'''

# name, title, analyzer, output file pattern, code. The slides run in order in one folder, sharing the persistence and
# the variables: what the reader sees is exactly what runs (after the prelude).
EXAMPLES = [
    ("hbar", "A provided experiment: lossless codecs on your images, with its columns", "ScalarNumericAnalyzer", "*hbar*", '''\
codecs = [LZ77Huffman(), LZMA(), BZIP2()]
df = enb.icompression.LosslessCompressionExperiment(codecs=codecs).get_df()

enb.aanalysis.ScalarNumericAnalyzer().get_df(
    full_df=df, target_columns=["bpppc"], group_by="task_label",
    selected_render_modes="hbar")
'''),
    ("scatter", "Any two columns: rate against time, one color per codec", "TwoNumericAnalyzer", "*scatter*", '''\
enb.aanalysis.TwoNumericAnalyzer().get_df(
    full_df=df, target_columns=[("bpppc", "compression_time_seconds")],
    group_by="task_label", legend_column_count=3,
    selected_render_modes="scatter")
'''),
    ("boxplot", "Your own columns: subclass the experiment and add methods", "ScalarNumericAnalyzer", "*boxplot*", '''\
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
    ("histogram", "Distributions, grouped by any column", "ScalarNumericAnalyzer", "*histogram*", '''\
enb.aanalysis.ScalarNumericAnalyzer().get_df(
    full_df=df, target_columns=["space_saving_percent"],
    group_by="type_name", combine_groups=True,
    selected_render_modes="histogram")
'''),
    ("table", "Tables for your paper, as an image and as LaTeX", "ScalarNumericJointAnalyzer", "*table*", '''\
enb.aanalysis.ScalarNumericJointAnalyzer().get_df(
    full_df=df,
    target_columns=[("task_label", "type_name", "compression_ratio")])
'''),
]

WIDTH = 1000


def highlight(code):
    return pygments.highlight(code, pygments.lexers.PythonLexer(),
                              pygments.formatters.HtmlFormatter(cssclass="highlight")).rstrip("\n")


def make_data(folder):
    """Six synthetic raw images (8 and 16 bits, named with their geometry as enb expects) and the zip plugin."""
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


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    slides = []
    with tempfile.TemporaryDirectory(prefix="enb-gallery-") as workdir:
        make_data(workdir)
        namespace = {"__name__": "__main__"}
        for name, title, analyzer, pattern, code in EXAMPLES:
            figure = Image.open(run_example(name, pattern, code, workdir, namespace, PRELUDE if name == "hbar" else "")).convert("RGBA")
            background = Image.new("RGBA", figure.size, "white")
            background.alpha_composite(figure)
            figure = background.convert("RGB")
            figure = figure.resize((WIDTH, int(figure.height * WIDTH / figure.width)), Image.LANCZOS)
            figure = figure.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
            figure.save(os.path.join(OUT_DIR, f"{name}.png"), optimize=True)
            slides.append(f'''<figure class="enb-slide">
  <div class="enb-slide-code">{highlight(code)}</div>
  <div class="enb-slide-plot"><img src="_static/frontpage/gallery/{name}.png" alt="{html.escape(title)}"></div>
  <figcaption>{html.escape(title)} <span>({analyzer})</span></figcaption>
</figure>''')
    with open(HTML_PATH, "w", encoding="utf-8") as file:
        file.write('<h3 class="enb-figs-title">Clean code, and the plots it produces</h3>\n'
                   '<div class="enb-carousel">\n<div class="enb-slides">\n' + "\n".join(slides) + '\n</div>\n'
                   '<p class="enb-carousel-note">Synthetic data: 6 small images and the <code>zip</code> codecs (<code>enb install zip</code>). '
                   'Imports omitted. Each example continues the previous one.</p>\n'
                   '<div class="enb-controls">\n'
                   '<button type="button" class="enb-prev" aria-label="Previous example">&#10094;</button>\n'
                   '<div class="enb-dots"></div>\n'
                   '<button type="button" class="enb-next" aria-label="Next example">&#10095;</button>\n'
                   '</div>\n</div>\n')
    print(f"Wrote {len(slides)} examples to {HTML_PATH}")


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(HERE))
    main()
