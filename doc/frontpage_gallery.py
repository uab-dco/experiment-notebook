#!/usr/bin/env python3
"""Generate the carousel of the front page of the documentation: for each kind of plot, a minimal example whose
code is executed here to produce the figure shown next to it (so code and figure always match).

Usage (from this folder, with enb importable). The data are generated here (18 small files of text, a smooth signal and
a noisy image); the first example runs a compression experiment on them and the others analyze its table:
    python3 frontpage_gallery.py

Writes source/_static/frontpage/gallery/<name>.png and source/_frontpage_carousel.html (included by index.rst).
"""
import glob
import html
import os
import shutil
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
# Not shown in the page (see the note under the carousel): the data files, and the table class whose columns are
# methods, with the compressors as tasks. What the reader sees of the first example is what is written with them.
PRELUDE = '''\
import glob
import time
import bz2, lzma, zlib

import enb

COMPRESSORS = {"zlib": zlib.compress, "bz2": bz2.compress, "lzma": lambda data, level: lzma.compress(data, preset=level)}
paths = glob.glob("data/*/*.bin")


class Codec(enb.experiment.ExperimentTask):
    """A compressor and its level: one task of the experiment."""

    def __init__(self, name, level):
        super().__init__(param_dict=dict(codec=name, level=level))
        self.compress = lambda data: COMPRESSORS[name](data, level)

    @property
    def label(self):
        return f"{self.param_dict['codec']} {self.param_dict['level']}"


class CompressionExperiment(enb.experiment.Experiment):
    @enb.atable.column_function(
        "compressed_size", "compression_seconds")
    def set_compression(self, index, row):
        path, codec = self.index_to_path_task(index)
        with open(path, "rb") as file:
            data = file.read()
        start = time.process_time()
        row["compressed_size"] = len(codec.compress(data))
        row["compression_seconds"] = time.process_time() - start

    def column_compression_ratio(self, index, row):
        path, _ = self.index_to_path_task(index)
        size = self.get_dataset_info_row(path)["size_bytes"]
        return size / row["compressed_size"]
'''

EXPERIMENT = '''\
codecs = [Codec("zlib", 1), Codec("zlib", 9), Codec("bz2", 1),
          Codec("bz2", 9), Codec("lzma", 1), Codec("lzma", 6)]
df = CompressionExperiment(tasks=codecs, dataset_paths=paths).get_df()

enb.aanalysis.ScalarNumericAnalyzer().get_df(
    full_df=df,
    target_columns=["compression_ratio"],
    group_by="task_label",
    selected_render_modes="hbar")
'''

EXAMPLES = [
    ("hbar", "An experiment: data files x compressors, then its analysis", "ScalarNumericAnalyzer", "*hbar*", EXPERIMENT),
    ("scatter", "Compression ratio against time, one color per compressor", "TwoNumericAnalyzer", "*scatter*", '''\
enb.aanalysis.TwoNumericAnalyzer().get_df(
    full_df=df,
    target_columns=[("compression_seconds", "compression_ratio")],
    group_by="task_label",
    legend_column_count=3,
    selected_render_modes="scatter")
'''),
    ("histogram", "Distribution of the ratio for each kind of data", "ScalarNumericAnalyzer", "*histogram*", '''\
enb.aanalysis.ScalarNumericAnalyzer().get_df(
    full_df=df,
    target_columns=["compression_ratio"],
    group_by="corpus",
    combine_groups=True,
    selected_render_modes="histogram")
'''),
    ("boxplot", "Boxplots with the individual samples", "ScalarNumericAnalyzer", "*boxplot*", '''\
analyzer = enb.aanalysis.ScalarNumericAnalyzer()
analyzer.show_individual_samples = True
analyzer.get_df(
    full_df=df,
    target_columns=["compression_ratio"],
    group_by="task_label",
    selected_render_modes="boxplot")
'''),
    ("table", "Average ratio per kind of data and compressor, as an image and as LaTeX", "ScalarNumericJointAnalyzer", "*table*", '''\
enb.aanalysis.ScalarNumericJointAnalyzer().get_df(
    full_df=df,
    target_columns=[("corpus", "task_label", "compression_ratio")])
'''),
]

WIDTH = 1000


def highlight(code):
    return pygments.highlight(code, pygments.lexers.PythonLexer(),
                              pygments.formatters.HtmlFormatter(cssclass="highlight")).rstrip("\n")


def make_data(folder):
    """The 18 data files of the examples (text, a smooth signal and a noisy gradient image), deterministic."""
    import numpy as np
    rng = np.random.default_rng(1)
    words = "the of and to in is that for it as was with be by on not he this are or his from at which but have an".split()
    for i in range(18):
        kind = ("text", "signal", "image")[i % 3]
        os.makedirs(os.path.join(folder, "data", kind), exist_ok=True)
        if kind == "text":
            data = " ".join(rng.choice(words, int(rng.integers(10_000, 40_000)))).encode()
        elif kind == "signal":
            data = np.round(np.cumsum(rng.normal(size=int(rng.integers(30_000, 90_000)))) * 4).astype("<i2").tobytes()
        else:
            h, w = 200, int(rng.integers(150, 400))
            data = np.clip(np.add.outer(np.arange(h), np.arange(w)) % 256 + rng.normal(0, 18, (h, w)), 0, 255) \
                .astype("u1").tobytes()
        with open(os.path.join(folder, "data", kind, f"{kind}_{i:02d}.bin"), "wb") as file:
            file.write(data)


def run_example(name, pattern, code, folder, namespace, hidden=""):
    """Execute the code in the shared folder and return the path of the (png) figure it wrote."""
    import enb
    cwd = os.getcwd()
    os.chdir(folder)
    try:
        enb.config.options.plot_dir = os.path.join(folder, "plots", name)
        enb.config.options.analysis_dir = os.path.join(folder, "analysis", name)
        enb.config.options.persistence_dir = os.path.join(folder, "persistence")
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
        file.write('<h3 class="enb-figs-title">A real experiment, then its plots: the code and what it produces</h3>\n'
                   '<div class="enb-carousel">\n<div class="enb-slides">\n' + "\n".join(slides) + '\n</div>\n'
                   '<p class="enb-carousel-note">Omitted here: the data files, and the <code>Codec</code> and '
                   '<code>CompressionExperiment</code> classes (a table whose columns are methods, see the walkthrough). '
                   'Each example continues the previous one.</p>\n'
                   '<div class="enb-controls">\n'
                   '<button type="button" class="enb-prev" aria-label="Previous example">&#10094;</button>\n'
                   '<div class="enb-dots"></div>\n'
                   '<button type="button" class="enb-next" aria-label="Next example">&#10095;</button>\n'
                   '</div>\n</div>\n')
    print(f"Wrote {len(slides)} examples to {HTML_PATH}")


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(HERE))
    main()
