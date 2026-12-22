.. showcase

A complete experiment in a few lines
====================================

Compress 60 images with five codecs, add a column of our own, and plot the results. An experiment is *declared*:
you say what the dataset, the tasks, the experiment and the plots are, and `enb` runs it, in parallel and storing every
result, and draws the plots. There is no loop to write, and no file to read or write by hand. Everything below is
real: the code is what ran, the terminal capture is its execution, and the figures are what `enb` wrote.

The whole script
----------------

This is one file, ``s0_showcase.py``, with the four parts that all `enb` experiments have:

.. literalinclude:: ../showcase_example.py
   :language: python
   :start-at: import enb

Run it with ``enb run``, in a container:

.. image:: _static/showcase/showcase.gif
   :align: center
   :alt: Terminal capture of the run

Each codec is run on each image; times, sizes, ratios and distortion are columns of the table, computed in parallel and
stored, so that running it again only computes what is new. The four parts are explained next.

1. Dataset
----------

The input files: a folder, optionally split into named cohorts with globs (for example ``cohorts=dict(smooth="smooth/*.raw")``),
which then can be used to group the plots.

.. literalinclude:: ../showcase_example.py
   :language: python
   :start-at: # 1. Dataset
   :end-before: # 2. Tasks

2. Tasks
--------

What is applied to each file. A task is any object with parameters, here a codec; the zip plugin (``enb install zip .``)
brings these three. Your own are a class with a ``compress`` method (see :doc:`defining_new_compressors`).

.. literalinclude:: ../showcase_example.py
   :language: python
   :start-at: # 2. Tasks
   :end-before: # 3. Experiment

3. Experiment
-------------

Every task on every file. The columns of the table (``bpppc``, ``compression_time_seconds``, ...) come with the
experiment, and the method ``column_space_saving_percent`` is a column of our own. Rows are computed in parallel and
persisted.

.. literalinclude:: ../showcase_example.py
   :language: python
   :start-at: # 3. Experiment
   :end-before: # 4. Plots

4. Plots
--------

Each plot is declared on the experiment, with the columns that it shows and how to group them. They are drawn in
parallel when the stage ends, in the style you choose, as PNG and PDF. The tables and figures can also be referenced from
reports, slides and papers (:doc:`reports`), so the numbers are never copied by hand.

.. literalinclude:: ../showcase_example.py
   :language: python
   :start-at: # 4. Plots

Rate against time, one color per codec:

.. image:: _static/showcase/scatter.png
   :align: center

Boxplots, with the individual samples:

.. image:: _static/showcase/boxplot.png
   :align: center

Each codec against a baseline:

.. image:: _static/showcase/baseline.png
   :align: center

Mean of a column for each group:

.. image:: _static/showcase/bars.png
   :align: center

Next steps
----------

* The same code on several computers: :doc:`cluster_setup`.
* Organize it in numbered stages: :doc:`running_stages`.
* More about tables and columns: :doc:`basic_workflow`.
* A longer, image compression example: :doc:`lossless_compression_example`.
