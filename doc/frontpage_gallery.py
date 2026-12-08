#!/usr/bin/env python3
"""Generate the carousel of the front page of the documentation: for each kind of plot, a minimal example whose
code is executed here to produce the figure shown next to it (so code and figure always match).

Usage (from this folder, with enb importable; the data are those of the `analysis-gallery` template):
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
DATA_DIR = os.path.join(os.path.dirname(HERE), "enb", "plugins", "template_analysis_gallery_example", "input_csv")

# name, title, analyzer, output file pattern, code (what the reader sees is exactly what runs)
EXAMPLES = [
    ("histogram", "Histograms of a column, by group", "ScalarNumericAnalyzer", "*histogram*", '''\
import enb
import pandas as pd

iris = pd.read_csv("input_csv/iris_dataset.csv")

enb.aanalysis.ScalarNumericAnalyzer().get_df(
    full_df=iris,
    target_columns=["petal_length"],
    group_by="class",
    combine_groups=True,
    selected_render_modes="histogram")
'''),
    ("scatter", "Scatter plot with a regression line per group", "TwoNumericAnalyzer", "*scatter*", '''\
import enb
import pandas as pd

iris = pd.read_csv("input_csv/iris_dataset.csv")

analyzer = enb.aanalysis.TwoNumericAnalyzer()
analyzer.show_linear_regression = True
analyzer.get_df(
    full_df=iris,
    target_columns=[("sepal_width", "petal_length")],
    group_by="class",
    legend_column_count=3,
    selected_render_modes="scatter")
'''),
    ("boxplot", "Boxplots with the individual samples", "ScalarNumericAnalyzer", "*boxplot*", '''\
import enb
import pandas as pd

iris = pd.read_csv("input_csv/iris_dataset.csv")

analyzer = enb.aanalysis.ScalarNumericAnalyzer()
analyzer.show_individual_samples = True
analyzer.get_df(
    full_df=iris,
    target_columns=["petal_length"],
    group_by="class",
    selected_render_modes="boxplot")
'''),
    ("line", "Lines compared to a reference group", "TwoNumericAnalyzer", "*line*", '''\
import enb
import pandas as pd

functions = pd.read_csv("input_csv/function.csv")

enb.aanalysis.TwoNumericAnalyzer().get_df(
    full_df=functions,
    target_columns=[("x", "f(x)")],
    group_by="f",
    reference_group="2·x",
    selected_render_modes="line")
'''),
    ("colormap", "Colormap of a value over two columns", "ScalarNumeric2DAnalyzer", "*colormap*", '''\
import enb
import pandas as pd

data = pd.read_csv("input_csv/2d_data_example.csv")

analyzer = enb.aanalysis.ScalarNumeric2DAnalyzer()
analyzer.bin_count = 10
analyzer.get_df(
    full_df=data,
    target_columns=[("x", "y", "value")])
'''),
    ("table", "A table of average values, as an image and as LaTeX", "ScalarNumericJointAnalyzer", "*table*", '''\
import enb
import pandas as pd

sales = pd.read_csv("input_csv/continent_data_example.csv")

enb.aanalysis.ScalarNumericJointAnalyzer().get_df(
    full_df=sales,
    target_columns=[("Color", "Origin", "Price")])
'''),
]

WIDTH = 1000


def highlight(code):
    return pygments.highlight(code, pygments.lexers.PythonLexer(),
                              pygments.formatters.HtmlFormatter(cssclass="highlight")).rstrip("\n")


def run_example(name, pattern, code, workdir):
    """Execute the code in a folder with the data, and return the path of the (png) figure it wrote."""
    import enb
    folder = os.path.join(workdir, name)
    os.makedirs(folder)
    shutil.copytree(DATA_DIR, os.path.join(folder, "input_csv"))
    cwd = os.getcwd()
    os.chdir(folder)
    try:
        enb.config.options.plot_dir = os.path.join(folder, "plots")
        enb.config.options.analysis_dir = os.path.join(folder, "analysis")
        exec(compile(code, f"<{name}>", "exec"), {"__name__": "__main__"})
    finally:
        os.chdir(cwd)
    found = sorted(glob.glob(os.path.join(folder, "plots", "**", pattern + ".png"), recursive=True))
    if not found:
        raise RuntimeError(f"Example {name} did not write a png matching {pattern}")
    return found[0]


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    slides = []
    with tempfile.TemporaryDirectory(prefix="enb-gallery-") as workdir:
        for name, title, analyzer, pattern, code in EXAMPLES:
            figure = Image.open(run_example(name, pattern, code, workdir)).convert("RGBA")
            background = Image.new("RGBA", figure.size, "white")
            background.alpha_composite(figure)
            figure = background.convert("RGB")
            figure = figure.resize((WIDTH, int(figure.height * WIDTH / figure.width)), Image.LANCZOS)
            figure = figure.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
            figure.save(os.path.join(OUT_DIR, f"{name}.png"), optimize=True)
            slides.append(f'''<figure class="enb-slide">
  <div class="enb-slide-code">{highlight(code)}</div>
  <div class="enb-slide-plot"><img src="_static/frontpage/gallery/{name}.png" alt="{html.escape(title)}" loading="lazy"></div>
  <figcaption>{html.escape(title)} <span>({analyzer})</span></figcaption>
</figure>''')
    with open(HTML_PATH, "w", encoding="utf-8") as file:
        file.write('<h3 class="enb-figs-title">Figures out: a minimal, runnable example per kind of plot</h3>\n'
                   '<div class="enb-carousel">\n<div class="enb-slides">\n' + "\n".join(slides) + '\n</div>\n'
                   '<div class="enb-controls">\n'
                   '<button type="button" class="enb-prev" aria-label="Previous example">&#10094;</button>\n'
                   '<div class="enb-dots"></div>\n'
                   '<button type="button" class="enb-next" aria-label="Next example">&#10095;</button>\n'
                   '</div>\n</div>\n')
    print(f"Wrote {len(slides)} examples to {HTML_PATH}")


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(HERE))
    main()
