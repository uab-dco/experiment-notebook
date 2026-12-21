.. include:: ./tag_definition.rst

.. _running_stages:

Running experiments in stages: ``enb run`` and ``enb clean``
============================================================

Real experiments rarely fit in one script. You prepare the data, you search for good parameters, you compress with the
chosen ones, and you plot. |enb| supports this directly: a *project* is a folder of numbered **stage scripts**
(``s0_...py``, ``s1_...py``, ...), and the command ``enb run`` executes them in order inside a container that
fixes the versions of every dependency. ``enb clean`` removes what ``enb run`` keeps for the project.

Why stages
----------

- **Reproducible:** every stage runs in the same container image, built from the |enb| version that created it and the
  pinned versions of its dependencies. The Python of the host does not matter.
- **Resumable:** the results of each stage are stored in the project's ``output/persistence/`` folder, so running a stage
  again only computes what is missing.
- **Selectable:** run all the stages, one of them, or a range, with options that can differ between runs.
- **Portable:** the same project can run on a cluster of computers with ``enb run --ssh_csv``
  (see :doc:`cluster_setup`).

Project layout
--------------

.. code-block:: text

    my_experiment/
        dependencies.txt      extra Python packages your stages need (one requirement per line); optional
        s0_make_datasets.py   stage 0: prepare the data
        s1_search.py          stage 1: first experiment
        s2_compress_plot.py   stage 2: experiment, tables and plots
        datasets/             input data (symbolic links to the originals are fine)
        plugins/              codec binaries and wrappers
        enb.ini               optional project options
        report/<name>/        your reports (see :doc:`reports`)
        output/               created by |enb|: everything that the stages produce
            persistence/      one ``<Table>.parquet`` folder per table (what a rerun reuses)
            <script>/         the plots of each stage and the tables behind them, side by side
                              (``saving_by_cohort.pdf``, ``.png``, ``.csv`` and ``.tex``)

A project that already has ``persistence/``, ``plots/`` or ``analysis/`` folders at its root, from before
``output/`` existed, keeps using them. The folders are the ``persistence_dir``, ``plot_dir`` and ``analysis_dir`` options,
and the reports are in ``report_dir`` (``report`` by default).

When the last stage ends, ``enb run`` builds the reports of ``report/`` that changed (see :doc:`reports`).

``enb init my_experiment`` creates such a project to complete (``enb init`` alone uses the working folder): a stage that
prepares sample data (``s0_data.py``), a stage with a table and its plots (``s1_experiment.py``), the documents
``report/results`` (a LaTeX report) and ``report/slides`` (Beamer slides) that include those plots, and a ``.gitignore``.
It runs as it is (``cd my_experiment && enb run``) and never overwrites a file that exists.

A file is a stage if its name is ``s<number>_<anything>.py`` (or ``stage<number>_<anything>.py``; use one of the
two forms in a project, not both). The number may have decimals: ``s1.5_tune.py`` runs
between ``s1_*.py`` and ``s2_*.py``. The stages are ordered by that number, read as a decimal number
(so ``s2`` comes before ``s10``). The first line of the docstring of a stage should be a short, descriptive sentence of
what it does (without a ``Stage 3.4:`` prefix). ``enb run`` shows the name of each stage (the file name without the
number and ``.py``) and that line in the checklist of stages, so choose descriptive names. Likewise, set the class attribute ``description`` of a table to a short sentence that says what it accomplishes (else the first line of its own docstring is shown) and it is listed next to the table in the current stage. Each stage is an ordinary |enb| script. It runs with the project folder as its
working folder, so paths such as ``datasets/`` just work, and the other Python files at the root of the project (for
instance a ``common.py`` with shared functions) can be imported with a plain ``import common``. Nothing needs to be
done to make this so (``import enb`` also makes the folder of the script the working folder when you run it with
``python``):

.. code-block:: python

    #!/usr/bin/env python3
    """Stage 1: what it does, which files it reads and which files it writes."""
    import enb
    import common  # a module at the root of the project

    ...  # declare your experiment and analysis, as in the previous chapters

Stages should read what the previous ones wrote (in ``output/``, or ``persistence/``, ``analysis/`` in an older project, or ``datasets/``) and fail with a
clear message when it is missing, instead of calling each other. Keep each stage's outputs in its own
``output/<script name>/`` folder (``plots/<script name>/`` and ``analysis/<script name>/`` in an older project).

``enb run``
-----------

Run it from the project folder:

.. code-block:: bash

    enb run                 # every stage, in order
    enb run 1               # the stages of group 1: s1_*.py, s1.5_*.py, ...
    enb run 1.5             # exactly the stage s1.5_*.py
    enb run 0-2             # every stage of groups 0, 1 and 2
    enb run search          # the stage named search (s1_search.py); if several are named so, they are listed
    enb run s1_search.py    # only that script

