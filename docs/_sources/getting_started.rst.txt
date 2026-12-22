.. include:: ./tag_definition.rst

Getting started: a compression project in five sessions
=======================================================

This is the quickest way into |enb|. It follows **one project that grows**:
you have a folder of images, you want to know which lossless codec to use, and in the end you need figures for a paper.
Each session takes a few minutes, ends with something you can run and look at, and leaves the project ready for the next
one. Every script on this page was run as shown, on synthetic images. The pages of the :doc:`manual <walkthrough>` explain
each concept in depth; they are linked where they are needed.

.. contents::
   :local:
   :depth: 1


Session 0: set up (2 minutes)
-----------------------------

Create a folder for the project, a virtual environment, and install |enb| and the codecs you want to compare:

.. code-block:: bash

    mkdir codecs_project && cd codecs_project
    python3 -m venv .venv && source .venv/bin/activate
    pip install enb
    enb install zip plugins        # LZMA, BZIP2, LZ77+Huffman, ... in ./plugins

Your data goes in ``datasets/``. Image samples are raw files whose names carry the geometry, as in
``rings02-u8be-1x160x160.raw``: the data type (``u8be``: unsigned, 8 bits, big endian; ``u16le``: 16 bits, little
endian), and the number of bands, height and width. (Other formats and ways of describing them are in
:doc:`image_compression` and :doc:`data_curation`.)

Platform notes, containers and the compiler needed by some codecs are in :doc:`installation`; you can postpone them.


Session 1: a first answer (5 minutes)
-------------------------------------

Write ``tour1.py``:

.. code-block:: python

    import enb
    from plugins import LZMA, BZIP2

    # 1. Dataset: the input files
    data = enb.Dataset("datasets")

    # 2. Tasks: what is applied to each file
    codecs = [LZMA(), BZIP2()]

    # 3. Experiment: every task on every file
    experiment = enb.compression.LosslessCompressionExperiment(codecs=codecs, dataset=data)

    # 4. Plots: declared, and drawn when the script ends
    analysis = enb.Analysis(experiment)
    analysis.plot(enb.analysis.MeanBars("bpppc", group_by="task_label"))

and run it with ``python tour1.py``. There is no ``main``, no loop and no ``get_df()``: you declared *what* you want, in the
four parts that every experiment has (dataset, tasks, experiment and plots), and |enb| computes the table (every image
with every codec, in parallel) and draws the figure when the script ends. The sessions that follow change one part at a
time; the :doc:`showcase` has the complete picture.

.. figure:: _static/walkthrough_b/first_result.png
    :width: 70%
    :alt: Mean compressed data rate of two codecs

    ``output/tour1/``: the figure as a PDF and a PNG, and the numbers behind it, as CSV and as a LaTeX table.

Now run it again, with ``-v``. Nothing is computed: the stored rows of the 60 images and the 120 (image, codec) rows are
loaded in a fraction of a second, and the tables of the box at the end are complete at once. Every table is stored automatically in ``output/persistence/`` (one Parquet folder per table), so a run only
computes what is missing: new images, new codecs or new columns. If a run is interrupted, running it again continues
from what was saved.

*You now have:* a table with one row per (image, codec) and many columns (rate, ratio, times, image properties), in a
plain pandas DataFrame if you want it (``experiment.get_df()``), and a figure.


Session 2: your data, in groups (5 minutes)
-------------------------------------------

Real datasets have parts: corpora, sensors, bit depths. Declare them as *cohorts* of the dataset, with globs relative
to its folder:

.. code-block:: python

    data = enb.Dataset("datasets", cohorts={"8bit": "*u8*.raw", "16bit": "*u16*.raw"})

A cohort can also be given by a list of paths, a generator, or a function that returns them (to read a catalog, for
instance). Before computing anything, ask |enb| whether the project makes sense:

