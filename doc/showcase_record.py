#!/usr/bin/env python3
"""Run `showcase_example.py` for the page showcase.rst: the terminal capture of its execution (a real `enb run`, in a
container) and the figures that its declared plots write. Everything goes to source/_static/showcase/.

Usage (from this folder, with enb importable): python3 showcase_record.py
"""
import glob
import os
import shutil
import sys
import tempfile

from PIL import Image

import frontpage_gallery as gallery

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "source", "_static", "showcase")
#: (pattern of the png that `enb run` wrote, name of the figure of the page)
FIGURES = (("*scatter*", "scatter"), ("*boxplot*", "boxplot"), ("*line*", "baseline"), ("*meanbars*", "bars"))


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    gallery.OUT_DIR = OUT_DIR  # the GIF of the capture
    gallery.EXECUTIONS["showcase"] = "92x22"
    with tempfile.TemporaryDirectory(prefix="enb-showcase-") as workdir:
        gallery.make_data(workdir)
        environment = gallery.prepare_enb_run(workdir)
        shutil.copy(os.path.join(HERE, "showcase_example.py"), os.path.join(workdir, "s0_showcase.py"))
        gallery.record_steps("showcase", workdir, ["type:clear", "mark:", "type:enb run s0_showcase.py -vv",
                                                   gallery.PROMPT, "sleep:1"], environment)
        for pattern, name in FIGURES:
            found = sorted(glob.glob(os.path.join(workdir, "output", "**", pattern + ".png"), recursive=True))
            if not found:
                raise RuntimeError(f"No png matching {pattern} in {workdir}/output")
            figure = Image.open(found[0]).convert("RGBA")
            figure = figure.resize((gallery.WIDTH, int(figure.height * gallery.WIDTH / figure.width)), Image.LANCZOS)
            figure = figure.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
            figure.save(os.path.join(OUT_DIR, f"{name}.png"), optimize=True)
            print("wrote", name, found[0])


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(HERE))
    main()
