.. Description of the paradigm and general structure of enb

.. include:: ./tag_definition.rst

Basic workflow: |Table|
========================

This page explains the most basic workflow with ``enb`` with a
`simple example <https://github.com/miguelinux314/experiment-notebook/tree/dev/enb/plugins/template_basic_workflow_example>`_.
In this example, |Table| is subclassed to gather some statistics about a text corpus.
You can look at the sources in that link, or install a self-contained version with::

   enb install basic-workflow bw


Then, classes from the :mod:`enb.analysis` module are used to summarize and plot the obtained results.
A diagram depicting these main stages is shown next. These stages are addressed
one by one in the remainder of this page.


.. figure:: img/general_structure.png
    :width: 100%
    :alt: Basic steps when using ``enb`` with an |Table| subclass.
    :align: center

    Basic steps when using ``enb`` with an |Table| subclass.


**1 - Data curation**
---------------------

The first step is to gather and curate your data samples.
For instance, if you work in image processing, each sample could be one
of your test images, if you work with genetic sequences, each file could
be one sequence, etc.

    .. note::
       It is best practice to separate data samples from
       test parameters, e.g., arguments to the algorithm(s) used to process
       each of your samples. A good way to define parameter sets is through
       the |Experiment| and |ExperimentTask| classes, covered later in the documentation.


In this basic example, each sample is the text source of a Wikipedia article. We have
the following files under the `./data/wiki/` folder:

.. code-block:: text

    a_turing.txt
    c_shannon.txt
    d_knuth.txt
    k_popper.txt
    m_curie.txt
    n_chomsky.txt
    r_franklin.txt
    s_beauvoir.txt
    scientific_method.txt


We tell |enb| that these are our input samples by declaring a dataset: the folder, and nothing else
(without cohorts, all the files below it are the samples; hidden files are skipped):

.. code-block:: python

    data = enb.Dataset("data/wiki")

A dataset can also split its files into named groups (*cohorts*), selected with ``data["name"]``, e.g.
``enb.Dataset("data", cohorts={"people": "wiki/[a-m]*.txt", "all_txt": "wiki/*.txt"})``. A cohort is defined by a
glob, by any iterable of globs or paths (a list, a generator, ...), or by a function that returns one, e.g.
``cohorts={"recent": lambda: read_catalog("recent.txt")}``.
With ``-q``, |enb| keeps only a few files of each cohort, and ``enb check`` verifies that no cohort is empty.
To run a stage on some of the cohorts only, name them on the command line, e.g. ``enb run 1 --cohort people``
(several, separated by commas; a dataset without that cohort is an error). A cohort chosen in the code,
``data["people"]``, is not affected.

The cohort column
_________________

A table built from a dataset with named cohorts (``Table(dataset=data)``, an experiment, a compression experiment) has an
extra column, ``cohort``, with the name of the cohort of each row's file. It is stored like any other column, so it can
be used right away to group, facet or filter the plots, without writing any code:

.. code-block:: python

    analysis = enb.Analysis(table)
    analysis.plot(enb.analysis.Boxplot("size_kb", group_by="cohort"))

Three rules are worth knowing:

- A table has **one row per file**. A file that belongs to several cohorts is not repeated: its ``cohort`` is the first
  cohort, in the order in which they were declared, that contains it (among those selected with ``--cohort``, if given).
  If you need the others, define your own column from ``data.cohort_of`` or the cohorts' ``files()``.
- The column is only added when the dataset was created with ``cohorts=``. A dataset without cohorts (a single
  implicit cohort) adds no column, and a column named ``cohort`` that your own table defines is kept as yours. If you
  pass one cohort (``dataset=data["people"]``), all the rows get its name. An experiment gets the column from the table
  of file properties (one value per file, not per task).
- The cohorts may be redefined later (another glob, a new or renamed cohort, a different order). The stored
  ``cohort`` values are checked against the current definition in every run: the cells that differ are computed again
  (and stored), and no other column is recomputed. A table stored before the dataset had cohorts gets the column the same way.