.. code-block:: bash

    $ enb check tour2.py
    tour2.py:
      Dataset datasets: 8bit: 48 files, 16bit: 12 files
      Table ImagePropertiesTable: 60 rows stored in output/persistence/ImagePropertiesTable.parquet (9.6 kB); 60 of 60 expected rows are stored.
      Table MyExperiment: nothing stored yet in output/persistence/MyExperiment.parquet; 240 rows to compute.
      Plot Boxplot('space_saving_percent') group_by='task_label' -> output/tour2/boxplot_space_saving_percent_by_task_label.pdf
      Plot Scatter('bpppc', 'compression_time_seconds') group_by='task_label' -> output/tour2/scatter_compression_time_seconds_vs_bpppc_by_task_label.pdf
      Checklist:
        [x] dataset datasets found, no empty cohort
        [x] table ImagePropertiesTable computed (60 of 60 rows)
        [ ] table MyExperiment computed (nothing stored yet)
        [ ] plot Boxplot('space_saving_percent') drawn (1 of 1 figure files missing)
        [ ] plot Scatter('bpppc', 'compression_time_seconds') drawn (1 of 1 figure files missing)
        [?] no report or slides (no folder with a document in report/): `enb report new <kit> <name>` creates one
      The script stopped at the first computation of a table: what it declares after that point was not checked.

    1 of 1 scripts checked fine.

``enb check`` runs your scripts up to the point where a table would be computed and stops there: it finds missing
dataset folders and empty cohorts, tells you which datasets each script uses, how much of each table is already
stored (so you know how long the real run will take), which plots are declared and a checklist of what is still to do. A misspelled plot option or
column (``legend_colum_count``, ``group_by="task_lable"``) is an error, with a suggestion, as soon as the plot is declared. Two options turn the same script into a pilot run or a partial run:

.. code-block:: bash

    python tour2.py -q                 # a few files of each cohort: fast, to see that everything works
    python tour2.py --cohort 16bit     # only that cohort (several: --cohort 8bit,16bit)

Both are command-line options of every script, and you can also put them in an ``enb.ini`` file in the project.

*You now have:* the habit of checking, then piloting with ``-q``, then running everything.


Session 3: your own measurements and parameter sweeps (10 minutes)
------------------------------------------------------------------

A column is a method of the experiment (part 3), and several levels of one codec are just more tasks (part 2). Subclass the experiment, add a column, and compare several levels of one codec at once:

.. code-block:: python

    import enb
    from plugins import LZMA, BZIP2

    # 1. Dataset: the input files, in two cohorts
    data = enb.Dataset("datasets", cohorts={"8bit": "*u8*.raw", "16bit": "*u16*.raw"})

    # 2. Tasks: BZIP2 and LZMA at three levels
    codecs = [BZIP2()] + [LZMA(compression_level=level) for level in (1, 5, 9)]

    # 3. Experiment: every task on every file, plus a column of our own
    class MyExperiment(enb.compression.LosslessCompressionExperiment):
        def column_space_saving_percent(self, sample, row):
            return 100 * (1 - 1 / row["compression_ratio_dr"])

    experiment = MyExperiment(codecs=codecs, dataset=data)

    # 4. Plots: declared, and drawn when the script ends
    analysis = enb.Analysis(experiment)
    analysis.plot(enb.analysis.Boxplot("space_saving_percent", group_by="task_label"))
    analysis.plot(enb.analysis.Scatter("bpppc", "compression_time_seconds", group_by="task_label",
                                       show_individual_samples=False))

Because tables are stored, adding ``column_space_saving_percent`` (or one more LZMA level) after a long run computes only
what is new. Put many parameters in *one* experiment, as above, instead of running many small ones: |enb| keeps every
CPU busy, reads each image once and keeps one persistence. For codecs that are not in a plugin, see
:doc:`defining_new_compressors`; for the details of experiments, tasks and memory, :doc:`experiments`.

*You now have:* a custom metric, a sweep, and two kinds of figure from the same table.


