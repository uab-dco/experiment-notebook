#!/usr/bin/env python3
"""Generate the captures of the sessions of the front page: `session1.png` (1200 images, all computed), `session2.gif`
(100 new images: 1200 rows loaded, 100 computed) and `interrupted.gif` (Ctrl-C at 300 to 700 of 1200 rows, then run again).

They are real runs of `enb run -v` in a terminal (tmux, see `enb_gif.py`) of a project of 1200 small files whose
rows take a fraction of a second each. Needs podman or docker, `tmux`, `pyte` and `pillow`.

Usage (from this folder, with enb importable): python3 frontpage_sessions.py
Writes source/_static/frontpage/{session1.png,session2.gif,interrupted.gif}.
"""
import os
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "source", "_static", "frontpage")
ENB_GIF = os.path.join(HERE, "enb_gif.py")
PROMPT = r"wait:^\$ *$"
STAGE = '''\
"""Measure each image (here, only its size; every row takes a moment)."""
import os
import time

import enb


class MyExperiment(enb.Table):
    """One row per image."""

    def column_size(self, sample, row):
        """The size of the image, in bytes."""
        time.sleep(0.15)
        return os.path.getsize(sample)


table = MyExperiment(dataset=enb.Dataset("datasets"))
table.get_df()
'''


def make_project(folder, first=1200):
    os.makedirs(os.path.join(folder, "datasets"))
    with open(os.path.join(folder, "s0_experiment.py"), "w", encoding="utf-8") as file:
        file.write(STAGE)
    add_images(folder, 0, first)


def add_images(folder, start, count):
    for index in range(start, start + count):
        with open(os.path.join(folder, "datasets", f"image_{index:04d}.raw"), "wb") as file:
            file.write(bytes([index % 251]) * (200 + index % 97))


def capture(folder, out_cast, steps, environment, size="100x20"):
    command = [sys.executable, ENB_GIF, "record", "--size", size, "--out", out_cast, "--cwd", folder]
    for step in steps:
        command += ["--step", step]
    subprocess.run(command, check=True, env=environment)


def render(cast, out, title="enb run", **kwargs):
    command = [sys.executable, ENB_GIF, "render", cast, "--out", out, "--title", title, "--speed", "1", "--fps", "6",
               "--font-size", "16", "--max-kb", "2000", "--hold", "3.5"]
    for key, value in kwargs.items():
        command += [f"--{key.replace('_', '-')}", str(value)]
    subprocess.run(command, check=True)


def main():
    with tempfile.TemporaryDirectory(prefix="enb-sessions-") as work:
        # `enb` for the shell of the captures: the enb that imports this script
        bin_dir = os.path.join(work, "bin")
        os.makedirs(bin_dir)
        wrapper = os.path.join(bin_dir, "enb")
        with open(wrapper, "w", encoding="utf-8") as file:
            file.write(f'#!/bin/sh\nexec "{sys.executable}" -m enb "$@"\n')
        os.chmod(wrapper, os.stat(wrapper).st_mode | stat.S_IEXEC)
        environment = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"],
                           PYTHONPATH=os.path.dirname(HERE) + os.pathsep + os.environ.get("PYTHONPATH", ""))
        warm = ["type:enb run -q --persistence_dir warm_persistence", PROMPT, "type:clear", "mark:"]

        # Session 1 and 2: the same project, 100 images added between them (`python3 frontpage_sessions.py interrupted` skips them)
        if sys.argv[1:] != ["interrupted"]:
            first = os.path.join(work, "sessions")
            make_project(first)
            capture(first, os.path.join(work, "s1.cast"), warm + ["type:enb run -v", PROMPT, "sleep:1"], environment, size="100x11")
            render(os.path.join(work, "s1.cast"), os.path.join(work, "s1.gif"), last_png=os.path.join(OUT_DIR, "session1.png"))
            add_images(first, 1200, 100)
            capture(first, os.path.join(work, "s2.cast"), ["type:clear", "mark:", "type:enb run -v", PROMPT, "sleep:1"], environment,
                    size="100x14")
            render(os.path.join(work, "s2.cast"), os.path.join(OUT_DIR, "session2.gif"))

        # Interrupted: Ctrl-C part way (seven seconds after the rows start), then run it again
        second = os.path.join(work, "interrupted")
        make_project(second)
        capture(second, os.path.join(work, "i.cast"),
                warm + ["type:enb run -v", r"wait:rows/s", "sleep:7", "key:C-c", PROMPT, "type:enb run -v    # run it again",
                        PROMPT, "sleep:1"], environment, size="100x14")
        render(os.path.join(work, "i.cast"), os.path.join(OUT_DIR, "interrupted.gif"))


if __name__ == "__main__":
    main()