The settings of a run report themselves: ``print(enb.settings())`` shows the stage, the datasets with their cohorts and
number of files, the persistence folder and save period, the output folders, the computing limits and the run switches
(``--quick``, ``--force``, ``--render_only``, ``--cohort``); ``enb.settings().as_dict()`` gives the same as data. It shows the
paths as they are used: relative to the project when inside it, ``~/...`` when in the home folder outside it, and never
the user name, so it can be pasted into a report as it is::

    enb settings
      stage        s1_search.py
      project      .
      datasets     data: people 12, all_txt 40
      persistence  output/persistence (saved every 900 s)
      outputs      plots output/s1_search, analysis output/s1_search
      computing    CPUs all, memory limit 90%, cluster none
      run          quick off, force no, render only no, cohort all

The box at the start
____________________

With ``-v`` or more, |enb| shows a box at the start of the stage (at the top of the screen in a terminal; once, before
the first table, in a log): the project, the checklist of the stages with the first line of the docstring of each, and, if
some are not the default, the options of the run (``--cohort``, ``--quick``, ``--force``, ``--render_only``)::

    ╭─ enb @ /home/me/project ─────────────────────────────────────────────────────╮
    │ options    quick 1                                                           │
    │                                                                              │
    │ Stages                                                                       │
    │ ☐ 0  ☐ 1  experiment                                                         │
    │ Measure each file of the dataset and plot the results (replace what is       │
    │ measured with your own columns).                                             │
    ╰──────────────────────────────────────────────────────────────────────────────╯

The rest of what ``print(enb.settings())`` shows is in the places where it matters: the dataset (its cohorts and number of
samples) in the box of the table that uses it, and the limits of the CPUs and of the memory in the line of each machine.
With a ray cluster every machine, the head and the nodes, has its line (see :doc:`cluster_setup`). The messages about
starting ray are in the debug log.

Every table, including a plain |Table|, stores its rows automatically in ``output/persistence/<ClassName>.parquet``, so a
rerun only computes what is missing. Pass ``persist=False`` to a table that must not be stored. Tables with the
same class name share a folder: give different tables different class names.

If you add a column to a table, it is computed for the stored rows the next time (nothing else is). If you remove
a column from the definition, its stored values are dropped the next time rows are stored; run with
``--keep_removed_columns`` (or ``keep_removed_columns = True`` in an ``enb.ini``) to keep them: the rows stored later
leave them empty, and the rows that were already stored keep their values.

For now our test dataset is all set!

**2 - Simple column definition**
--------------------------------

The second step consists in defining the column functions(s) that produce the desired results.
With |enb| you decide what columns (fields) are computed for each input. Results for each input
are then automatically stored in a different row per input.

The easiest way is to define a custom column is to inherit from |Table| and
define a `def column_XYZ(self, sample, row)` method, where XYZ is the name of your
column. That method should process the input `sample` (in this example, the path to a `.txt` file)
and return the value of XYZ for that input.

For instance,

.. code-block:: python

       class WikiTable(enb.Table):
           def column_line_count(self, sample, row):
               """Computes the number of lines in the input .txt file.
               """
               with open(sample, "r") as input_file:
                   return sum(1 for line in input_file)

creates a `WikiTable` class that contains a `line_count` column. This is all we need for now.

**3 - Retrieving a results table**
----------------------------------

At this point we are ready to retrieve our table of results. We give the dataset to our |Table| subclass
and call its `get_df` method:

.. code-block:: python

    table = WikiTable(dataset=data)
    result_df = table.get_df()

Here, `result_df` is a |DataFrame| instance with one row per file in the dataset.
You can use it directly as the full-fledged |pandas| dataframe it is. For instance, you can access and print the
`line_count` column as follows:

.. code-block:: python

    print(result_df[["index", "line_count"]])

Which should produce something similar to the following:

.. code-block:: text

                                                index  line_count
    data/wiki/a_turing.txt     data/wiki/a_turing.txt         430
    data/wiki/c_shannon.txt   data/wiki/c_shannon.txt         343
    data/wiki/d_knuth.txt       data/wiki/d_knuth.txt         373
    ...

.. _sec_row_keys:

How rows are identified
~~~~~~~~~~~~~~~~~~~~~~~