Session 4: figures for the paper (10 minutes)
---------------------------------------------

Add ``style="ieee"`` to get journal-sized fonts, line widths and figure sizes; ask for the width of a column (3.5
inches) or of a page (7.16 inches). Each plot is one line, and the options say what to compare:

.. code-block:: python

    analysis = enb.Analysis(experiment, style="ieee")
    analysis.plot(enb.analysis.Line("size_bytes", "bpppc", group_by="task_label", baseline="LZMA level 5",
                                    average_identical_x=True, fig_width=3.5))
    analysis.plot(enb.analysis.Boxplot("bpppc", group_by="task_label", where="size_bytes > 50000", fig_width=3.5))
    analysis.plot(enb.analysis.JointTable("task_label", "type_name", "bpppc"))

* ``group_by`` draws one group per value of a column (here, one per codec).
* ``baseline`` compares every group against one of them (the first plot shows differences to LZMA level 5).
* ``where`` selects rows with a pandas query; a named ``analysis.transform(...)`` changes the dataframe for some plots.
* ``enb.analysis.JointTable`` produces a LaTeX table (``output/<script>/``) and an image of it.

.. figure:: _static/walkthrough_b/boxplot_ieee.png
    :width: 60%
    :alt: Boxplot of the compressed data rate of four codecs, IEEE style

    A boxplot in the ``ieee`` style, 3.5 inches wide, as a vector PDF and a PNG.

The other plot kinds (histograms, colormaps, dictionary-valued columns, extra lines and annotations) are in
:doc:`analyzing_data`. Prefer something enb does not draw? The table is a pandas DataFrame, and ``enb csv`` exports every
stored table to CSV.

*You now have:* figures and tables that go straight into a LaTeX document.


Session 5: a project that others can rerun (10 minutes)
-------------------------------------------------------

When the work grows, split it into numbered *stage scripts* and let |enb| run them in order in a container that fixes the
versions of everything:

.. code-block:: text

    codecs_project/
        dependencies.txt          # the versions, pinned once
        s0_data.py                # curate or version the dataset
        s1_compression.py         # the experiment (Session 3)
        s2_plots.py               # the figures (Session 4)
        enb.ini                   # options shared by all stages
        datasets/
        report/paper/             # your paper: the text is yours, the figures are chosen by key
        output/                   # what the stages produce: output/persistence/, output/s2_plots/, ...

.. code-block:: bash

    enb check                         # every stage, without computing anything
    enb report new paper-ieee paper   # report/paper/, from a template (enb report kits lists them)
    enb run                           # all the stages in order, in the container, then the reports that changed
    enb run compression -q            # only one stage, as a pilot
    enb report                        # the documents of the project and whether they are up to date
    enb clean                         # when you are done: free the disk

In ``report/paper/main.tex`` a figure is chosen by its key, not by its path: a plot of ``s2_plots.py`` declared with
``name="rates"`` is ``\enbfigure[caption={Rate}]{plots:rates}`` (``enb report list`` prints the keys of the plots), so
that the paper follows the experiment every time it runs again (:doc:`reports`). To start a new project with this shape,
``enb init my_project`` writes two stages, a report and slides to complete. The details of the stages, and what happens
the first time, are in :doc:`running_stages`. The same stages run on several computers with ``enb run --ssh_csv cluster.csv`` (:doc:`cluster_setup`), and if an AI agent writes or runs the experiments, give it
the skill file described in :doc:`agents`.

*You now have:* a folder that anyone can run again, on one computer or on a cluster, and get the same results.


Where to go next
----------------

* A concept you want to understand in depth: :doc:`experiments` (tasks, families, memory, ``save_period``),
  :doc:`analyzing_data` (all plots), :doc:`data_curation` (versions of a dataset).
* Coming from |enb| 1.x: :doc:`whats_new`.
* Every option and command: :doc:`command_line_interface` and :doc:`api`.
