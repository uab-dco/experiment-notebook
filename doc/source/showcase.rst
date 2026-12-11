.. showcase

A complete experiment in a few lines
====================================

Compress 60 images with five codecs, add a column of our own, and plot the results. Everything below is real: the
code is what ran, the terminal capture is its execution, and the figures are what `enb` wrote.

The experiment
--------------

Each codec is run on each image; times, sizes, ratios and distortion are columns of the table, computed in parallel
and stored, so that running it again only computes what is new. The method ``column_space_saving_percent`` is a column
of our own.

.. code-block:: python

   import enb
   from plugins import LZ77Huffman, LZMA, BZIP2   # installed with: enb install zip .

   class MyExperiment(enb.icompression.LosslessCompressionExperiment):
       def column_space_saving_percent(self, sample, row):
           return 100 * (1 - 1 / row["compression_ratio_dr"])

   codecs = [LZ77Huffman(), BZIP2()] + [LZMA(compression_level=l) for l in (1, 5, 9)]
   df = MyExperiment(codecs=codecs).get_df()

.. image:: _static/frontpage/gallery/compression.gif
   :align: center
   :alt: Terminal capture of the run

Plots
-----

One call per figure. They are drawn in parallel, in the style you choose, as PNG and PDF.

Rate against time, one color per codec:

.. code-block:: python

   analyzer = enb.aanalysis.TwoNumericAnalyzer()
   analyzer.show_individual_samples = False
   analyzer.get_df(
       full_df=df, target_columns=[("bpppc", "compression_time_seconds")],
       group_by="task_label", legend_column_count=3,
       selected_render_modes="scatter")

.. image:: _static/frontpage/gallery/scatter.png
   :align: center

Boxplots, with the individual samples:

.. code-block:: python

   analyzer = enb.aanalysis.ScalarNumericAnalyzer()
   analyzer.show_individual_samples = True
   analyzer.get_df(
       full_df=df, target_columns=["space_saving_percent"],
       group_by="task_label", selected_render_modes="boxplot")

.. image:: _static/frontpage/gallery/boxplot.png
   :align: center

Each codec against a baseline:

.. code-block:: python

   analyzer = enb.aanalysis.TwoNumericAnalyzer()
   analyzer.average_identical_x = True
   analyzer.get_df(
       full_df=df, target_columns=[("size_bytes", "bpppc")], group_by="task_label",
       reference_group="LZMA level 5", selected_render_modes="line")

.. image:: _static/frontpage/gallery/baseline.png
   :align: center

Mean of a column for each group:

.. code-block:: python

   enb.aanalysis.ScalarNumericAnalyzer().get_df(
       full_df=df, target_columns=["bpppc"], group_by="task_label",
       selected_render_modes="hbar")

.. image:: _static/frontpage/gallery/hbar.png
   :align: center

Next steps
----------

* The same code on several computers: :doc:`cluster_setup`.
* Organize it in numbered stages: :doc:`running_stages`.
* More about tables and columns: :doc:`basic_workflow`.
* A longer, image compression example: :doc:`lossless_compression_example`.
