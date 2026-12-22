.. Description of a lossy image compression experiment example (using enb.compression)

.. include:: ./tag_definition.rst

Lossy Compression Experiment
============================

This page explains the general dynamics of using the |LossyCompressionExperiment| class.
This class is a subclass of |CompressionExperiment|, which performs compression, decompression
and computes several distortion metrics on the reconstructed images (compared to the originals).

Lossy compression template installation
---------------------------------------

Example code that serves as template for your lossy compression experiments can be installed
via the following command line command:

.. code-block:: bash

    enb install lossy-compression lc

This creates `lc/lossy_compression_experiment.py`, which you can read, run and modify, a `datasets/` folder with two
sample images, a `plugins/` folder where the codecs are installed and an `enb.ini` file with the options of the project.

In addition, we are going to install some lossy codecs from the ones listed
with `enb install --list codec`. Namely, JPEG-LS and the Versatile Video Coder (VVC).
These can be easily installed as enb plugins. Please be patient with the installation,
which compiles both tools from source:

.. code-block:: bash

    enb install jpeg lc/plugins/jpeg
    enb install vvc lc/plugins/vvc

The whole lossy script
----------------------

This is the complete template: one file, with the four parts that all `enb` experiments have. It is *declared*: you say
what the dataset, the tasks, the experiment and the plots are, and `enb` runs it (in parallel, storing every result)
and draws the plots when the script ends. There is no loop, no `main` and no call to `get_df()`.

.. literalinclude:: ../../enb/plugins/template_lossy_compression/lossy_compression_experiment.py.enbt
   :language: python
   :start-at: import sys

Run it with:

.. code-block:: bash

    cd lc
    python lossy_compression_experiment.py

(or with `enb run`, see :doc:`running_stages`). This writes the figures and tables in `lc/output/lossy_compression_experiment/`,
and stores the results in `lc/output/persistence/`, so that images do not need to be analyzed again, and compression is
not performed again unless you add new codecs, images or columns to your experiment. The four parts are explained next.

1. Dataset: the sample images
-----------------------------

.. literalinclude:: ../../enb/plugins/template_lossy_compression/lossy_compression_experiment.py.enbt
   :language: python
   :start-at: # 1. Dataset
   :end-before: # 2. Tasks

The same process of dataset curation as in :doc:`lossless_compression_example` must be followed (names with the
geometry tag such as `u8be-1x128x256`, raw files, optional cohorts).
In the template, a small sample is provided under `./datasets/` for ease of reference.

2. Tasks: families of codecs
----------------------------

.. literalinclude:: ../../enb/plugins/template_lossy_compression/lossy_compression_experiment.py.enbt
   :language: python
   :start-at: # 2. Tasks
   :end-before: # 3. Experiment

As for |LosslessCompressionExperiment|, we want to define the codecs, which are now subclasses of |LossyCodec| and
|NearLosslessCodec|.

In addition, to facilitate analysis and plotting, we define families of codecs: the same codec with several
parameters (here, the maximum error of JPEG-LS and the quantization parameter of VVC). To do so, we instantiate the
|TaskFamily| class and add the names of our codecs for each family. Each family is then drawn as one line. The template
only defines the families of the plugins that are installed, and stops with a message if there is none; to evaluate other codecs,
add their families in the same way.

3. Experiment: rate and distortion
----------------------------------

.. literalinclude:: ../../enb/plugins/template_lossy_compression/lossy_compression_experiment.py.enbt
   :language: python
   :start-at: # 3. Experiment
   :end-before: # 4. Plots

The experiment applies every task to every file: it compresses, decompresses and computes the distortion of the
reconstruction. Its columns (`bpppc`, `compression_ratio_dr`, `pae`, `psnr_dr`, the times, the properties of the image...)
come with |LossyCompressionExperiment|. The families are passed as `task_families`, which sets the `family_label`
column. Columns of our own are added as methods of the class, named `column_<name>`. If you need none, you can use
|LossyCompressionExperiment| directly. Rows are computed in parallel and persisted.

4. Plots: one line per family
-----------------------------

.. literalinclude:: ../../enb/plugins/template_lossy_compression/lossy_compression_experiment.py.enbt
   :language: python
   :start-at: # 4. Plots

Each plot is declared on the experiment, with the columns that it shows and how to group them, here one line for each
family. They are drawn in parallel when the script ends. You can check
the :doc:`analyzing_data` page for more information on how to analyze and plot results with |enb|.

An example plot produced by this experiment, e.g., the compressed data rate in bits per sample against the peak absolute error,
is shown in the next figure:

.. figure:: _static/lossy_experiment/line_pae_vs_bpppc_by_family.png

and the PSNR:

.. figure:: _static/lossy_experiment/line_psnr_dr_vs_bpppc_by_family.png

Saving the files of a lossy experiment
--------------------------------------

Just like with lossless compression experiments,
one can easily copy all compressed and/or reconstructed files processed during the execution
of a compression experiment. You simply need to add the `compressed_copy_dir_path` and/or the `reconstructed_dir_path`
arguments to the constructor of your CompressionExperiment, e.g.:

.. code-block:: python

    experiment = LossyExperiment(codecs=codecs, task_families=families, dataset=data,
                                 compressed_copy_dir_path="compressed/",
                                 reconstructed_dir_path="reconstructed/")