Each row is identified by the values of its key fields, the columns named by the ``index`` argument of the table
(one field called ``index`` by default). `get_df` returns a dataframe indexed by those values themselves, so
``result_df.loc["data/wiki/m_curie.txt"]`` is the row of that file. With several key fields, e.g.
``Table(index=["image", "quality"])``, the index is a ``MultiIndex`` (``df.loc[("a.raw", 3)]`` is one row and
``df.loc["a.raw"]`` all the rows of that image). Its levels have no names, so that the key fields, which are also
columns, can be used in ``groupby`` and ``merge`` without ambiguity. In the column functions of such a table,
``sample`` is the tuple of the key values with one attribute per field: ``image, quality = sample`` or
``sample.image``.

A key field that holds file paths is a **path field**: its values are made relative to the project root, whether
or not the file exists, so that ``data/x.txt``, ``./data/x.txt`` and the absolute path are the same row. Relative
paths are always taken as relative to the project root. Tables created with ``dataset=``, file tables
(:class:`enb.datasets.FilePropertiesTable`) and the file field of experiments are path fields already. Declare it for other tables
that you give paths with ``get_df(target_indices=...)``:

.. code-block:: python

    class MyTable(enb.Table):
        path_fields = True  # the (first) key field; or a name or a list of names, e.g. ["image"]

    # or when creating it
    table = enb.Table(index=["image", "quality"], path_fields="image")

The values of any other field are never rewritten.

To read results that are already stored, without computing anything, use
:func:`enb.tables.Table.load_saved_df`. For large tables, ``keys=`` and ``columns=`` load only those rows and columns:

.. code-block:: python

    df = table.load_saved_df(keys=["data/wiki/m_curie.txt"], columns=["line_count"])

After a row has failed, :func:`enb.report_table` shows nothing, like plots and summaries.

To show a few results of your own in a box like the other ones, use :func:`enb.report_table` with a title and one
dictionary per row. It is shown from ``-v``, like the progress box:

.. code-block:: python

    summary = df.groupby("cohort")["line_count"].mean()
    enb.report_table("Lines per file", [dict(cohort=name, lines=round(value, 1)) for name, value in summary.items()])

::

    ╭─ Lines per file ─────────────────────────────────────────────────╮
    │ cohort   lines                                                   │
    │ people    81.5                                                   │
    │ all_txt   64.2                                                   │
    ╰──────────────────────────────────────────────────────────────────╯

The columns are all the keys of the rows. Values are written with ``str()``, so round or format them first.

.. note::
    Calling `get_df()` yourself is optional. If the script only declares an :class:`enb.Analysis` of the table
    (next section), |enb| computes the table when the plots are drawn. Calling `get_df()` with its default
    arguments, as above, is also fine: |enb| remembers that result and does not compute it again.
    Passing an explicit list, ``get_df(target_indices=[...])``, is still possible for a hand-picked subset; those
    results are not reused by the analysis.


**4 - Data analysis and plotting**
----------------------------------

You declare what you want to see, and |enb| draws it when the script ends (or earlier, if you call
:func:`enb.run_stage`):

.. code-block:: python

    analysis = enb.Analysis(table)
    analysis.plot(enb.analysis.Histogram("line_count"))

By default, a histogram shows the distribution of the values of the column, in addition to the average and
+/- 1 standard deviation error bars. All the figures declared in one analysis are drawn in one parallel batch,
as PDF and PNG files in the ``output/<script name>/`` folder, with the tables behind them next to them (the same base name).

.. note::
    * The :doc:`analyzing_data` page provides detailed information on how to analyze and plot
      different types of data with |enb|, using the |analysis| module (the plot declarations of this page are
      shortcuts to those analyzers).
    * An analysis can also be given a |DataFrame| directly, e.g. one read from a CSV file produced by another tool:
      ``enb.Analysis(df=my_df)``.
    * A table can own its inputs, files or not, and then be analyzed directly:
      ``enb.Analysis(MyTable(dataset=range(2, 100)))``. ``enb.Analysis(table)`` also works right after
      ``table.get_df(target_indices=...)``.
    * Prefer pandas, numpy or matplotlib for something |enb| does not draw? ``result_df`` is a plain dataframe;
      you can also export it to CSV (``enb csv``) and use R, SPSS or any other tool.