Choosing the stages
+++++++++++++++++++

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Selector
     - Stages that run
   * - *(none)*
     - Every stage of the project
   * - ``N`` or ``sN``
     - Every stage of group N, including ``sN_*.py`` and ``sN.y_*.py``
   * - ``x.y`` or ``sx.y``
     - Exactly that stage
   * - ``x-y``
     - Every stage of every group in that range
   * - a stage name, e.g. ``search``
     - The stage ``sN_search.py``. If several stages have that name, none runs and they are listed with their
       numbers, so that you can choose one
   * - a script name
     - Only that script

Options: before and after the stage
+++++++++++++++++++++++++++++++++++

The options of ``enb run`` itself go **before** the stage selector. Everything **after** it is handed to the script of
every selected stage, so any |enb| option can be given there:

.. code-block:: bash

    enb run --dry-run 2             # option of enb run, then the stage
    enb run 1 --chunk_size 256 -v   # options for the script of stage 1

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Option of ``enb run``
     - Meaning
   * - ``--dry-run``
     - Only show the container commands that would be run (and, with a cluster, the ssh, sshfs and firewall
       commands).
   * - ``--engine E``
     - Container engine: ``podman`` (rootless is enough) or ``docker``. By default, podman if found, then docker.
   * - ``--engine-opts "OPTIONS"``
     - Extra options appended to ``<engine> run``, e.g. ``--engine-opts "--shm-size=8g --cpus 4"``. Your option
       replaces the corresponding default of |enb|.
   * - ``--symlink-depth N``
     - How many directory levels below the project are searched for symbolic links to mount (default 2).

What happens the first time
+++++++++++++++++++++++++++

1. |enb| creates the container definition of the project (a ``Containerfile``, a ``dependencies.txt`` with the
   pinned requirements of |enb| followed by your own ``dependencies.txt``, and, if |enb| is installed from source,
   a link to a copy of its code). It is **not** stored in the project but in your user configuration folder
   (``~/.config/enb/run/<project path>`` on Linux); the copy of the |enb| code is one per version, shared by all
   your projects (``~/.config/enb/src/``), and removed when no project uses it any more.
2. It builds the image (the first run needs network access and takes a while). Later runs reuse the image; it is
   rebuilt if your ``dependencies.txt`` or the |enb| code changed.
3. For each selected stage it runs ``python <stage>.py <your options>`` in a container with the project mounted at
   ``/work``. Files you write there appear in your project folder.
4. When the last stage ends, it builds the reports of ``report/`` whose inputs changed (the checklist of the stages has an ``R``
   row for them), and the run ends with one box: the stages and, under them, a row for each report.

To add a Python package, put it in the project's ``dependencies.txt`` and run again. A package that is not on PyPI
as a wheel can be given as a tarball URL (the container has no ``git``).

Data outside the project
++++++++++++++++++++++++

Symbolic links inside the project (for example ``datasets/`` pointing to the original data) are mounted into the
container at the same path, so the stages see the same files as you do. Folders such as ``.git``, ``__pycache__``,
``venv`` or ``node_modules`` are never searched. If a link is deeper than the search depth, raise it with
``--symlink-depth`` or mount the path yourself with ``--engine-opts "-v /host/path:/host/path"``.

Resources
+++++++++

- **Shared memory:** containers get only 64 MB of ``/dev/shm`` by default; ``enb run`` passes 90% of the host RAM
  (a ceiling, used only on demand). Change it with ``--engine-opts "--shm-size=..."``.
- **Memory limits:** the stage gets a RAM limit of 95% of the host RAM plus the host's swap, and is the preferred
  victim of the kernel's out-of-memory killer, so that a memory spike goes to swap instead of killing the machine.
  See :doc:`experiments` for how |enb| schedules rows according to the memory they need.
- **GPUs:** if the host has an NVIDIA GPU and the NVIDIA container toolkit is installed, it is passed to the container.
- **One run at a time:** |enb| already parallelizes inside a run. Do not start two ``enb run`` of the same project at
  once: they compete for CPUs and memory, distort timing columns, and the second writer on a table is refused.
- **Stopping:** press Ctrl-C once; workers and external codecs are stopped, locks released, and what was already saved
  is kept. A second Ctrl-C forces the exit. ``enb`` ends with one line (``enb: interrupted (Ctrl-C), stopping.``) and
  status 130, without a traceback. Running again resumes the work.

One screen for the whole run
++++++++++++++++++++++++++++

