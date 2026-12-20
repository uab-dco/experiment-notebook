---
name: enb
description: Write, run and check experiments with enb (Experiment NoteBook), the Python library for parallel, persistent, table-based computer experiments and their plots (data compression and others). Use it when a project imports enb, has stage scripts named s<N>_*.py, or when asked to set up, run, resume, check or plot an enb experiment.
---

<!--
enb skill file, installed with `enb install agent-skill <dir>` or downloaded from the enb manual
(https://miguelinux314.github.io/experiment-notebook/agents.html).
For Claude Code, save it as `.claude/skills/enb/SKILL.md` in the project (or in `~/.claude/skills/enb/SKILL.md`
for every project). Other agents can read it as a plain instructions file.
-->

# Working with enb

enb computes a table (one row per input file, or per file and task) in parallel, stores every row, and only computes
missing rows on the next run. Plots are drawn from that table. Follow these rules.

## Project layout

```
my_experiment/
    s0_install.py      stage 0: only installs plugins (enb.plugins.install)
    s1_compress.py     stage 1: experiment and its plots
    s1.5_tune.py       stages are ordered by their number, read as a decimal
    common.py          shared code (tasks, codecs, datasets): any .py without the s<N>_ prefix
    dependencies.txt   extra pip packages for `enb run` (optional)
    enb.ini            project options (optional; `enb install enb.ini .`)
    datasets/          inputs (symbolic links to the originals are fine)
    output/            written by enb (a project that already has persistence/, plots/ or analysis/ keeps those instead):
      persistence/     <Table>.parquet/ per table. Never edit, move or delete it by hand
      <script>/        figures of each script (png and pdf), named after what they show, and their csv and tex tables
    report/<name>/     reports, slides and papers (`enb report`), each made from a kit, with its look in style/
```

- `enb init <dir>` starts such a project (a stage with sample data, a stage with a table and its plots, `report/results`
  and `report/slides` with TODO marks); it never overwrites a file that exists.

- A stage is `s<number>_<name>.py`. The first line of its module docstring is a one-line description of what it does
  (no `Stage 3.4:` prefix); inputs, outputs and usage go after a blank line. `enb run` shows the name, without the
  number and `.py`, and that line in the checklist of stages: name it after what it does. A table says what it
  accomplishes with a `description = "..."` class attribute (else the first line of its own docstring is shown). Do not import stages from other stages (importing runs them, and names with a
  dot such as `s1.5_tune.py` cannot be imported): put shared classes in a plain module such as `common.py` and
  `import common` from each stage.
- Do not write `os.chdir(...)`. `import enb` already changes to the script's folder, and `enb run` runs every stage
  from the project root. Write paths relative to the project root.
- A stage reads what earlier stages wrote and fails with a clear message if it is missing; stages never call each
  other.

## Writing a stage (declarative)

```python
#!/usr/bin/env python3
"""Stage 1: compress every scene with zlib at 9 levels and plot the ratios."""
import enb
from common import DATA, Deflate, DeflateExperiment

experiment = DeflateExperiment(tasks=[Deflate(level) for level in range(1, 10)],
                               dataset=DATA["scenes"])
analysis = enb.Analysis(experiment)
analysis.transform("big", lambda df: df[df["compressed_bytes"] > 1000])
analysis.plot(enb.analysis.Boxplot("ratio", group_by="task_label"))
analysis.plot(enb.analysis.Scatter("compressed_bytes", "ratio", group_by="task_label"), transform="big")
enb.run_stage()
```

```python
# common.py
import os, zlib
import enb

DATA = enb.Dataset("datasets", cohorts={"scenes": "scenes/*.raw", "masks": "masks/*.raw"})

class Deflate(enb.experiments.ExperimentTask):
    def __init__(self, level):
        super().__init__(param_dict=dict(level=level))   # param_dict -> task name -> persistence key

class DeflateExperiment(enb.Experiment):
    def column_compressed_bytes(self, sample, row):       # column_<name> returns the cell
        path, task = self.index_to_path_task(sample)
        with open(path, "rb") as f:
            return len(zlib.compress(f.read(), task.param_dict["level"]))

    def column_ratio(self, sample, row):                  # later columns can read earlier ones from row
        path, _ = self.index_to_path_task(sample)
        return os.path.getsize(path) / row["compressed_bytes"]
```

- `enb.Dataset(root, cohorts={name: glob or [globs]})`; no cohorts means every file below the root. Pass the dataset or
  a cohort (`data["scenes"]`) as `dataset=` of any table or experiment, including the compression experiments
  (`dataset_paths=` is the older name of that argument for experiments; give only one of them). `-q` is applied there.
  With cohorts, tables get a `cohort` column (`group_by="cohort"`): one row per file (a file in several cohorts gets the
  first declared), refreshed if the cohorts change.
- Plot specs: `enb.analysis.Scatter(x, y)`, `enb.analysis.Line(x, y)`, `enb.analysis.Boxplot(col)`, `enb.analysis.Histogram(col)`, `enb.analysis.MeanBars(col)`,
  `enb.analysis.CDF(col)`, `enb.analysis.Colormap(x, y, value)`, `enb.analysis.Surface(x, y, z)` (3D axes; `kind="surface"|"wireframe"|"scatter"`,
  `elev=`, `azim=`) and `enb.analysis.Contour(x, y, z)` (iso-lines with labelled levels; `levels=` a number or a list, `filled=True`);
  z over scattered or gridded (x, y). Each takes `group_by=`, `baseline=` (a group to compare against), `where=` (a pandas
  query string or a function DataFrame -> DataFrame) and any analyzer option (e.g. `legend_column_count=3`).
- Every spec also takes `x_label=` and `y_label=`. `Scatter(x, y, fit=True)` draws the linear fit (`show_r=True` adds r to the legend). 
- A plot takes numbers, true/false, text (x only), lists, dictionaries or pictures, or refuses them with an error that
  says what it accepts. One column of lists or dictionaries: `Scatter(col)` every value, `Line(col)` and
  `MeanBars(col)` the average per position or key, `Boxplot(col)`, `CDF(col)`, `Histogram(col, mode="counts"|"pairs",
  show="frequency"|"sum"|"mean", bins=|bin_width=, style="bars"|"stacked"|"heatmap", order=)`; `Colormap(col)` takes
  dictionaries with (x, y) keys. There is no `DictLine` nor `Bars`.
- `extra=` adds elements to each subplot: `HorizontalLine`/`VerticalLine` (a position or a list), `HorizontalBand`,
  `Arrow`, `Text`, `Callout(at="max"|"min"|"clipped")`, `Gap` (between two curves), `Custom(function)` (your matplotlib
  code, run last; there is no `modify=`). Curves cut by `y_max` get a note only with `Callout(at="clipped")`.
  Reference lines with `label=` are in the legend; their position may be a function `df -> number` or, with `facet_by`,
  a dict panel value -> number.
- `Scatter` and `Line` of two numeric columns: `y_spread=` / `x_spread=` (`"minmax"`, `"iqr"` or quantiles
  `(0.05, 0.95)`; in a `Line`, `x_spread` needs `targets=` or `target_param=`), `center="median"`, `spread_clip=` (where
  bars to infinity end), and `draw_as={"Model": "line", "*": "markers"}` (also `"both"`).
- `enb.analysis.Image("column")` shows a picture: an image path or an array [x, y(, z)] of the first row (of `where=`).
- `enb.analysis.Grid([[a, b], [c, d]])` draws those plots in one figure (one legend, shared labels and axes); it takes
  only `name=`, `x_label=` and `y_label=`, and each cell keeps its own `where=` etc.
- File names are automatic and never overwrite each other: `output/<script>/<kind>_<y>_vs_<x>[_by_<group>].pdf` (and
  the `.csv` and `.tex` of its table next to it); what differs is added only to plots that would collide. Set `name=` for the
  figures that a document includes. `enb check` lists the files.
- `analysis.transform("name", fn)` registers a DataFrame -> DataFrame function; plots select it with
  `transform="name"` (or a list of names). `enb.Analysis(experiment, style="ieee")` sets the style of every plot;
  `enb.Analysis(df=...)` plots any DataFrame.
- A row whose column function raises, or returns a value of another type than the rest of its column (`int` and
  `float` are one type), does not stop the others: they are all computed and saved, but then no plots or summaries are
  made, tables that take their input from that one (`dataset=`, `SummaryTable`) are not computed, and the script ends
  listing the failed rows, with status 1. Fix the cause and run again: only
  those rows are computed. `enb.tables.failed_rows()` lists them.
- What was declared runs when the script ends normally (a plot that fails then makes the script exit with status 1);
  `enb.run_stage()` runs it earlier, e.g. before other code that needs the figures.
- `experiment.get_df()` returns the table at any point; the analysis then reuses it instead of computing it again.
- Plain analyzers still work: `enb.analysis.ScalarNumericAnalyzer().get_df(full_df=df, target_columns=[...], ...)`.

## Tasks, names and persistence

- One run with many parametrized tasks (a list of codec instances, a parameter grid) beats many sequential runs: enb
  keeps every CPU busy, reads each input once and shares one persistence. Split into several `get_df()` calls only when
  later tasks depend on earlier results (searches).
- `get_df()` returns a DataFrame indexed by the row keys: `df.loc[(path, task_name)]` and `df.loc[path]` in experiments
  (paths relative to the project root), `df.loc[key]` in a plain Table. `get_df(files=[...], tasks=[...])` selects rows of
  an experiment. A plain Table whose keys are file paths and has no `dataset=` declares `path_fields = True`.
- `table.load_saved_df(keys=[...], columns=[...])` loads only those stored rows and columns, without computing.
- The task name (built from `param_dict`) and the file path are the row key. If something changes results but not
  the name, old rows are reused silently: put it in `param_dict`, or recompute with `-f`.
- Every table is stored automatically in `output/persistence/<ClassName>.parquet/` (`persistence/` in a project with the
  former layout): do not pass a path (`csv_support_path`
  is only for special cases). Tables with different content need different class names; `persist=False` makes a
  table that is never stored.
- Only missing rows are computed. After an interruption (Ctrl-C once: clean stop; twice: forced), run the same
  command again and it resumes. Rows are saved every `--save_period` seconds (default 900).
- A column that returns NaN/None is treated as missing and recomputed on every run, unless declared with
  `nan_is_valid=True` (in `enb.tables.ColumnProperties` or `@enb.tables.column_function`).
- Never write `output/persistence/` yourself. `enb csv` exports `output/persistence/persistence_<Table>.csv`
  for inspection (CSV files are not written automatically).

## Running

- `enb check`: runs every stage in check mode (or only the scripts given): each stops before computing a table and
  the declared datasets are verified (the folder exists, every cohort has files), every table reports how many of
  its rows are already stored and which columns are still to compute, and unknown plot options or columns are errors
  (also raised when `analysis.plot(...)` is called). Run it first; it computes nothing.
- `enb report`: lists the reports of the project (`report/<name>/`) with their kit and state (built, out of date, never built,
  failed). `enb report kits` lists the templates (reports, slides, papers; LaTeX or Markdown), `enb report new <kit> <name>`
  starts a report from one (its look is in the `style/` folder it gets) and `enb report build [name]` builds it to PDF (LaTeX of
  the machine, or a shared container); it is the build that `enb run` does at its end, and it skips the reports whose inputs did
  not change (`--force` builds them anyway). Inside them choose plots by key, never by path: `enb report list` prints the keys
  (`<stage>:<name>`), used as `\enbfigure{perf:ratio}`, `\enbtable{perf:ratio}`, `\enbgallery{perf:*}` after
  `\input{_generated/enbplots}` in LaTeX or `{{figure perf:ratio}}` in Markdown (Beamer frames are written by hand, with
  `\enbfigure` inside); `enb report check` verifies them. Never edit `report/<name>/_generated/`.
- `python3 s1_compress.py -q -v`: pilot on the first file(s); `-qq`... for more. Then the full run without `-q`.
- `enb run -v`: every stage, in order, in a container (podman or docker), then the reports of `report/` whose inputs
  changed (a failed report makes it end with status 1). `enb run 1`, `enb run 1.5`, `enb run 0-2`, `enb run compress`
  (by name), `enb run s1_compress.py` select stages. Options of `enb run` (`--dry-run`, `--engine`, `--engine-opts`) go
  before the stage; everything after it goes to the scripts. Ctrl-C ends it with one line and status 130.
- `python3 s1_compress.py --render_only`: redraw plots from stored rows, computing nothing new.
- `-h` on any script lists every option; any option can also go in `enb.ini`.

## Resources

- Run exactly one enb process on the machine at a time; enb already parallelizes. No `make -j`, no two stages at
  once, no parallel code of your own around `get_df()`.
- `--cpu_limit N` caps the workers. `--memory_limit L` (90% by default; also a fraction such as 0.9 or a size such as
  24GB; over 100% lets the swap be used) is the memory that may be in use while rows start; enb learns how much RAM
  each kind of row needs and holds rows back to fit.
- Timing columns are only meaningful with nothing else heavy running; `--repetitions N` averages times.
- In synced folders (Dropbox and the like) keep heavy outputs and scratch runs out of the synced tree.

## Plugins

- `enb install --list` shows the categories; `enb install --list -v` every plugin; `enb install --list zstd` searches.
- `enb install <name> plugins/<name>` (or `enb.plugins.install("<name>")` in `s0_install.py`) installs a codec
  wrapper and its pip dependencies, and adds them to `dependencies.txt`. Use them before writing your own wrapper.
- Native code (C, Rust) for a slow column function: `enb install native-c <dir>` or `enb install native-rust <dir>` give a
  library built with `make`, ctypes bindings for numpy arrays (no copies), an experiment and a benchmark. Load the library
  inside the workers, never pickle ctypes objects, and keep the C ABI (return codes, caller allocates).

## Reading the progress box

With `-v` in a terminal a stage draws one live box: the machines (workers as blocks, CPU, RAM, swap, disk), the
checklist of the stages (name, first line of the docstring, times) and of the steps of the current stage, and the box
of the table that runs (its description, its datasets, the `Rows x/y` bar with speed and time left, the rows of each
machine). In the screen of `enb run` the log is at the bottom and F5, F6 and F7 change the CPU limit, the memory limit
and the span of the speed plots while the stage runs. The run ends with one box: the stages and, under them, the
reports that were built. `enb.report_table(title, rows)` shows a table of your own results, a list of dicts, in a box
of the same style (from `-v`).

## Common mistakes

- `import enb` has side effects: it changes to the script's folder, replaces `print` with enb's logger, turns numpy
  floating point errors and `UserWarning` into exceptions, and parses enb's options from the command line (read them
  in `enb.config.options`). Handle divisions by zero and overflows explicitly.
- Editing generated files: `output/` (or `persistence/`, `plots/`, `analysis/` in an older project) and
  `report/<name>/_generated/` are outputs; change the code and rerun.
- Different tasks with the same name in one experiment raise `ValueError`; give each a distinct `param_dict`.

## Not covered by the declarative interface yet

- A plain Table computed with `get_df(target_indices=...)` is computed again on every dataset file by an
  `enb.Analysis` of it: give the table `dataset=` instead.
- One analysis over several experiments: build a DataFrame with pandas and use `enb.Analysis(df=...)`.

More: https://miguelinux314.github.io/experiment-notebook/agents.html and the manual's Walkthrough.