Plots can group the rows by the value of a column. If the ``status`` column is defined in the ``WikiTable`` class
as shown in the full script below, then

.. code-block:: python

    analysis.plot(enb.analysis.Histogram("word_count", group_by="status", show_global=False))

draws one histogram per status. Other plots are declared in the same way (``enb.analysis.Scatter("line_count",
"word_count")``, ``enb.analysis.Boxplot``, ``enb.analysis.MeanBars``, ``enb.analysis.Line``, ``enb.analysis.Colormap``, ``enb.analysis.JointTable``), and accept
``baseline=`` (compare every group against one of them) and ``where=`` (a pandas query that selects the rows).

Changing the dataframe before plotting is done with a named transformation, which is selected by name, so that
plots are still declared with a single line each:

.. code-block:: python

    analysis.transform("long_articles", lambda df: df[df.line_count > 400])
    analysis.plot(enb.analysis.Histogram("word_count"), transform="long_articles")

A sample plot produced by this `full script <https://raw.githubusercontent.com/miguelinux314/experiment-notebook/master/enb/plugins/template_basic_workflow_example/basic_workflow.py>`_ is shown next.

.. figure:: _static/basic_workflow/ScalarNumericAnalyzer_word_count_groupby-status_histogram.png
    :width: 100%

.. note::
    **What this declarative style does not cover (yet).** (1) ``Analysis`` plots one table; to compare tables
    from different experiments, build one dataframe (e.g. with ``pandas.concat``) and give it with ``df=``.
    (2) Options of the analyzers that have no counterpart in the plot declarations are passed on as they are, without being checked beforehand. (3) Only the plots declared with ``enb.<Plot>`` are covered; anything else (the
    ``enb.analysis`` analyzers used directly, custom ones) keeps working exactly as before.


**5 - Adding more columns**
---------------------------

So far, our `WikiTable` class has defined a single column of information, that is computed
for each input index. Each input index is then stored in its own row.
You can extend your |Table| subclasses with as many columns as needed.
To do so you can inherit from other |Table| classes, and/or define new columns.

To **inherit** all columns defined in, e.g., `WikiTable`, regular python
inheritance is sufficent. For instance, the following class `NewWikiTable`
automatically contains all columns defined for `WikiTable`:

  .. code-block:: python

     class NewWikiTable(WikiTable):
        def column_new_data(self, sample, row):
            # ...


To **define custom columns** for your class, you can add `column_*` methods
to your |Table| subclass as in Section 2, or you can use the @enb.tables.column_function decorator
as in the following example:

  .. code-block:: python

    class WikiTable(enb.Table):
        # Methods that start with column_ are automatically recognized as such.
        # They just need to return the intended value.
        def column_line_count(self, file_path, row):
            with open(file_path, "r") as input_file:
                return sum(1 for line in input_file)

        # More information about a column can be provided
        # Several column names and/or enb.tables.ColumnProperties instances
        # can also be passed as *args to the decorator to define multiple columns
        @enb.tables.column_function(
            enb.tables.ColumnProperties(name="word_count", label="Word count", plot_min=0),
            "status")
        def set_word_count(self, file_path, row):
            with open(file_path, "r") as input_file:
                contents = input_file.read()
                row["word_count"] = len(contents.split())
                row["status"] = "dead" if "death_place" in contents.lower() else "alive"


