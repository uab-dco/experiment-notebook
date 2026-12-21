#!/usr/bin/env python3
"""`enb init [dir]`: a small project that runs as it is and that you complete: a stage that prepares sample data, a stage with a
table and its plots, and a LaTeX report and Beamer slides that show those plots (`report/results/` and `report/slides/`: they
are what `enb report new report-latex results` and `enb report new slides-beamer slides` make, from the kits of enb). Nothing to
configure: the project uses the defaults of enb (`output/` for the results, `report/<name>/` for the documents)."""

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
The plots have a key (here, experiment:ratio_vs_variety and experiment:size_hist: `enb report list` prints them) that the
documents of report/ use to choose them.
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


# The guard is needed on Windows, where the processes of the pool import this script again
if __name__ == "__main__":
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
    for name, kit_name in (("results", "report-latex"), ("slides", "slides-beamer")):
        folder = os.path.join(reports.report_root(root), name)
        if os.path.exists(folder):
            skipped.append(os.path.relpath(folder, root) + "/")
            continue
        _report_kits.new_report(_report_kits.find_kit(kit_name), name, root, title=title, authors=authors)
        created.append(os.path.relpath(folder, root) + "/")
    return created, skipped


def existing_stages(target: str = ".") -> list[str]:
    """The stage scripts (`s<N>_*.py`) that the folder `target` already has, before `enb init` adds its own."""
    from enb._cli import project  # pylint: disable=import-outside-toplevel
    try:
        return sorted(name for name in os.listdir(target) if project.STAGE_RE.match(name) and name not in
                      ("s0_data.py", "s1_experiment.py"))
    except OSError:
        return []
