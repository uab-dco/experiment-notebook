.. Dataset curation

.. include:: ./tag_definition.rst

Dataset curation and modification
=================================

Very often, datasets and test corpora need to be curated and/or modified before
conducting experimental analysis with them. Typical tasks include:

* cleaning and homogenization
* validation and filtering
* storage format change
* file renaming
* subset splitting

The `enb` library provides several tools to help do this in the |datasets| and |datasets| modules.

Structure and symbolic links in the `./datasets` folder
-------------------------------------------------------

By default, the `./datasets` directory is considered the base path for data samples.

You can copy any number of files into any (potentially multilevel) subdirectory structure.
A "corpus" column is automatically added to each data sample with the name of the folder containing it.

You can also use symbolic links, which are treated as regular files. This way:

- You can arrange data samples from multiple sources and still have a consistent corpus name.
- You can change the name of a symbolic link, and that name will be employed within the experiments.
- You can mix symbolic links and regular files as needed.

For instance, the following dataset folder setup (`->` indicates a symbolic link):

.. code-block:: text

    - datasets/
    - C1
      - A.txt -> /data/source1/A.txt
      - B.txt -> /home/shared/altsource/some_name.txt
    - C2
      - C.txt -> /home/shared/altsource/C.txt
      - D.txt -> /data/source2/D.txt
      - E.txt

- Would assign corpus `"C1"` to samples `A.txt` and `B.txt`, and `"C2"` to samples `B.txt` and `C.txt`, regardless of the physical folders where those samples are.
- The data in `/home/shared/altsource/some_name.txt` would be known as `datasets/C1/B.txt` to the experiment.
- File `datasets/E.txt` is not a symbolic link and is treated normally.



The |FileVersionTable| class
----------------------------

The |FileVersionTable| base class allows to transform an input folder into an output folder
in a simple way. You just need to:

1. Create a subclass of |FileVersionTable|,
2. Overwrite its `dataset_files_extension` attribute to filter out the file extensions
   that will be produced.
3. Redefine its :meth:`enb.datasets.FileVersionTable.version` method, which transforms a single
   input into and output, and
4. Instantiate your subclass (specify the input and output dirs). The files are versioned when the table is computed,
   e.g., when the plots declared on it are drawn at the end of the script.

The following toy example normalizes all text files in an input directory
converting them to lowercase and removing leading and trailing spaces from each line. Like all `enb` scripts, it
has four parts and it is *declared*: there is no call to `get_df()`.

.. literalinclude:: ../../enb/plugins/template_file_version_lowercase_example/file_version_example_lowercase.py
   :language: python
   :start-at: import enb

1. Dataset: the files to version
________________________________

.. literalinclude:: ../../enb/plugins/template_file_version_lowercase_example/file_version_example_lowercase.py
   :language: python
   :start-at: # 1. Dataset
   :end-before: # 2. Tasks

2. Tasks: none, one transformation
__________________________________

.. literalinclude:: ../../enb/plugins/template_file_version_lowercase_example/file_version_example_lowercase.py
   :language: python
   :start-at: # 2. Tasks
   :end-before: # 3. Experiment

3. Experiment: the versioning table
___________________________________

.. literalinclude:: ../../enb/plugins/template_file_version_lowercase_example/file_version_example_lowercase.py
   :language: python
   :start-at: # 3. Experiment
   :end-before: # 4. Plots

Steps 1 to 4 above are the subclass, its extension, its `version` method and its instantiation.

4. Plots: the versioned files
_____________________________

.. literalinclude:: ../../enb/plugins/template_file_version_lowercase_example/file_version_example_lowercase.py
   :language: python
   :start-at: # 4. Plots

Plotting a column of the table makes `enb` compute it, and that creates the versioned files. Any column of the
:class:`enb.datasets.FilePropertiesTable` (e.g., the size of each versioned file) can be plotted or used in a report.

This code is made available as a plugin named `file_version_example`
(see :doc:`image_compression_plugins` for more information about installing
and using plugins), i.e.,

.. code-block:: bash

    enb install file_version_example ./fve


.. note:: **Tip**: you can pass `check_generated_files=False` to the initializer of |FileVersionTable|
   so that :meth:`enb.datasets.FileVersionTable.version` is not required to produce a file with the
   output path passed as argument. This is particularly useful when

   * renaming files
   * filtering out invalid samples.

.. note:: The subdirectory structure of the input set is preserved by default in the output (versioned) directory.

Predefined classes
------------------

|enb| includes several predefined subclasses of |FileVersionTable| (autogenerated list):

.. include:: file_version_table.txt

If you create your own subclasses, don't hesitate to submit it to us (e.g., via a pull request in github).