The @enb.tables.column_function decorator is the most general way of defining new
columns. In general, to employ it:

  * Define a method ``f`` with interface ``f(self, file_path, row)``. The ``file_path``
    argument is the path to one test sample (e.g., ``./data/wiki/s_beauvoir.txt``.
    The ``row`` argument is a dict-like instance, into which the desired result (for this input sample)
    is to be stored.

  * Decorate the method with ``@enb.tables.column_function(column_name)``, where
    ``column_name`` is a unique name that identifies the result produced by the method.

  * It is not recommended to decorate functions with name starting with `column_`.

  * Methods decorated with  @enb.tables.column_function should not return the computed
    value, but instead assign it to its `row` argument, i.e., they should update
    the current row directly.


  .. note::

    * The ``enb.tables.column_function`` decorator accepts ``enb.tables.ColumnProperties``
      instances. These column properties describe not only the unique name for the data
      column, but also other information useful for reporting the obtained results.

    * The `_column_name` global is defined whenever a ``column_function``-decorated method
      is called, containing the unique column name being computed. The use of this global
      is totally optional, but enables less error-prone column renaming.

    * By default, a NaN cell is considered missing, and it is computed again in every `get_df` call.
      If NaN is a legitimate result of a numeric column (e.g., a ratio that is undefined for some
      inputs), declare it with ``enb.tables.ColumnProperties("ratio", nan_is_valid=True)``:
      NaN values are then computed once, stored as NaN, and not computed again. They are written as
      ``nan`` when the table is exported to CSV, and read back as NaN (an empty CSV cell is still a missing value).

.. _sec_column_types:

The type of a column
~~~~~~~~~~~~~~~~~~~~

All the values of a column have one type (``int`` and ``float`` together are one type: numbers). A row with a value of
another type is a **failed row**, like one whose column function raises: it is not stored, a later run computes it
again, the other rows are computed and stored, no plots nor summaries are made, the tables that take their input from
this one are not computed, and the script ends listing the failed rows (with the column, the expected type and the
value found) with a failing status.

The expected type of a column is, in this order (it does not depend on which row is computed first):

1. What its properties declare: ``object_class``, ``has_dict_values`` (a dictionary), ``has_iterable_values`` (a list,
   tuple or set) or ``nan_is_valid`` (a number).
2. The type of the values that are stored already. With ``-f`` (``overwrite``) this does not apply when all the stored
   rows are computed again.
3. The most common type among the computed rows; in a tie, that of the first of those rows, in the order of the
   table. If the rows are computed in several chunks (see ``save_period``), the first chunk that has values decides
   it, and the later chunks follow. So that rows are saved while the others are computed, a type is decided as soon
   as most of the finished rows with a value in the column have it, once there are 8 of them.

So, if you change the type that a column returns, compute all its rows again with ``-f``. A column stored as text
(e.g., one that was a number) stays stored as text: delete the stored table to start it anew. A column that cannot be
stored for any row (e.g., every row returns a numpy array) is an error that stops the script, as it is not the fault
of one row.

|

Putting everything together, here's the `full source code <https://raw.githubusercontent.com/miguelinux314/experiment-notebook/master/enb/plugins/template_basic_workflow_example/basic_workflow.py>`_
of this basic workflow example:

.. code-block:: python

    import enb


    class WikiTable(enb.Table):
        # Methods that start with column_ are automatically recognized as such.
        # They just need to return the intended value.
        def column_line_count(self, file_path, row):
            with open(file_path, encoding="utf-8", mode="r") as input_file:
                return sum(1 for line in input_file)

        # More information about a column can be provided
        # Several column names and/or enb.tables.ColumnProperties instances
        # can also be passed as *args to the decorator to define multiple columns
        @enb.tables.column_function(
            enb.tables.ColumnProperties(name="word_count", label="Word count", plot_min=0),
            "status")
        def set_word_count(self, file_path, row):
            with open(file_path, mode="r", encoding="utf-8") as input_file:
                contents = input_file.read()
                row["word_count"] = len(contents.split())
                row["status"] = "dead" if "death_place" in contents.lower() else "alive"


    # Step 1: the samples (all the files below the folder)
    data = enb.Dataset("data/wiki")

    # Step 2: the table, computed for those samples
    table = WikiTable(dataset=data)
    result_df = table.get_df()

    # Show part of the returned table for the documentation.
    print(result_df[["index", "line_count"]])

    # Step 3: the plots (enb draws them when the script ends)
    analysis = enb.Analysis(table)
    analysis.plot(enb.analysis.Histogram("line_count"))
    analysis.plot(enb.analysis.Histogram("word_count", group_by="status", show_global=False))
    analysis.plot(enb.analysis.Scatter("line_count", "word_count"))

