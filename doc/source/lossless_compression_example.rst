.. Description of an image compression experiment example (using enb.compression)

.. include:: ./tag_definition.rst

Lossless Compression Experiment
===============================

This page explains the general dynamics of using the |LosslessCompressionExperiment| class.
This class is a subclass of |CompressionExperiment|, which performs compression, decompression
and verifies that lossless compression is achieved.


.. note::
    * This example assumes you have understood the :doc:`basic_workflow` example, and that you have successfully
      followed the installation instructions in :doc:`installation`.

    * Most ideas applicable to lossless compresesion experiments are also valid for lossy compression,
      described in the next page.

    * The |compression| and |datasets| modules implement most of the functionality specific to image compression
      experiments.

Lossless compression template installation
------------------------------------------

A template for lossless compression experiments is provided as the `lossless-compression` plugin in enb.
To install this plugin under the `lc/` folder, run (after following :doc:`installation`)::

    enb install lossless-compression lc

You should see a message similar to the following::

    Template 'lossless-compression' successfully installed into 'lc'.

The script `lc/lossless_compression_experiment.py` is the experiment: you can read it, run it and make your own
modifications. The folder also has a `datasets/` folder with a sample image, a `plugins/` folder where the codecs are
installed, and an `enb.ini` file with the options of the project. The codecs are |enb| plugins; in this example, we
install the `zip` plugin (LZ77+Huffman, LZMA and BZIP2) with::

    enb install zip lc/plugins/zip

The whole lossless script
-------------------------

This is the complete template: one file, with the four parts that all `enb` experiments have. It is *declared*: you say
what the dataset, the tasks, the experiment and the plots are, and `enb` runs it (in parallel, storing every result)
and draws the plots when the script ends. There is no loop, no `main` and no call to `get_df()`.

.. literalinclude:: ../../enb/plugins/template_lossless_compression/lossless_compression_experiment.py.enbt
   :language: python
   :start-at: import sys

Run it with::

    cd lc
    python lossless_compression_experiment.py

(or with `enb run`, see :doc:`running_stages`). This writes the figures and tables in `lc/output/lossless_compression_experiment/`,
and stores the results in `lc/output/persistence/`, so that images do not need to be analyzed again, and compression is
not performed again unless you add new codecs, images or columns to your experiment. The four parts are explained next.

1. Dataset: the images
----------------------

.. literalinclude:: ../../enb/plugins/template_lossless_compression/lossless_compression_experiment.py.enbt
   :language: python
   :start-at: # 1. Dataset
   :end-before: # 2. Tasks

By default, all `*.raw` images under the `datasets/` folder are the input dataset, and they can be organized in
subfolders as needed (symbolic links are followed). Note that:

    * The :class:`enb.Dataset` can have a root folder other than `datasets/` (``enb.Dataset("my_images")``), and be split in
      cohorts with globs, e.g., ``enb.Dataset("datasets", cohorts={"8bit": "*u8*.raw", "16bit": "*u16*.raw"})``,
      to group the plots by them. A list of paths, a generator or a function that returns them can also define a cohort.

    * A different extension than `raw` (or an empty string, to find all the files) can be set in the
      `dataset_files_extension` attribute of the experiment class.

Images used in this experiment need to satisfy the following requirements:

    - Be in raw (uncompressed, fixed-length output) format, preferably with '.raw' extension.
      BSQ order is assumed in case more than one color component or spectral band is present.

    - Image file names must contain a tag such as 'u8be-3x600x800' in their name.

        * *u* or *s* should be used for unsigned or signed data
        * *8*, *16* or *32* indicate the bitdepth in bits of each sample
        * the geometry part of the tag is ZxYxX, where X, Y and Z are, respectively,
          the image's width, height and number of spectral components (bands).

In the `lossless-compression` plugin, a sample image `image_u8be-2x128x128.raw` is included
for ease of reference, and can be removed at any point.

2. Tasks: the codecs
--------------------

.. literalinclude:: ../../enb/plugins/template_lossless_compression/lossless_compression_experiment.py.enbt
   :language: python
   :start-at: # 2. Tasks
   :end-before: # 3. Experiment

Compression experiments use Codecs as |ExperimentTask| subclasses. In particular, |LosslessCompressionExperiment|
expects subclasses of |LosslessCodec|.

The |enb| library provides a wide range of lossless and lossy codecs that can be installed via
the command line interface. A list of available codecs can be shown with the following command::

    enb install --list codec

It is recommended that you install your codec plugins under the `plugins/` folder created under
the installation dir of the `lossless-compression` plugin, as we did with `zip`.

The template creates one instance of every lossless codec that it finds in `plugins/`, with its default parameters.
To choose the codecs and their parameters, replace that list by your own. For instance, to compare BZIP2 and LZMA at
their best and worst configuration levels:

.. code-block:: python

    codecs = [plugins.zip.LZMA(compression_level=1),
              plugins.zip.LZMA(compression_level=9),
              plugins.zip.BZIP2(compression_level=1),
              plugins.zip.BZIP2(compression_level=9)]

Codecs that are not in a plugin can be written as shown in :doc:`defining_new_compressors`.

3. Experiment: rate, times and a column of our own
--------------------------------------------------

.. literalinclude:: ../../enb/plugins/template_lossless_compression/lossless_compression_experiment.py.enbt
   :language: python
   :start-at: # 3. Experiment
   :end-before: # 4. Plots

The experiment applies every task to every file. Its columns (compressed size, `bpppc`, `compression_ratio_dr`,
compression and decompression times, efficiency with respect to the entropy, the properties of the image...) come with
|LosslessCompressionExperiment|, which also verifies that the reconstruction is lossless. The method
`column_space_saving_percent` is a column of our own: any method named `column_<name>` that receives the sample and the
row (with the values of the columns computed before) is a new column. If you need no columns of your own, you can use
|LosslessCompressionExperiment| directly. Rows are computed in parallel and persisted.

4. Plots: what is compared
--------------------------

.. literalinclude:: ../../enb/plugins/template_lossless_compression/lossless_compression_experiment.py.enbt
   :language: python
   :start-at: # 4. Plots

Each plot is declared on the experiment, with the columns that it shows and how to group them; here, one group per
codec (`task_label`). They are drawn in parallel when the script ends. You can check the :doc:`analyzing_data` page for
all the plots and their options.

An example plot produced by this experiment, e.g., the compressed data rate in bits per sample,
is shown in the next figure:

.. figure:: _static/lossless_experiment/meanbars_bpppc_by_task_label.png

and the compression time against the compressed data rate:

.. figure:: _static/lossless_experiment/scatter_compression_time_seconds_vs_bpppc_by_task_label.png

Saving the compressed and/or reconstructed files
------------------------------------------------

One can easily copy all compressed and/or reconstructed files processed during the execution
of a compression experiment. You simply need to add the `compressed_copy_dir_path` and/or the `reconstructed_dir_path`
arguments to the constructor of your CompressionExperiment, e.g.:

.. code-block:: python

    experiment = LosslessExperiment(codecs=codecs, dataset=data,
                                    compressed_copy_dir_path="compressed/",
                                    reconstructed_dir_path="reconstructed/")

.. note::
    Subclasses of LosslessCompressionExperiment automatically perform the lossless reconstruction verification, it is
    **not** needed to use the `reconstructed_dir_path` parameter and compare the reconstructed files manually.
