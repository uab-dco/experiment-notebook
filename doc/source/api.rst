.. include:: tag_definition.rst

API
===

API highlights
--------------

Quick API reference

* Tables (:mod:`enb.tables`)
    * |Table|: core class with automatic parallelization and persistence management.
    * :func:`enb.tables.Table.get_df`: method to produce a |DataFrame| with the table contents.
    * :func:`enb.tables.Table.load_saved_df`: load the stored results, or chosen rows and columns of them, without
      computing anything.
    * |column_function|, |ColumnProperties|, |redefines_column|: definition of columns.
    * See :doc:`basic_workflow` for extra information.

* Datasets (:mod:`enb.datasets`)
    * :class:`enb.datasets.Dataset`: the files of an experiment.
    * :class:`enb.datasets.FilePropertiesTable`: table of the properties of a set of files.
    * :class:`enb.datasets.ImagePropertiesTable`: table for image datasets, including relevant image properties.
    * :func:`enb.datasets.load_array_bsq`: load a raw image as a 3D numpy array indexed as [x,y,z]
    * :func:`enb.datasets.dump_array_bsq`: dump a 3D numpy array indexed as [x,y,z] as a BSQ raw image.
    * :mod:`enb.datasets.formats`: reading, writing and curation of PGM, PPM, PAM, PNG, JPG and FITS images.

* Experiments (:mod:`enb.experiments`): they apply a set of tasks to each of the elements of a dataset
    * |Experiment|: subclass of |Table|, base for experiment subclass definition.
      Run with :func:`enb.experiments.Experiment.get_df`
    * |ExperimentTask|: defines one task to be applied to each element of the dataset
    * |TaskFamily|: class to group a list of tasks under the same name.
    * See :doc:`experiments` for extra information on experiments.

* Compression (:mod:`enb.compression`): lossless and lossy compression experiments, codecs and wrappers.
    * |CompressionExperiment|
    * |LosslessCompressionExperiment|
    * |LossyCompressionExperiment|
    * :func:`enb.compression.tarlite_files` and :func:`enb.compression.untarlite_files`: a lightweight tar-like
      format (a concatenation of files).
    * See :doc:`image_compression` for extra information on image compression experiments.

* Analysis (:mod:`enb.analysis`): automatic analysis and plotting of the |DataFrame| instances obtained
  with :func:`enb.tables.Table.get_df` or its subclass implementations, e.g., in |Experiment|.
    * :class:`enb.analysis.Analysis` and the plot kinds (:class:`enb.analysis.Scatter`,
      :class:`enb.analysis.Line`, :class:`enb.analysis.JointTable`, ...).
    * |Analyzer|: subclasses implement different types of automatic analysis
        * |ScalarNumericAnalyzer| : for individual columns of numeric data
        * |TwoNumericAnalyzer| : for comparing pairs of columns with numeric data
        * |DictNumericAnalyzer| : for analyzing columns with cells containing dictionaries with numeric values
        * |ScalarNumeric2DAnalyzer| : for spatially analyzing numeric data whose x and y position is given in
          other columns
        * |ScalarNumeric3DAnalyzer| : for a numeric column that depends on two continuous numeric columns
          (3D surfaces and contour lines)
        * |ScalarNumericJointAnalyzer| : for splitting a data column into two categories, one giving multiple
          columns, the other givin multiple rows.
    * :func:`enb.analysis.render_plds_by_group`: the low-level renderer used by all |Analyzer| subclasses.
    * See :doc:`analyzing_data` for extra documentation on data analysis and plotting.

* Other
    * :mod:`enb.reports`: :func:`enb.build_report`.
    * :mod:`enb.plugins`: installation of plugins and templates.
    * :mod:`enb.parallel`: multiprocess parallelization with pathos (default) or ray.
    * :mod:`enb.tools`: timed program calls and helpers for plugins.
    * `enb.logger`: logging utilities.


Full API
--------

Full, automatically generated API is provided next.

.. toctree::
  api/modules
