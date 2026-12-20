.. include:: ./tag_definition.rst

.. _agents:

Using |enb| with an AI agent
============================

|enb| is easy for an AI coding agent to use well: experiments are plain Python scripts, plots are declared rather
than drawn by hand, every computed row is stored and never computed twice, and ``enb check`` verifies a project
without computing anything. This page lists the rules that make an agent (or a person) write, run and check |enb|
experiments reliably.

.. rubric:: Ready-made skill file

The same rules, written as direct instructions to an agent, are in a skill file. Download
`enb_skill.md <_static/enb_skill.md>`_ or install it into a folder with:

.. code-block:: bash

    enb install agent-skill .

For Claude Code, save it as ``.claude/skills/enb/SKILL.md`` in the project (or in ``~/.claude/skills/enb/`` for
every project). Other agents can read it as a plain instructions file.

Layout of an agent-friendly project
-----------------------------------

.. code-block:: text

    my_experiment/
        s0_install.py        stage 0: only installs plugins
        s1_compress.py       stage 1: an experiment and its plots
        common.py            shared code (tasks, codecs, datasets): not a stage
        dependencies.txt     extra pip packages for enb run (optional)
        enb.ini              project options (optional)
        datasets/            inputs; symbolic links to the originals are fine
        output/              written by enb (a project that already has persistence/, plots/ or analysis/ keeps them):
          persistence/       one <Table>.parquet/ folder per table
          <script>/          figures of each script and their csv and tex tables, side by side
        report/<name>/       reports, slides and papers, each from a kit with its look in style/ (see Reports)

``enb init my_experiment`` starts such a folder: a stage that prepares sample data, a stage with a table and its plots,
and the documents ``report/results`` (LaTeX) and ``report/slides`` (Beamer), with TODO marks to complete. It never
overwrites a file that exists.

- A stage is ``s<number>_<name>.py``; the number may have decimals (``s1.5_tune.py``) and sets the order.
- Shared classes go in plain modules at the project root (``common.py``) and are imported with ``import common``.
  Stages do not import each other: importing runs them, and names with a dot cannot be imported.
- Do not write ``os.chdir(...)``: ``import enb`` changes to the folder of the script, and ``enb run`` runs every stage
  from the project root. Write paths relative to the project root.
- ``output/`` (``persistence/``, ``plots/`` and ``analysis/`` in an older project) holds outputs: change the code and run
  again, never edit them.

See :doc:`running_stages` for the details.

Writing an experiment declaratively
-----------------------------------

Shared code declares the dataset, the tasks and the columns:

.. code-block:: python

    # common.py
    import os, zlib
    import enb

    DATA = enb.Dataset("datasets", cohorts={"scenes": "scenes/*.raw", "masks": "masks/*.raw"})

    class Deflate(enb.experiments.ExperimentTask):
        def __init__(self, level):
            super().__init__(param_dict=dict(level=level))   # param_dict -> task name -> persistence key

    class DeflateExperiment(enb.Experiment):
        def column_compressed_bytes(self, sample, row):       # a column_<name> method returns the cell
            path, task = self.index_to_path_task(sample)
            with open(path, "rb") as f:
                return len(zlib.compress(f.read(), task.param_dict["level"]))

        def column_ratio(self, sample, row):                  # later columns read earlier ones from row
            path, _ = self.index_to_path_task(sample)
            return os.path.getsize(path) / row["compressed_bytes"]

The stage declares the experiment and its plots:

.. code-block:: python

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

- ``enb.Dataset(root, cohorts={name: glob})`` names groups of files; without cohorts it is every file below the root.
  Pass it, or a cohort such as ``DATA["scenes"]``, as ``dataset=`` of an |Experiment| (compression experiments included) or of a
  plain |Table|. ``-q`` is applied there, and a missing folder or an empty cohort is a clear error. With cohorts, the table
  has an automatic ``cohort`` column (``group_by="cohort"``): one row per file, so a file in several cohorts gets the first
  one declared; it follows later redefinitions of the cohorts (only that column is recomputed).