In a terminal (with ``-v``), ``enb run`` takes the screen once, before the first stage, and gives it back when all the
stages and reports are done, or when one fails or you stop the run. Each stage draws its box on that screen. What
would otherwise stay in the terminal as each stage ends (its log and summary, the output of the stages that do not
import enb, and messages of ``enb run``) is kept in ``.enb/screen.log`` meanwhile, and printed in order when the screen
is given back, followed by the box of the reports.

Changing the limits while a stage runs
++++++++++++++++++++++++++++++++++++++

In the screen of ``enb run`` (when the output is a terminal), the bottom border of the box lists keys that change how
the stage runs, without stopping it (``log level [Ins]/[Del]  CPU limit [F5]  mem limit [F6]  ▁▃▅ all [F7]  RAM packing [F8]``):

- **F5** (CPU limit) and **F6** (memory limit) open an editor in the place of the log. Up and down choose all the
  machines or one of them, left and right change the value (one CPU, or 5% of the RAM, per key press), Enter applies
  and Esc cancels. The value for all the machines replaces those set for each one.
- **F7** changes the span of the speed plots: by default (``all``) they show the whole run, autoscaled; F7 goes through
  fixed spans (1 minute to 1 day) and back to ``all``.
- **F8** (RAM packing) opens the same editor for how tightly rows are packed in the memory that they may use: 0 reserves the
  peak of every row (the default), 1 what they use on average.
- **Insert** and **Delete** raise and lower the level of the messages that the log area shows (its title lists the
  levels, the current one in brackets).

The CPU limit can be raised over the ``cpu_limit`` of the options, up to all the CPUs of this machine (the pool of
processes grows with it). With ray it cannot go over the CPUs that ray has in a node (its ``cpu_limit`` in the cluster
CSV). The editor shows the maximum (``at most``).
The memory limit cannot go over the RAM plus the swap of the machine. With a ``memory_limit`` of 0 the memory limit
starts as ``unlimited``; once set, the rows are planned within it, and going past the maximum makes it unlimited again.

The new limits apply to the rows that start afterwards: rows that are running go on, and so do the few that were
already waiting in the pool for a process. With a cluster, the head sends
them to each node, where they hold the rows that wait in its gate. They apply
to the stage that is running only and are **not recorded**: the next stage and the next run start from the options
and ``.ini`` files, which are the place to change what runs next time.

Several computers
+++++++++++++++++

``enb run --ssh_csv cluster.csv`` runs the same stages on a group of computers with ray, starting the same image on
every node through ssh. See :doc:`cluster_setup`.

``enb touch``
-------------

``enb touch`` sets the modification time of the stage scripts so that the oldest is the first to run: ``ls -tr`` then
lists them in execution order.

``enb clean``
-------------

``enb run`` keeps three things per project **outside** the project folder: the container image, a local copy
used as build context, and the container definition. ``enb clean`` removes all three, and the shared copies of the
|enb| code that no project uses any more. Your project files, ``output/`` (or ``persistence/``, ``plots/`` and
``analysis/``) and ``report/`` are never touched.

.. code-block:: bash

    enb clean           # for the project in the current folder
    enb clean --all     # for every project of this host

Use it to reclaim disk space, or to start from a fresh image (the next ``enb run`` rebuilds everything). Images are
large, so cleaning projects you no longer run is worthwhile.

Installing plugins and dependencies in their own stage
------------------------------------------------------

``enb install <name> <dir>`` (and ``enb.plugins.install("<name>")`` from a script) copies a plugin, builds it if needed,
and pip-installs *and upgrades* the Python packages the plugin declares, so they are up to date. They are also added to
the project's ``dependencies.txt`` so that the container of ``enb run`` has them too. When a plugin is already present,
``enb.plugins.install`` only installs what is missing or has a version that does not satisfy the requirement, and
downloads nothing otherwise (pass ``update_dependencies=False`` to skip even that check).

Installing can fail (no network, a missing compiler, a version conflict). So that this does not break the stages that
use the plugin, put the installation in a stage of its own, run first::

    my_experiment/
        s0_install.py        # only installs
        s1_experiment.py     # imports what s0 installed

.. code-block:: python

    # s0_install.py
    import enb.plugins

    for name in ("zip", "zstandard"):
        enb.plugins.install(name, f"plugins/{name}")

If it fails, the error is reported there, with its pip output, and you fix the problem and run only that stage
again (``enb run s0``). The other stages are not loaded half-way, and once ``s0`` has succeeded they find everything in place.

Without the container
---------------------

Stages are plain Python scripts, so ``python s1_search.py --chunk_size 256`` still works in your own environment, with
whatever versions are installed there. Use ``enb run`` when you want the result to be reproducible by others.