- Plot specifications: ``enb.analysis.Scatter(x, y)``, ``enb.analysis.Line(x, y)``, ``enb.analysis.Boxplot(column)``, ``enb.analysis.Histogram(column)``,
  ``enb.analysis.MeanBars(column)``, ``enb.analysis.CDF(column)``, ``enb.analysis.Colormap(x, y, value)``, ``enb.analysis.Surface(x, y, z)`` (3D;
  ``kind="surface"|"wireframe"|"scatter"``, ``elev=``, ``azim=``) and ``enb.analysis.Contour(x, y, z)`` (iso-lines;
  ``levels=``, ``filled=True``). All take ``group_by=``, ``baseline=`` (the group the others
  are compared to), ``where=`` (a pandas query string or a function DataFrame → DataFrame) and any analyzer option,
  such as ``legend_column_count=3``.
- Lossy codecs with target rates: ``Line("bpppc", "psnr_dr", group_by="task_label", targets=[1, 2], tolerance="10%")``
  (or ``target_param="target_bpppc"``, a key of the tasks' ``param_dict``) draws one point per target, at the mean x and
  y, with std bars (:ref:`sec_target_lines`).
- ``analysis.transform("name", fn)`` registers a function DataFrame → DataFrame; a plot uses it with
  ``transform="name"`` (or a list of names). ``enb.Analysis(experiment, style="ieee")`` sets the style of every plot;
  ``enb.Analysis(df=...)`` plots any DataFrame.
- What a script declares runs when it ends normally (a plot that fails then makes the script exit with status 1), so
  ``enb.run_stage()`` is optional: use it to draw the figures earlier, e.g. before other code that needs them.
- ``experiment.get_df()`` returns the table at any point; the analysis then uses that result instead of computing it
  again. The analyzers of :doc:`analyzing_data` keep working, for anything the specifications do not cover.

Many tasks in one run
---------------------

Declare every variant (codec instances, parameter grids, |TaskFamily| groups) as tasks of **one** experiment instead
of launching many sequential experiments: |enb| keeps every CPU busy, reads each input once and keeps one persistence.
Use several ``get_df()`` calls only when later tasks depend on earlier results, as in a parameter search.

Persistence and resuming
------------------------

- A row is keyed by the input file and the task name, which is built from ``param_dict``. If something changes the
  results but not the name, the stored rows are reused silently: put it in ``param_dict``, or recompute with ``-f``.
  Different tasks with the same name in one experiment raise ``ValueError``.
- Every table is stored automatically in ``output/persistence/<ClassName>.parquet/`` (``persistence/`` in a project with
  the former layout): do not pass a path (``csv_support_path``
  is only for special cases). Tables of different content must have different class names. ``persist=False`` makes a
  table that is never stored.
- Only missing rows are computed. Rows are saved every ``--save_period`` seconds (900 by default). After an
  interruption (Ctrl-C once stops cleanly; a second Ctrl-C forces the exit), run the same command again to resume.
- A column that returns NaN or None counts as missing and is recomputed on every run, unless it is declared with
  ``nan_is_valid=True`` (in |ColumnProperties| or |column_function|).
- ``enb csv`` writes ``output/persistence/persistence_<Table>.csv`` for inspection; no CSV is written
  automatically.

Commands for the workflow
-------------------------

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Command
     - Use
   * - ``enb init [dir]``
     - Start a project: two stages and two documents to complete (see above).
   * - ``enb check``
     - Run every stage (or the scripts given) in check mode: each stops before computing a table, and the declared
       datasets are verified, unknown plot options and columns are reported, and each table tells how many of its rows are
       already stored and which columns are still to compute. Computes nothing; run it first.
   * - ``enb report``
     - Make and build the reports, slides and papers of ``report/<name>/``, which choose the figures and tables of the plots
       by key: ``enb report new <kit> <name>``, ``enb report build [name]``, ``enb report list`` and ``check``. See :doc:`reports`.
   * - ``python3 s1_compress.py -q -v``
     - Pilot on the first file (``-qq`` for two, and so on).
   * - ``enb run -v``
     - Every stage, in order, in a container (podman or docker), then the reports whose inputs changed. ``enb run 1``,
       ``enb run 0-2``, a stage name or a script name select stages; options of ``enb run`` go before the stage, the rest
       goes to the scripts. Ctrl-C ends it with one line and status 130.
   * - ``python3 s1_compress.py --render_only``
     - Redraw the plots from the stored rows, computing nothing new.
   * - ``enb install --list`` / ``enb install <name> plugins/<name>``
     - Find and install plugins: codec wrappers and their pip dependencies, also added to ``dependencies.txt``.
       Look here before writing a wrapper of your own.
   * - ``python3 <script> -h``
     - Every option of |enb|; any of them can also be set in ``enb.ini``.

Resource limits
---------------

- Run **one** |enb| process at a time on the machine: it already parallelizes. No ``make -j``, no two stages at once,
  and no parallel code of your own around ``get_df()``.
- ``--cpu_limit N`` caps the workers. ``--memory_limit L`` (90% by default; also a fraction such as 0.9 or a size such as 24GB; over 100% lets the swap be
  used) is the memory that may be in use while rows start: |enb| learns how much each kind of row needs and holds rows back to fit
  (see :doc:`experiments`).
- Timing columns are only meaningful when nothing else heavy runs; ``--repetitions N`` averages the times.
- Keep heavy outputs and scratch runs out of synced folders (Dropbox, Nextcloud and the like).

Reading the progress box
------------------------

With ``-v`` in a terminal a stage draws one live screen: a line for each machine (workers as blocks, CPU, RAM, swap and
disk), the checklist of the stages (name, first line of the docstring, times), and under "Current stage" a bar for the
tables of the stage and, for the one that runs, its rows done over the total, its description, its dataset and a plot of
the rows per second, followed by the plots that are drawn. In ``enb run`` the log is at the bottom, and F5, F6 and F7 change the CPU
limit, the memory limit and the span of the speed plots while the stage runs (:doc:`running_stages`). When a stage
of ``enb run`` ends it leaves one line (``Stage experiment done in 4.4s (9 rows)``, and one per table from ``-vv``); a script run
with ``python`` ends with a box of the stages and the tables, each with its time and its description. When the
output is not a terminal (a log file, a pipe, a CI job) there is no live screen: each table prints a box of its own, with
the rows done, their speed and the average jobs and CPU and the peak RAM (``Avg. Jobs``, ``Avg. CPU``, ``Peak RAM``).
The run of ``enb run`` ends with one box: the stages and, under them, the reports that were built.
``enb.report_table(title, rows)`` shows a table of your own results, given as a list of dictionaries, in a box of the
same style (from ``-v``).

Common mistakes
---------------

- Forgetting the side effects of ``import enb``: it changes to the folder of the script, replaces ``print`` with the
  |enb| logger, turns numpy floating point errors and ``UserWarning`` into exceptions, and parses its options from the
  command line (read them in ``enb.config.options``).
- Running heavy experiments, builds or tests inside a synced tree.
- Editing generated files (``output/``, or ``persistence/``, ``plots/``, ``analysis/``; ``report/<name>/_generated/``)
  instead of changing the code and running again.
- Changing what a task does without changing its name (see above).

Not covered yet
---------------

- One analysis over several experiments: combine their tables with pandas and use ``enb.Analysis(df=...)``.
- ``get_df`` returns a dataframe indexed by the key values: ``df.loc[path]``, ``df.loc[(path, task_name)]``. In a
  plain |Table| without ``dataset=``, set ``path_fields = True`` if its keys are file paths (:ref:`sec_row_keys`).
- A plain |Table| takes its inputs only through ``Table(dataset=...)`` or ``get_df(target_indices=...)``. If such
  a table was computed with ``get_df(target_indices=...)``, an ``enb.Analysis`` of it calls ``get_df()`` again and
  computes every file of the dataset folder: prefer ``dataset=``.

More
----

- :doc:`getting_started`, :doc:`showcase` and :doc:`walkthrough` for the complete tour.
- :doc:`running_stages` for ``enb run``, ``enb touch`` and ``enb clean``.
- :doc:`experiments` and :doc:`analyzing_data` for tasks, columns, memory and every analyzer.
- :doc:`command_line_interface` for ``enb install`` and the options of scripts.
