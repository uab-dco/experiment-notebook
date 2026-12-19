.. Analyzing data (with enb.analysis)

.. include:: ./tag_definition.rst

Result analysis and plotting with |enb|
=======================================

The :mod:`enb.analysis` module provides several classes to help you analyze and
visualize your results. These classes accept |DataFrame| instances, which can
be produced by your `enb`-based scripts or imported via :meth:`pandas.read_csv`.

These classes produce:

* Plots in PDF and PNG format
* Summary tables in CSV and `.tex` format

The analysis and plotting tools are presented in the following sections, each describing
a general use case.

.. note::
    If you have |enb| already installed, you can download all the test data and example code into the `ag` folder as with

    .. code-block:: bash

        enb install analysis-gallery ag


One numeric column
------------------

In this scenario, we want to analyze a column of scalar values, typically integers and/or floats.
Here we will be using the Iris dataset, which we can load with:

.. code-block:: python

    import pandas as pd

    iris_df = pd.read_csv("./input_csv/iris_dataset.csv")

This particular dataframe has the `sepal_length`, `sepal_width`, `petal_length`, `petal_width` and `class` columns defined.
We can analyze the general petal and sepal dimensions using the **`get_df`** method of |ScalarNumericAnalyzer|

.. code-block:: python

    import enb

    analyzer = enb.analysis.ScalarNumericAnalyzer()
    analysis_df = analyzer.get_df(
        full_df=iris_df, target_columns=["sepal_length", "sepal_width",
                                         "petal_length", "petal_width"])

.. note::
    The target columns are selected with the **target_columns** parameter, which must be a list of
    column names present in the dataframe being analyzed.

The following render modes are available for the ScalarNumericAnalyzer (they are all rendered by default):

.. program-output:: python -c 'import enb; print("- " + "\n- ".join(enb.analysis.ScalarNumericAnalyzer.valid_render_modes))' | sed 's/\x1b\[[0-9;]*m//g'
    :shell:

Plots
_____
The `histogram` mode  renders a basic plot with information about the distribution, the average, and the standard deviation of the samples,
as shown in the next figure. The returned `analysis_df` dataframe contains the exact values for the mean, standard deviations,
etc., for each target column.

.. figure:: _static/analysis_gallery/ScalarNumericAnalyzer_sepal_width_groupby-None_histogram.png

The `hbar` and `boxplot` modes are most useful when
grouping -- examples are provided below in the first section about grouping below.


.. _sec_one_numeric_summary:

Summary tables
______________

When the `get_df` method of |ScalarNumericAnalyzer| is invoked,
it automatically produces summary tables at `enb.config.options.analysis_dir`.
More specifically,

* A `CSV file <_static/analysis_gallery/ScalarNumericAnalyzer-columns_sepal_length__sepal_width__petal_length__petal_width-hbar__histogram__boxplot-groupby__class.csv>`_
  with data statistics for each target column (and each group, if grouping is used):

    - arithmetic mean
    - minimum and maximum
    - standard deviation
    - median
    - number of samples


* A `.tex file <_static/analysis_gallery/ScalarNumericAnalyzer-columns_sepal_length__sepal_width__petal_length__petal_width-hbar__histogram__boxplot-groupby__class.tex>`_ with a table containing the mean values of the target columns.

Note that grouping (described in :ref:`sec_grouping`) is employed in these examples to make it a bit clearer.

Plotting many figures at once
-----------------------------

Every analyzer can also plan its requests and render all of them in a single batch, which is much faster
than calling `get_df` once per figure because the figures are drawn in parallel by the worker processes:

.. code-block:: python

    scalar_analyzer = enb.analysis.ScalarNumericAnalyzer()
    two_analyzer = enb.analysis.TwoNumericAnalyzer()
    for column in ["sepal_length", "petal_length"]:
        scalar_analyzer.plan(full_df=df, target_columns=[column], group_by="class")
    two_analyzer.plan(full_df=df, target_columns=[("sepal_width", "petal_width")], group_by="class")

    # Nothing has been computed or drawn yet. This renders everything planned in both analyzers
    enb.analysis.render_all([scalar_analyzer, two_analyzer])

* `plan` takes the same arguments as `get_df` and returns a request object. It does not compute or draw anything.
* `render()` processes all the requests planned in one analyzer, and `enb.analysis.render_all([...])` those of
  several analyzers in one batch. Both return the summary dataframes.
* `get_df` is unchanged (same parameters, same result): it is `plan` followed by the rendering of that request.
* Rendering options (figure size, axis limits, styles, legend, output formats, png dpi...) can be passed as keywords
  or all at once with `plot_config=enb.analysis.PlotConfig(...)`. `PlotConfig` holds only how figures are drawn;
  what is analyzed (columns, grouping, reference group, render modes) stays in the arguments of `plan`.
  By default, a pdf and a 300 dpi png are written, and pdf files carry no creation date, so that they are identical
  across runs (`deterministic_output=False` restores the date).
* Extra elements for engineering-style plots are also keywords of `plan`/`get_df`: `extra_plds=[...]` takes
  :class:`enb.analysis.VerticalLine` and :class:`enb.analysis.HorizontalLine` (one line, or many of one style at a list
  of positions; give one instance per style) and :class:`enb.analysis.AxisTicks` (short marks on a side of the plot, e.g., on
  the bottom axis line). Fixed limits (`x_min`, `x_max`, `y_min`, `y_max`), tick positions and labels
  (`x_tick_list`, `x_tick_label_list`, `y_tick_list`, `y_tick_label_list`), `legend_position`, `plot_title` (`""` for
  none), `color_by_group_name` and `y_labels_by_group_name` are keywords too. In |DictNumericAnalyzer|, lines
  without markers are selected with the attribute `main_marker = "None"` (`main_line_width` sets their width).
* Analyzer attributes are read when the request is rendered, so set them before calling `render()`.
* An analyzer destroyed with planned requests that were never rendered logs a warning.
* If one figure fails, the others are still drawn and a `PlotBatchError` is raised at the end.
* `serial_summary` selects where requests are reduced: `True` in the main process, `False` in the workers,
  and `None` (default) automatically (tiny work stays in the main process). Workers do not receive a copy of the
  dataframe with every task: it is shared once (`enb.parallel.share`, an Arrow file that workers memory-map, or the
  ray object store), and each worker reads only the columns it needs. Analyzers whose custom summaries read columns
  other than the target and grouping ones need `share_all_columns = True` to run in the workers.

Two numeric columns
-------------------

In this scenario, we want to compare two numeric columns, e.g., `sepal_width` and `petal_width`.
To do so, we need to use the |TwoNumericAnalyzer| class instead of the |ScalarNumericAnalyzer|
we employed in the previous examples.

These two, and all subclasses of |Analyzer| share a similar interface rotating around the `get_df`
method that analyzes and plots

.. code-block:: python

    two_numeric_analyzer = enb.analysis.TwoNumericAnalyzer()
    analysis_df = two_numeric_analyzer.get_df(
        full_df=iris_df, target_columns=[("sepal_width", "petal_length")],
        output_plot_dir=os.path.join(options.plot_dir, "scalar_numeric"),
    )

.. note::

    When using |TwoNumericAnalyzer|, the **target_columns** parameter must be a list of tuples, each
    containing two column names, e.g.: `("columnA", "columnB")`.

Plots
_____

In addition to the `analysis_df` dataframe with numeric results, this will produce a scatter plot like the following,
which also shows +/- 1 horizontal and vertical standard deviations.

.. figure:: _static/analysis_gallery/TwoNumericAnalyzer_sepal_width__petal_length_groupby-None_scatter.png

The previous figure shows an example of the `scatter` plot mode.
The following render modes are available for the TwoNumericAnalyzer (they are all rendered by default):

.. program-output:: python -c 'import enb; print("- " + "\n- ".join(enb.analysis.TwoNumericAnalyzer.valid_render_modes))' | sed 's/\x1b\[[0-9;]*m//g'
    :shell:

Note that, for the `scatter` plot mode, it is possible to display linear regression of the data.
For instance, the following code

.. code-block:: python

    two_numeric_analyzer = enb.analysis.TwoNumericAnalyzer()
    two_numeric_analyzer.show_x_std = False
    two_numeric_analyzer.show_y_std = False
    two_numeric_analyzer.show_linear_regression = True
    analysis_df = two_numeric_analyzer.get_df(
        full_df=iris_df, target_columns=[("sepal_width", "petal_length")],
        output_plot_dir=os.path.join(options.plot_dir, "styles", style, "two_numeric", "withregression"),
        group_by="class",
        style_list=[style])

will produce a figure like the following:

.. figure:: _static/analysis_gallery/TwoNumericAnalyzer-columns_sepal_width__petal_length-scatter-groupby__class_withregression.png

Additional examples are provided below in :ref:`sec_grouping`, where some of these modes are most useful.

Summary tables
______________

When the `get_df` method of |TwoNumericAnalyzer| is invoked,
it automatically produces summary tables at `enb.config.options.analysis_dir`.
More specifically,

* A `CSV file <_static/analysis_gallery/TwoNumericAnalyzer-columns_sepal_width__vs__petal_length-scatter.csv>`_
  with

    - All statistics described above in the :ref:`sec_one_numeric_summary` section for each target column.
    - For each pair of columns:
        * Pearson's correlation coefficient and its p-value
        * Spearman's correlation coefficient and its p-value
        * The linear regression slope and intercept values

* A `.tex file <_static/analysis_gallery/TwoNumericAnalyzer-columns_sepal_width__vs__petal_length-scatter.tex>`_ with a table containing the mean values of the target columns.


Columns with dictionaries
-------------------------

The |enb| library allows storing dictionaries with scalar entries. In scripts, ``enb.analysis.Line("column")`` and the
other plots of :ref:`sec_plot_inputs` take them. For columns with numeric values (integer or float), the
|DictNumericAnalyzer| class can also be used directly.

In the following example, the dataset
contains a column `mode_count` where keys are the set of possible modes and the values are the number of times
each mode has been employed. We can import the dataset with the following lines

.. code-block:: python

    import pandas as pd

    hevc_df = pd.read_csv("./input_csv/hevc_frame_prediction.csv")
    ## These two lines are automatically applied
    ## by get_df of the appropriate experiment - they can be safely ignored
    hevc_df["mode_count"] = hevc_df["mode_count"].apply(
        ast.literal_eval)
    hevc_df["block_size"] = hevc_df["param_dict"].apply(
        lambda d: f"Block size {ast.literal_eval(d)['block_size']:02d}")

.. note::

    The two last lines transform the string representation of a dict stored in the `.csv` file into
    actual python dictionaries.

    When using a dataframe returned by `get_df` of |enb|, column values contain the actual dictionaries
    without needing to apply `ast` directly.

.. warning::

    If you obtained the dataframe being analyzed outside |enb|, you need to create a dictionary
    with |ColumnProperties| entries for each dictionary with something like this

    .. code-block:: python

        column_to_properties = dict(mode_count=enb.tables.ColumnProperties(
            name="mode_count",
            label="Mode index to selection count",
            has_dict_values=True))

    If you obtained it from within |enb|, your |Table| or |Experiment| instances contain respectively
    the `column_to_properties` and `joined_column_to_properties` properties that can be used
    instead of the previous code. In this case, make sure that the `has_dict_values` is set to True in
    the corresponding column definition.


Now, we instantiate |DictNumericAnalyzer| and run its `get_df` method. The following code computes the average
count per mode for each of the selected groups (given in the `block_size` column)

.. code-block:: python

    import enb

    # Create the analyzer and plot results
    numeric_dict_analyzer = enb.analysis.DictNumericAnalyzer()
    analysis_df = numeric_dict_analyzer.get_df(
        full_df=hevc_df,
        target_columns=["mode_count"],
        group_by="block_size",
        column_to_properties=column_to_properties,
        group_name_order=sorted(hevc_df["block_size"].unique()),

        # Rendering options
        x_tick_label_angle=90,
        fig_width=7.5,
        fig_height=5,
        secondary_alpha=0,
        global_y_label_pos=-0.1)

.. note::

    Some additional rendering options are included here to improve presentation.
    Rendering options are discussed in a later section.

Plotting
________

The resulting figure is shown below

.. figure:: _static/analysis_gallery/DictNumericAnalyzer_mode_count_groupby-block_size_line.png

.. _grouping_by_value:

Summary tables
______________

The |DictNumericAnalyzer| class produces `CSV files <_static/analysis_gallery/DictNumericAnalyzer-columns_mode_count-line-groupby__block_size.csv>`_ with several statistics
(mean, min, max, median, standard deviation) for each key of each target column.

.. _scalar_numeric_2d_analyzer:

Analysis of numeric data in an x-y (2D) space
---------------------------------------------

The |ScalarNumeric2DAnalyzer| class allows to plot data arranged arbitrarily in the x-y plane.
It is useful to create heatmap figures.

.. note:: The |ScalarNumeric2DAnalyzer| class **cannot** handle categorical (e.g., string) x or y columns.
   In that scenario, you can consider the |ScalarNumericJointAnalyzer| class in :ref:`sec_joint_analysis`.


You will need:
    - a column with scalar numerical data (integers or float entries), e.g., `column_data`
    - two more columns with scalar numerical data
      specifying the `x` and `y` coordinates of each datapoint, e.g., `column_x` and `column_y`.

You can then invoke the `get_df` method like any other |Analyzer| subclass, with the `target_columns` argument
being a list of 3-element tuples.

In the following example of the 'colormap' render mode,
the `value` column contains the data of interest, while `x` and `y` contain the spatial
information.

.. code-block:: python

    import os
    import pandas as pd
    import enb

    # Read data from CSV - could be obtained from a Table instance
    df_2d = pd.read_csv(os.path.join("input_csv", "2d_data_example.csv"))

    # Perform analysis
    sn2da = enb.analysis.ScalarNumeric2DAnalyzer()
    sn2da.bin_count = 10
    sn2da.get_df(full_df=df_2d,
                 target_columns=[("x", "y", "value")],
                 column_to_properties={
                                "value": enb.tables.ColumnProperties("value", label="Result of $f(x,y)$"),
                                "x": enb.tables.ColumnProperties("x", label="Offset in the $x$ axis"),
                                "y": enb.tables.ColumnProperties("y", label="Offset in the $y$ axis")})


Plots
_____

The resulting figure is shown next:

.. figure:: _static/analysis_gallery/ScalarNumeric2DAnalyzer-columns_x__y__fx-colormap.png

.. note:: You can configure the employed colormap by modifying your |ScalarNumeric2DAnalyzer| instance attributes,
    e.g., you can set `color_map` to any color map name accepted by matplotlib, e.g.,

    .. code-block:: python

        sn2da = enb.analysis.ScalarNumeric2DAnalyzer()
        sn2da.color_map = "Oranges"


    See https://matplotlib.org/stable/gallery/color/colormap_reference.html for more information about available
    colormaps.

Summary tables
______________

The |ScalarNumeric2DAnalyzer| class produces:

* `CSV files <_static/analysis_gallery/ScalarNumeric2DAnalyzer-columns_x__vs__y__vs__value-colormap-groupby__class.csv>`_
  with the same statistics as those of |ScalarNumericAnalyzer|
  (see :ref:`sec_one_numeric_summary`: min, max, mean, median, standard deviation) for each selected
  `x`, `y` and `value` column.

* `.tex files <_static/analysis_gallery/ScalarNumeric2DAnalyzer-columns_x__vs__y__vs__value-colormap-groupby__class.tex>`_ with the average of each selected `x`, `y` and `value` column.

.. _sec_joint_analysis:

Joint numeric analysis (double categorical grouping)
----------------------------------------------------

With |ScalarNumericJointAnalyzer|, it is possible to analyze scalar numeric data
jointly splitting it by two different groupings. This results in a table where the
columns correspond to one of the categories/groupings (e.g., corpus name)
and the rows to the other category/grouping (e.g., task label).
Cells correspond to the averages for the data column.

You will need:
    - A column with scalar numerical data (integers or float entries), e.g., `column_data`
    - Two more columns with categorical (e.g., string) data
      specifying the grouping along the x axis and the y axis, e.g., `column_x` and `column_y`.

.. note:: The |ScalarNumericJointAnalyzer| supports any type for the x and y columns as long
  as `str` can be applied to them. If you want to use numeric data for both x and y,
  where `(x,y)` conveys some spatial location notion, consider |ScalarNumeric2DAnalyzer|
  in :ref:`scalar_numeric_2d_analyzer`.

In the following example of the 'table' render mode,
the `Price` column contains the data of interest, while `Color` and `Origin` contain the categorical
data for joint analysis.

.. code-block:: python

    import os
    import pandas as pd
    import enb

    df_joint = pd.read_csv(os.path.join("input_csv", "continent_data_example.csv"))

    snja = enb.analysis.ScalarNumericJointAnalyzer()
    snja.get_df(full_df=df_joint,
                target_columns=[("Color", "Origin", "Price")])

The same table is declared in one line with the declarative interface (:class:`enb.analysis.JointTable`; see
:doc:`walkthrough`), which accepts the same options. Here only some categories are shown, in the order given,
the "All" row is hidden, the "All" column is shown, and the lowest value of each column is highlighted:

.. code-block:: python

    import pandas as pd
    import enb

    analysis = enb.Analysis(df=pd.read_csv("input_csv/continent_data_example.csv"))
    analysis.plot(enb.analysis.JointTable("Color", "Origin", "Price",
                                          x_header_list=["Green", "Blue"],
                                          y_header_list=["Europe", "America", "Africa"],
                                          show_global_row=False, show_global_column=True,
                                          highlight_best_row="low"))

A combination of categories without any data (for instance, ``Africa`` in a table that only shows ``Green`` and
``Blue``) is shown as an empty cell.

Plots
_____

The resulting plot, corresponding to the average value of the data column, is shown in the following figure:

.. figure:: _static/analysis_gallery/ScalarNumericJointAnalyzer-columns_Color__Origin__Price-table.png

.. note:: You can pass `fig_height`, `fig_width` or both to the `get_df` method of |ScalarNumericJointAnalyzer|
   to control the size of the displayed table.

Summary tables
______________

The |ScalarNumericJointAnalyzer| produces custom
`CSV <_static/analysis_gallery/ScalarNumericJointAnalyzer-columns_Color__vs__Origin__vs__Price-table.csv>`_
and
`CSV file <_static/analysis_gallery/ScalarNumericJointAnalyzer-columns_Color__vs__Origin__vs__Price-table.csv>`_
files corresponding to the above table.

These files contain tables for several statistics: average, min, max, standard deviation, median and count.
All these correspond to the *finite* data found for each x-category and y-category combination.

An example of LaTeX output is shown below

.. code-block:: latex

    % Column selection: 'Color' 'Origin' 'Price'
    % Statistic: avg
    \begin{tabular}{lccc}
    \toprule
                     & \textbf{Blue} & \textbf{Green} & \textbf{Red} \\
    \midrule
    \textbf{Africa}  & 1081.500 & 569.000  & 966.750  \\
    \textbf{America} & 924.000  & 325.000  & 1014.000 \\
    \textbf{Asia}    & 675.333  & 738.000  & 1044.500 \\
    \textbf{Europe}  & 498.000  & 767.500  & 723.200  \\
    \textbf{Oceania} & 660.600  & 990.667  & 1150.667 \\
    \midrule
    \textbf{All}     & 738.286  & 744.600  & 948.889  \\
    \bottomrule
    \end{tabular}


The corresponding CSV file is as follows:

.. code-block::

    # Column selection: 'Color' 'Origin' 'Price'
    ## Statistic: avg
    ### Group: 'All'
    ,Blue,Green,Red
    Africa,1081.500,569.000,966.750
    America,924.000,325.000,1014.000
    Asia,675.333,738.000,1044.500
    Europe,498.000,767.500,723.200
    Oceania,660.600,990.667,1150.667
    All,738.286,744.600,948.889

Output configuration
____________________

* You can select the order of column headers and/or row headers by passing `x_header_list`, `y_header_list`, or both
  to :meth:`enb.analysis.ScalarNumericJointAnalyzer.get_df`. When one is present, it must be a non-empty list
  containing strings that match exactly one or more of the existing row or column headers
  (e.g., one or more of `["Blue", "Green", "Red"]` when specifying `x_header_list` in the previous example.

* You can also enable/disable the global "All" row by adding `show_global_row=True`/`show_global_row=False`
  to the `get_df` call of your |ScalarNumericJointAnalyzer| instance. The "All" row contains the average of
  all samples in all other rows. Similarly, the "All" column contains the average of all samples in all other columns.
  Note that, if different rows/columns are computed using different numbers of elements, the "All" column/row will
  not necesssarily be identical to the average of row/column averages. Also note that, if `x_header_list` and/or
  `y_header_list` is employed, the "All" row/column is computed using only the samples of those selected rows/columns.

* You can pass the `highlight_best_row` and/or the `highlight_best_column` arguments to `get_df`. If you do,
  their value should be `"high"`, `"low"` to highlight the highest and lowest value in each row and/or column,
  respectively.

* As explained later in :ref:`making_baseline_comparisons`, you can select a column or a row as reference,
  by passing the `reference_group` parameter to
  :meth:`enb.analysis.ScalarNumericJointAnalyzer.get_df`. You can control whether the reference group is
  shown or not by modifying the `show_reference_group` of your |ScalarNumericJointAnalyzer| instance.

The following example uses all these features (except for `reference_group`), which can be independently selected:

    .. code-block:: python

        import os
        import pandas as pd
        import enb

        df_joint = pd.read_csv(os.path.join("input_csv", "continent_data_example.csv"))

        snja = enb.analysis.ScalarNumericJointAnalyzer()
        snja.get_df(full_df=df_joint,
                    target_columns=[("Color", "Origin", "Price")],
                    # Show only these x/y categories, in this order
                    x_header_list=["Green", "Blue"],
                    y_header_list=["Europe", "America", "Africa"],
                    # Hide the "All" row
                    show_global_row=False,
                    # Show the "All" column
                    show_global_column=True,
                    # Highlight the lowest element in each row
                    highlight_best_row="low")

and produces the following result,

.. figure:: _static/analysis_gallery/filtered_ScalarNumericJointAnalyzer-columns_Color__Origin__Price-table.png

and corresponding Latex code:

.. code:: latex

    % Statistic: avg
    \begin{tabular}{lcc}
    \toprule
                     & \textbf{Green}    & \textbf{Blue}     & \textbf{All}      \\
    \midrule
    \textbf{Europe}  & 767.500           & \textbf{498.000}  & \textbf{632.750}  \\
    \textbf{America} & \textbf{325.000}  & 924.000           & 724.333           \\
    \textbf{Africa}  & 569.000           & 1081.500          & 825.250           \\
    \bottomrule
    \end{tabular}


.. _sec_grouping:

Grouping by a column's value
----------------------------

Grouping with ScalarNumericAnalysis
___________________________________

Often, we want to group the dataframe's rows based on the value of a given column, and then analyze others.

We achieve this by passing that the grouping column's name as the **group_by** keyword
when calling ScalarNumericAnalyzer's `get_df` method.

Continuing with the Iris experiment above, we can show results grouped by `class` (present in the original `.csv`)
as follows:

.. code-block:: python

    analyzer = enb.analysis.ScalarNumericAnalyzer()
    analysis_df = analyzer.get_df(
        full_df=iris_df,
        target_columns=["sepal_length", "sepal_width",
                         "petal_length", "petal_width"],
        group_by="class")

.. note:: If the table was built from an :class:`enb.Dataset` with named cohorts (see :doc:`basic_workflow`), it already
   has a ``cohort`` column to group by: ``analysis.plot(enb.analysis.Boxplot("size_kb", group_by="cohort"))``.

By default, all of the following render modes are used with |ScalarNumericAnalyzer|:

.. program-output:: python -c 'import enb; print("- " + "\n- ".join(enb.analysis.ScalarNumericAnalyzer.valid_render_modes))' | sed 's/\x1b\[[0-9;]*m//g'
    :shell:

The `histogram` render mode produces plots like the following:

.. figure:: _static/analysis_gallery/ScalarNumericAnalyzer_petal_width_groupby-class_histogram.png


The `hbar` render mode produces horizontal bar plots with length equal to the average, as shown in the
following image:

.. figure:: _static/analysis_gallery/ScalarNumericAnalyzer-petal_width-hbar-groupby__class.png

The `boxplot` render mode produces standard box plots where lines span the entire input data range,
the vertical lines in the box plot indicates quartiles Q1, Q2 and Q3, and the mean value is also displayed,
as shown next:

.. figure:: _static/analysis_gallery/ScalarNumericAnalyzer-petal_length-boxplot-groupby__class.png

Grouping with other Analyzer subclasses
_______________________________________

Grouping is not restricted to |ScalarNumericAnalyzer|. It can be used with other |Analyzer| classes such as
|TwoNumericAnalyzer|, as in the following code:

.. code-block:: python

    two_numeric_analyzer = enb.analysis.TwoNumericAnalyzer()
    analysis_df = two_numeric_analyzer.get_df(
        full_df=iris_df, target_columns=[("sepal_width", "petal_length")],
        group_by="class",
    )

By default, all of the following render modes are used with |TwoNumericAnalyzer|:

.. program-output:: python -c 'import enb; print("- " + "\n- ".join(enb.analysis.TwoNumericAnalyzer.valid_render_modes))' | sed 's/\x1b\[[0-9;]*m//g'
    :shell:

The resulting plot for the `scatter` mode is shown next:

.. figure:: _static/analysis_gallery/TwoNumericAnalyzer_sepal_width__petal_length_groupby-class_scatter.png

The resulting plot for the `line` mode is shown next:

.. figure:: _static/analysis_gallery/TwoNumericAnalyzer-sepal_width__vs__petal_length-line-groupby__class.png


Grouping by task families
-------------------------

When |Experiment| is used to obtain dataframes of results, it is typical to have families
of tasks that were applied separately but are related. This can be used by defining a list
of |TaskFamily| instances and passing that argument to the `group_by` parameter of `get_df`.

For instance, for an input we might want to run algorithms A and B. Algorithm A is to be run with
two parameter configurations: A1 and A2, while algorithm B is to be run with configurations B1, B2, B3 and B4.
In this case, two families would be created, e.g., with labels "Algorithm A" and "Algorithm B",
with 2 and 4 tasks in them.

In the following figure, several algorithms are compared varying the configurations
that affect their "Compressed data rate". Please see the :doc:`image_compression` page for a full
experiment that uses task families and produces plots like the one in the figure.

.. figure:: _static/lossy_experiment/TwoNumericAnalyzer_bpppc__psnr_dr_groupby-family_label_line.png

.. _sec_target_lines:

Lines with target values
------------------------

A lossy codec that aims at a bit rate does not reach it exactly, so the rows of one target have different x values.
``enb.analysis.Line(x, y)`` can draw one point per group and target, at the mean x and mean y of its rows (not at the
target), with bars for their standard deviation on both axes. There are two ways of saying which rows belong to a
target:

.. code-block:: python

    # By value: the rows whose x is within the tolerance of each target
    analysis.plot(enb.analysis.Line("bpppc", "psnr_dr", group_by="task_label",
                                    targets=[0.25, 1, 2, 4], tolerance="10%"))

    # By a parameter of the task, here each codec is created with param_dict=dict(target_bpppc=...)
    analysis.plot(enb.analysis.Line("bpppc", "psnr_dr", group_by="task_label", target_param="target_bpppc"))

* `tolerance` is a number, in the units of x (``0.1``), or a percentage of each target (``"10%"``). A row within two
  windows counts in both points.
* `target_param` is a key of the `param_dict` of the tasks, or a column of the table. No tolerance applies, and
  `targets`, if given, only selects values.
* `group_by` is a column (``"task_label"`` must then be the same for the tasks of a codec, e.g. with a `label`
  attribute in the codec class), several columns, or |TaskFamily| instances. With families, the tasks that are in none
  are left out, and the experiment does not need `task_families`.
* A message says how many rows are in no point, which targets have no rows (and so no point) for which groups, and
  which groups average different numbers of rows in their points (e.g. because a codec misses the target for some
  image, so the means are not over the same images).
* The table in the analysis folder has one row per group and target, with the number of rows and the means and standard
  deviations. `show_individual_samples=True` also draws the rows, faintly; `show_x_std` and `show_y_std` control the
  bars. `baseline` cannot be used.

With the older analyzer call, set the attributes ``targets``, ``tolerance`` or ``target_param`` of the
|TwoNumericAnalyzer| instance and use the `line` render mode.

Without targets, the rows of a group that have the same x make one point of ``enb.analysis.Line``, at the mean of their
y, with a bar for their standard deviation; ``average_identical_x=False`` joins all the rows instead. This is so also
with text on x and with true/false columns; of a true/false y, the point is the share of true, without a bar.

.. _sec_spread_bars:

Spread bars: minimum, maximum and quantiles
-------------------------------------------

In ``enb.analysis.Scatter`` and ``enb.analysis.Line`` of two numeric columns, ``x_spread=`` and ``y_spread=`` choose
other bars than those of one standard deviation:

* ``"minmax"``: from the smallest to the largest sample.
* ``"iqr"``: from the 25% to the 75% quantile.
* A pair of quantiles, e.g. ``(0.05, 0.95)``.

The bars go through the point of each group (``Scatter``) or through each point of the lines (``Line``: the rows with
the same x, or those of each target with ``targets=`` or ``target_param=``). ``x_spread`` in a line needs targets or a
target parameter, because rows with the same x have no spread in x. ``center="median"`` places the points at the median
instead of the mean.

Infinite samples (e.g., the PSNR of a lossless image) are not part of the mean or the median, but they are part of
``"minmax"`` and of the quantiles. A bar that goes to infinity ends in an arrow at the edge of the axes, or at a value of
your choice with ``spread_clip=`` (a number for the upper end, or a pair ``(low, high)``).

.. code-block:: python

    analysis.plot(enb.analysis.Line("rate", "sqnr", group_by="quantizer", target_param="step",
                                    x_spread="minmax", y_spread="minmax"))

.. figure:: _static/plot_modes/spread_minmax.png

.. code-block:: python

    analysis.plot(enb.analysis.Line("rate", "sqnr", group_by="quantizer", target_param="step",
                                    x_spread="minmax", y_spread="minmax", spread_clip=60, center="median"))

.. figure:: _static/plot_modes/spread_clip.png

.. code-block:: python

    analysis.plot(enb.analysis.Scatter("seconds", "bpp", group_by="codec", x_spread="iqr", y_spread=(0.05, 0.95),
                                       center="median", show_individual_samples=False))

.. figure:: _static/plot_modes/spread_quantiles.png

.. _sec_draw_as:

Markers for some groups, lines for others
-----------------------------------------

``draw_as=`` is a dictionary group name -> ``"markers"``, ``"line"`` or ``"both"`` (``"*"`` is every other group), e.g.
to draw a model curve over simulated or measured points. A ``Scatter`` draws markers unless told otherwise, and a
``Line`` both; a group drawn as ``"line"`` or ``"both"`` in a ``Scatter`` joins its samples in x order, and has no
mean point nor bars. A ``Line`` also averages the rows
with the same x of a group drawn with markers only.

.. code-block:: python

    analysis.plot(enb.analysis.Line("rate", "sqnr", group_by="series",
                                    draw_as={"Simulation": "markers", "Model": "line"}))

.. figure:: _static/plot_modes/model_overlay.png

With the older analyzer call, set the attributes ``x_spread``, ``y_spread``, ``center``, ``spread_clip`` or ``draw_as``
of the |TwoNumericAnalyzer| instance. These figures and those of :ref:`sec_reference_lines` are made by
``doc/plot_overlays_example.py`` (synthetic data).

Combining groups
----------------

The `combine_groups` argument can be passed to get_df or set in the |ScalarNumericAnalyzer| instance.
If selected, all groups are shown in the same subplot. In this case, the average and standard deviation
values are automatically removed for clarity. An example of this output can be found next:

.. code-block:: python

    enb.analysis.ScalarNumericAnalyzer().get_df(
        full_df=iris_df,
        target_columns=["sepal_length", "sepal_width",
                        "petal_length", "petal_width"],
        group_by="class",
        output_plot_dir=os.path.join(
            options.plot_dir, "scalar_combined_groups"),
        legend_column_count=3,
        combine_groups=True,
    )


.. figure:: _static/analysis_gallery/ScalarNumericAnalyzer-petal_length-histogram-groupby__class__combine_groups.png

|

Groups are automatically combined for |TwoNumericAnalyzer|, but are optional for |DictNumericAnalyzer|.
An example is provided next:

.. figure:: _static/analysis_gallery/DictNumericAnalyzer-mode_count-line-groupby__block_size__combine_groups.png

.. _making_baseline_comparisons:

Making baseline comparisons
---------------------------

When grouping is used, it is possible to select one of the groups as baseline and then perform
analysis and plotting on the differences against that baseline.

For the |Analyzer| subclasses and render modes that support it, it suffices to pass
`reference_group="group name"` when calling `get_df`. Here, `"group name"` is one
of the group labels derived from the `group_by` selection.

Example with |ScalarNumericAnalyzer|
____________________________________

The following snippet shows how to use the |ScalarNumericAnalyzer| to show differences against a group.

.. code-block:: python

    iris_df = pd.read_csv("./input_csv/iris_dataset.csv")
    scalar_analyzer = enb.analysis.ScalarNumericAnalyzer()
    analysis_df = scalar_analyzer.get_df(
        full_df=iris_df, target_columns=["sepal_length", "sepal_width", "petal_length", "petal_width"],
        group_by="class",
        reference_group="Iris-versicolor",
        output_plot_dir=os.path.join(options.plot_dir, "scalar_numeric_reference"))

The resulting plot is shown in the next figure.

.. figure:: _static/analysis_gallery/ScalarNumericAnalyzer-sepal_width-histogram-groupby__class-referencegroup__Iris-versicolor.png

You can choose whether the group used as baseline is employed or not, by setting your
analyzer instance's `show_reference_group` attribute, i.e.,

.. code-block:: python

    scalar_analyzer.show_reference_group = False

before calling `get_df`.

Note that you can combine `reference_group` and `combine_groups` if you want. An example
where both options are used is shown next:

.. code-block:: python

    scalar_analyzer.show_reference_group = False
    scalar_analyzer.get_df(
        full_df=iris_df,
        target_columns=["sepal_length", "sepal_width", "petal_length", "petal_width"],
        group_by="class",
        output_plot_dir=os.path.join(options.plot_dir, "scalar_combined_reference"),
        combine_groups=True,
        legend_column_count=3,
        reference_group="Iris-versicolor",
    )

.. figure:: _static/analysis_gallery/ScalarNumericAnalyzer-petal_length-histogram-groupby__class-referencegroup__Iris-versicolor__combine_groups.png

Example with |TwoNumericAnalyzer|
_________________________________

The |TwoNumericAnalyzer| class has a sintax similar to |ScalarNumericAnalyzer|.
Both the `line` and `scatter` render modes are available, but only one can be used per call to `get_df`.

.. code-block:: python

    two_numeric_analyzer = enb.analysis.TwoNumericAnalyzer()
    # scatter baseline reference
    analysis_df = two_numeric_analyzer.get_df(
        full_df=iris_df, target_columns=[("sepal_width", "petal_length")],
        output_plot_dir=os.path.join(options.plot_dir, "two_numeric_reference"),
        group_by="class", reference_group="Iris-versicolor",
        selected_render_modes=["scatter"]
    )
    # line baseline reference
    function_df = pd.read_csv("./input_csv/function.csv")
    analysis_df = two_numeric_analyzer.get_df(
        full_df=function_df, target_columns=[("sepal_width", "petal_length")],
        output_plot_dir=os.path.join(options.plot_dir, "two_numeric_reference"),
        group_by="class", reference_group="Iris-versicolor",
        selected_render_modes=["scatter"]
    )

When `scatter` is selected, the average value for the reference group is calculated for each x and y column.
Then that value is subtracted from all samples. The point cloud of the reference group is then centered
at `(0,0)` and all other groups are compared both in the x and y column to the reference.

.. figure:: _static/analysis_gallery/TwoNumericAnalyzer-sepal_width__vs__petal_length-scatter-groupby__class-referencegroup__Iris-versicolor.png

When `line` is selected, groups are expected to be x-aligned. That is, they share the same values
of the x column. The average value of the y column for each x value is subtracted from all samples at that x value.
For instance, if the x column contains values of a variable x, and the y column contains f(x), g(x), h(x),
then one can use f as the reference group, which results in plotting f(x)-f(x), g(x)-f(x) and h(x)-f(x).

.. figure:: _static/analysis_gallery/TwoNumericAnalyzer-functions-line-withreference.png

.. _sec_grids:

.. _sec_plot_inputs:

What each plot accepts
----------------------

A plot specification is named after what it draws, and reads the type of the cells of its columns. It draws them, or
it raises ``enb.analysis.InputTypeError``, which names the column, its type and what the plot accepts.

.. list-table::
   :header-rows: 1

   * - Plot
     - Numbers
     - True/false
     - Text
     - Lists and dictionaries
     - Pictures
   * - ``Scatter``
     - yes
     - yes
     - as x
     - one column: every value
     - no
   * - ``Line``
     - yes
     - yes
     - as x
     - one column: average per position or key
     - no
   * - ``MeanBars``
     - yes
     - share of true
     - no
     - average per position or key
     - no
   * - ``Boxplot``
     - yes
     - no
     - no
     - one box per position or key
     - no
   * - ``Histogram``
     - yes
     - counted
     - counted
     - see below
     - no
   * - ``CDF``
     - yes
     - no
     - no
     - yes (``mode="counts"`` for value -> count)
     - no
   * - ``Colormap``
     - three columns
     - no
     - no
     - one column of dictionaries with (x, y) keys
     - no
   * - ``Surface``, ``Contour``
     - three columns
     - no
     - no
     - no
     - no
   * - ``JointTable``
     - values
     - yes
     - categories
     - no
     - no
   * - ``Image``
     - no
     - no
     - path of a picture
     - no
     - yes

.. code-block:: python

    analysis.plot(enb.analysis.Scatter("method", "ok"))       # ok is True/False: one dot per row, in blocks
    analysis.plot(enb.analysis.Line("bits_per_band"))         # {band: bits}: average bits of each band
    analysis.plot(enb.analysis.MeanBars("ok_per_class"))      # {class: True/False}: share of true of each class

True/false values and text are positions with their label, not numbers. Labels keep the order in which they appear, or
that of ``order=[...]``; number keys are placed at their value. When several rows fall on the same spot of a
``Scatter``, their dots are arranged in blocks with the count written; with large counts one dot stands for N rows,
which the figure says.

``Histogram`` pools the rows of each group. For a column of dictionaries it needs ``mode="counts"`` (the cells are
value -> count) or ``mode="pairs"`` (the cells are key -> value; the values are added per key, and text or lists are
counted per key). ``show=`` is ``"frequency"`` (default), ``"sum"`` or ``"mean"`` (per row); ``bins=`` (50 by default)
or ``bin_width=`` set the bins of numbers, and a narrower last bar shows its true share; with ``symmetric=True`` the value 0 is at the middle of a bin,
whatever their width is (with ``bins=``, at most that many are used, and the first and last may go beyond the
values); ``style=`` is ``"bars"``
(default), ``"stacked"`` or ``"heatmap"``. Dictionaries of dictionaries (outer key -> inner key -> count) give a
heatmap with the shares within each outer key:

.. code-block:: python

    analysis.plot(enb.analysis.Histogram("confusion", mode="counts", style="heatmap",
                                         x_label="true", y_label="predicted"))

.. _sec_reference_lines:

Elements added with ``extra=``
______________________________

``extra=`` takes one element of :mod:`enb.analysis.draw` or a list of them, drawn in every subplot.

- ``HorizontalLine(y)`` and ``VerticalLine(x)`` (one position or a list), ``HorizontalBand`` (``style="solid"``, or
  ``"gaussian"``: the band height is one sigma and it fades out by three).
- ``Arrow((x0, y0), (x1, y1), text=None)`` and ``Text(x, y, "...")``, where you say.
- ``Callout(at="max")``: an arrow and a text at a point found in the data (``"max"``, ``"min"``, or ``"clipped"``:
  where the curves leave the plot because of ``y_max``). ``text="best: {y:.2f}"`` may use ``{x}``, ``{y}``, ``{group}``.
- ``Gap("first group", "second group", at="max")``: the vertical distance between two curves, with its value.
- ``Custom(function)``: calls ``function(axes)`` after everything else has been drawn.

Lines and arrows take ``color``, ``line_width``, ``line_style`` and ``alpha``.

.. code-block:: python

    analysis.plot(enb.analysis.Line("bpp", "psnr", group_by="codec",
                                    extra=[enb.analysis.Gap("new", "old"), enb.analysis.Callout("max")]))

``HorizontalLine`` and ``VerticalLine`` with a ``label`` have an entry in the legend, after the groups (once, with
``facet_by`` or in a ``Grid``). Their position may also depend on the data: a function DataFrame -> number (it gets the
rows of the plot, or of each panel), or, with ``facet_by``, a dictionary panel value -> number (panels that it does not
name have no line). Give them a ``color``: the default is that of the first group.

.. code-block:: python

    analysis.plot(enb.analysis.Line(
        "bpp", "psnr", group_by="codec", facet_by="corpus",
        extra=[enb.analysis.HorizontalLine({"Natural": 38, "Medical": 42}, label="Target", color="0.3"),
               enb.analysis.HorizontalLine(lambda df: df["psnr"].mean(), label="Mean", color="0.3", line_style=":")]))

.. figure:: _static/plot_modes/refs.png

.. figure:: _static/plot_modes/refs_facets.png


One figure, several plots; labels, fits and file names
------------------------------------------------------

Five things to remember about the plots of ``enb.Analysis``:

.. code-block:: python

    from enb.analysis import Grid, Image, Line, Scatter

    analysis = enb.Analysis(experiment)

    # 1. Grid: rows of ordinary plots, drawn in one figure
    analysis.plot(Grid([[Image("preview_path", where="corpus == 'aerial'"), Line("bpp", "psnr", group_by="codec")],
                        [Scatter("bpp", "seconds", group_by="codec"),      Line("bpp", "ssim", group_by="codec")]]))

    # 2. Image: a picture of the table (also alone)
    analysis.plot(Image("preview_path", where="psnr > 40"))

    # 3. x_label= and y_label=, on any plot and on Grid
    analysis.plot(Line("bpp", "psnr", x_label="Rate (bpp)", y_label="PSNR (dB)"))

    # 4. fit=True on Scatter: the linear fit; show_r=True also writes its r in the legend
    analysis.plot(Scatter("bpp", "seconds", fit=True, show_r=True))

    # 5. name= is the name of the files, when the default one is not what you want
    analysis.plot(Line("bpp", "psnr", group_by="codec", name="rate_distortion"))

**Grid.** The legend and the axis labels shared by the cells appear once, a group has the same color in every cell,
the cells of a column with the same x share that axis, and those of a row with the same y share theirs. Each cell
keeps its own `where`, `group_by`, `baseline`, `y_max`, etc.; what concerns the whole figure (size, style, legend)
cannot be given to a cell. Tables, `facet_by` and specs with several columns are not cells. The size follows the number
of rows and columns.

**Image.** The column holds the path of a picture (any format of Pillow, or a ``.raw`` file with its geometry in the
name) or a 2D or 3D array indexed as everywhere in enb, ``[x, y]`` or ``[x, y, z]``, with 1, 3 or 4 components. The
first row is shown, or the first one selected by `where`.

**Curves cut by y_max.** With ``extra=enb.analysis.Callout(at="clipped")``, when `y_max` leaves part of a curve out, a
note in its color says how high it goes.

**File names.** The files go to ``output/<script>/`` (png and pdf), and their tables next to them (csv and tex), with
the same name, which says what is plotted::

    line_psnr_vs_bpp_by_codec        scatter_seconds_vs_bpp        boxplot_psnr_by_codec
    image_preview_path               grid_preview_path_psnr_seconds_ssim_vs_bpp_by_codec

Nothing is overwritten: only when two plots would have the same name, what tells them apart is added, e.g.
``line_psnr_vs_bpp_by_codec_where_corpus_eq_aerial`` or ``..._y_max_40``; if it cannot be said in words (a lambda), a
short hash. Names do not depend on the order of the declarations, but declaring a second plot of the same columns can
lengthen the name of the first one: give `name=` to the figures that a document includes. ``enb check`` lists the
files that each plot writes. The tables of the cells of a grid are in ``output/<script>/<name of the grid>/``.
These names are only those of ``enb.Analysis``: ``get_df`` and ``plan`` of the analyzers name their files as before.


.. _sec_facets:

Facets: a grid of panels
------------------------

`group_by` selects the series (one per group) and `facet_by` adds a second grouping that selects the *panel*: the
figure is a grid with one subplot per value of that column, each showing the groups of `group_by`. This is the
"small multiples" figure of many papers: the same group has the same color and marker in every panel, the axes are
shared (tick labels only in the outer panels), there is a single legend above all the panels, and the panels are
titled "(a) corpus = aerial", "(b) corpus = medical", and so on. In the declarative interface:

.. code-block:: python

    analysis = enb.Analysis(df=results, style="ieee")
    analysis.plot(enb.analysis.Line(
        "bpp", "psnr", group_by="codec", facet_by="corpus", fig_width=7.16, fig_height=2.5,
        x_min=0, x_max=4.25, y_min=22, y_max=49,
        global_x_label="Bits per pixel", global_y_label="PSNR (dB)"))

.. figure:: _static/facets_example.png

   Output of ``doc/facets_example.py`` (synthetic data, `ieee` style, 7.16 in wide, three panels in one row).

`facet_by` is accepted by ``enb.analysis.Scatter``, ``enb.analysis.Line``, ``enb.analysis.Boxplot``, ``enb.analysis.Histogram`` and ``enb.analysis.MeanBars``
and, with the same name, by the `plan` and `get_df` methods of |ScalarNumericAnalyzer|,
|TwoNumericAnalyzer| and |DictNumericAnalyzer| (``analyzer.get_df(..., group_by="codec", facet_by="corpus")``). It
combines with `where`, `baseline`, `extra` and `style`; `modify` is called once with the axes of each panel. The
other options are:

- `facet_columns`: panels per row (default: the number of panels, at most 3; the rows are computed). Unused cells of
  the last row stay empty. Without `fig_height`, the height grows with the number of rows.
- `share_x`, `share_y` (default True): the panels share their limits (computed over all of them, so that the panels
  can be compared); with False, each panel has its own.
- `panel_labels`: True for "(a) corpus = value", a format string with the fields `letter`, `index`, `value` and
  `column` (``"({letter}) {value}"``), a function ``value -> title``, or False for no titles.
- `facet_order`: list with the order of the panels (default: the natural order of the values).
- `facet_legend`: "shared" (default), one legend above the panels, with the series of the groups; "each", a legend
  inside every panel; None, no legend.

Groups appear in the same order in every panel (`group_name_order`, or else the natural order), and counts are not
shown in their names, since they would differ from panel to panel. A column with more than 12 distinct values
(`max_facet_count`) or that does not exist is an error that names it. The analysis tables of each panel are written to
their own subfolder of the analysis folder, and the returned dataframe has all the panels, in the column `facet_value`.


.. _sec_weights:

Statistics in which every group weighs the same
-----------------------------------------------

By default every row weighs the same in the mean, standard deviation, histogram and cumulative distribution that an
analyzer computes for each group (and for its "All" group). When the rows come in parts of different size (e.g., the
scenes of several instruments, with a different number of scenes per instrument), pass ``weight_by`` with the name of
the column that defines the parts: the rows pooled in each statistic are split by its value and every part weighs the
same, however many rows it has. The column can be any column of the dataframe.

For the parts A (the values 1, 2, 3) and B (the value 10):

=================================  ======  ====
rows pooled                        mean    std
=================================  ======  ====
every row the same (default)       4.00    4.08
``weight_mode="group"``            6.00    4.95
``weight_mode="group_means"``      6.00    5.66
=================================  ======  ====

The mean is the mean of the means of the parts in both modes. They differ in the spread. ``"group"`` (the default
with ``weight_by``) is the standard deviation of the rows, each with the weight of its part, with the usual correction
for weights: with the weights *w* of the rows (adding up to 1), ``sum(w (x - mean)^2) / (1 - sum(w^2))`` is the
variance, which is the usual one, with *n - 1* in the denominator, when the weights are equal (the same number of rows
in every part, or a single part). ``"group_means"`` is the standard deviation of the means of the parts. ``"rows"``
is the default.

.. code-block:: python

    analysis.plot(enb.analysis.Histogram("bpp", group_by="codec", weight_by="instrument"))
    ScalarNumericAnalyzer().get_df(df, ["bpp"], group_by="codec", weight_by="instrument", weight_mode="group_means")

The weights are applied inside every group of ``group_by`` and in its "All" group, and in the cells and the "All" row,
column and cell of |ScalarNumericJointAnalyzer| tables. The minimum, the maximum and the count are those of the rows;
the median is NaN (it is not defined with weights yet), the histograms and the CDF are relative frequencies in which each
row adds its weight, and the extra statistic ``<column>_groups`` is the number of parts. A baseline (``reference_group``)
is subtracted with the same weighted mean. The statistics that would silently mix both rules are refused with an error
(the boxplot, the histogram with counts, and all the other analyzers).

.. _sec_splits:

Splits: a tail with its own scale
---------------------------------

When a few values are much larger (or smaller) than the rest, one axis range cannot show both well. A *split* is one more
axes attached to a side of the plot that shows the same data with its own range (and scale) along one axis, as in a
broken axis: a tall lower box zoomed on most of the data, and a shorter box above it for the large values. It is the
`splits` option of the plots, a dictionary with the side as key and an ``enb.analysis.AxisSplit`` as value:

.. code-block:: python

    analysis = enb.Analysis(df=results)
    # The main axes shows the latency up to 60 ms; the box above it, from 60 ms to the largest value
    analysis.plot(enb.analysis.Line(
        "load", "latency", group_by="codec", splits={"north": enb.analysis.AxisSplit(min=60)}))
    # A histogram with a far second mode: a box on the right, with its own x range
    analysis.plot(enb.analysis.Histogram(
        "size", group_by="codec", combine_groups=True, x_max=1200,
        splits={"east": enb.analysis.AxisSplit(min=2800)}))

The four sides are "north" (above the plot) and "south" (below it), which have their own y range and share the x axis of
the main axes, and "east" (right) and "west" (left), which have their own x range and share the y axis. They can be
combined (the corners stay empty). Each `AxisSplit` has these arguments:

- `min` and `max`: the limits of the split along its axis, in data units. The one next to the main axes is its inner
  limit (`min` of north and east, `max` of south and west) and the other one the outer limit. If the outer limit is not
  given, the split goes as far as the plot would go without it (the end of the data).
- `scale`: "linear" or "log" for the split; by default it has the scale of the main axes (e.g., with `semilog_y`).
  A split can be logarithmic while the main axes is linear, which is useful to see a long tail.
- `size`: the height of a north or south split, or the width of an east or west one, relative to the main axes
  (default 0.33). `gap`: the space between them, also relative (default 0.05).
- `break_marks` (default True): two small slashes in the middle of the gap between the split and the main axes tell
  that the axis is broken there. Every axes is a whole box (all four sides drawn, with their ticks), and there is a
  visible gap between boxes, so that they can be combined in any way: the marks are in the middle of the gaps, where
  they never reach the corners, the boxes nor the tick labels. They are the same size (in points) for all the gaps, and
  never larger than the gap; with `gap=0` or ``break_marks=False`` there are none.
- `ticks`, `tick_labels` and `label`: the ticks, their labels and the label of the free axis of that split.

The main axes ends where the split starts, unless you give the limit of the main axes yourself (`y_max` for north,
`y_min` for south, `x_max` for east, `x_min` for west). A given limit that leaves a hole between the main axes and the
split is accepted: the values in the hole are not shown. One that overlaps with the split is an error, and so are a
split without room (e.g. `min` larger than the end of the data) and a logarithmic split with limits that are not
positive. The inner limit of a split can be left out if the limit of the main axes is given (``AxisSplit()`` with
``y_max=60``).

The legend, the title and the axis labels shared by the whole plot are drawn once (a legend or title above the plot goes
over the topmost axes), and the tick labels of the shared axis are only written by the axes at the outer end (the bottom
one for x, the leftmost for y). The tick labels that would be written twice, over another one or over the box of
another axes are left out: the labels of the main axes are kept first, then those of north and south, then those of
east and west (the last label of an axis is not left out in favor of one of an axis that has more). The data are drawn
in every axes and cut by its limits. The extra elements (`extra=`) also go in every axes, except
``enb.analysis.Text`` and ``enb.analysis.Arrow``, which are drawn in the axes that contains their position,
``enb.analysis.Callout`` and ``enb.analysis.Gap``, which are only drawn in the main axes. `modify_axes` and
``enb.analysis.Custom`` are called with every axes.

Splits can be used with ``Scatter``, ``Line``, ``Histogram`` (with `group_by`, give ``combine_groups=True``), ``CDF``,
``MeanBars`` and ``Boxplot``, and with the `splits` argument of the `plan` and `get_df` methods of the analyzers and
of ``enb.analysis.draw.render_plds_by_group``. For now they are not supported with `facet_by`, with one subplot per
group (``combine_groups=False``), in the cells of a ``Grid``, nor in the plots of surfaces, contours, colormaps, tables
and pictures: the error says so.


.. _sec_multi_group_by:

Groups defined by several columns
---------------------------------

`group_by` can be a list of columns, e.g. ``group_by=["task_label", "type_name"]``: there is a group for each
combination. Their names are written as "BZIP2 level 5, u16le" (never as the text of a tuple) in row labels, legends
and titles; the separator is `group_label_separator` (default ``", "``). File names and analysis tables keep the names
they always had. `baseline` and `group_name_order` accept a group as a tuple (``("LZMA level 1", "u8be")``), by its
label (``"LZMA level 1, u8be"``) or as the text of the tuple.

With ``group_layout="auto"`` (default) the groups are also distributed according to the kind of plot; the first column
is the first level and the others, joined, the second level:

- ``enb.analysis.Boxplot`` and ``enb.analysis.MeanBars``: the rows of a value of the first level form a cluster, with a gap between clusters
  and its name written once, centered on its rows. Rows are colored by the second level, so that the color means
  the same in all the clusters, and there is one legend for it.
- ``enb.analysis.Scatter`` and ``enb.analysis.Line``: all the groups are drawn in one subplot, colored by the first level and
  with the marker of the second level; two legends above the plot show the levels separately.
- ``enb.analysis.Histogram`` (when it is the only plot of the request and `group_by` has two columns): the values of the second
  level are the panels (see :ref:`sec_facets`) and the first level the groups of each panel.

With ``group_layout="flat"``, or one column, groups are laid out as before (one row, color or marker per group; only the
labels are cleaned). The automatic layouts are not used with `facet_by` or with a histogram with more than two columns or
with a baseline, which keep the flat layout.

.. code-block:: python

    analysis.plot(enb.analysis.Boxplot("bpppc", group_by=["task_label", "type_name"], fig_width=3.5))
    analysis.plot(enb.analysis.Scatter("size_bytes", "bpppc", group_by=["task_label", "type_name"], fig_width=3.5))

.. figure:: _static/multi_group_by_boxplot.png

   Output of ``doc/multi_group_by_example.py`` (synthetic data, `ieee` style, 3.5 in wide).

.. figure:: _static/multi_group_by_scatter.png


.. _sec_more_plots:

More kinds of plots
-------------------

Additions for the figures of papers. All of them are drawn by the analyzers, work in the declarative interface
and in ``analyzer.get_df(...)``, and are produced by ``doc/plot_modes_example.py`` and ``doc/plot_3d_example.py``
(synthetic data, `ieee` style).

.. rubric:: Cumulative distribution: ``enb.analysis.CDF``

*What fraction of the images reaches at least 32 dB?* A cumulative distribution compares the whole distribution of a
column across groups without choosing histogram bins, and is read directly as percentiles. In an analyzer it is the
render mode ``"cdf"`` of :class:`enb.analysis.ScalarNumericAnalyzer`:

.. code-block:: python

    analysis.plot(enb.analysis.CDF("PSNR (dB)", group_by="Codec", legend_position="title"))

.. figure:: _static/plot_modes/cdf.png
   :width: 70%

   One curve per codec: the fraction of samples whose value is at most x (the number of samples is in the legend).

.. rubric:: Curves that survive a grayscale print: ``vary_line_styles``

Groups drawn in the same axes already get different markers; with ``vary_line_styles=True`` the lines also get
different styles (solid, dashed, dotted, dash-dot, ...), so that the curves can be told apart when the paper is printed in
grayscale or read with color-vision deficiency. It is an option of every plot of lines (``Line``,
``CDF``), and, as any other option, it can be set for a whole project in an ``enb.ini`` file. It is off by default,
so the existing figures do not change.

.. code-block:: python

    analysis.plot(enb.analysis.Line("Rate (bpp)", "PSNR (dB)", group_by="Codec", vary_line_styles=True))

.. figure:: _static/plot_modes/rd_styles.png
   :width: 70%

.. rubric:: Pareto front: ``enb.analysis.ParetoFront``

When two things have to be small (or large) at the same time, such as rate and time, the interesting points are the
non-dominated ones: no other point is at least as good in both coordinates. ``ParetoFront`` is an element
of :mod:`enb.analysis` that you add to any plot with ``extra=``: it finds the non-dominated points among the
coordinates you give (``x_better`` and ``y_better`` are ``"low"`` or ``"high"``), circles them and draws the staircase
that bounds the region they dominate. The points that are not on the front are not drawn by it: they are the
lines or markers of the plot itself.

.. code-block:: python

    front = enb.analysis.ParetoFront(averages["Rate (bpp)"], averages["Time (s)"],
                                     x_better="low", y_better="low", line_style="--", label="Pareto front")
    analysis.plot(enb.analysis.Line("Rate (bpp)", "Time (s)", group_by="Family", vary_line_styles=True,
                                    semilog_y=True, extra=front))

.. figure:: _static/plot_modes/pareto.png
   :width: 70%

   Compression time against rate for several codec families and effort levels.

.. rubric:: 3D surfaces: ``enb.analysis.Surface``

*How does the throughput depend on the block size and on the quantization step?* ``enb.analysis.Surface(x, y, z)`` draws a numeric
column ``z`` over two continuous numeric columns ``x`` and ``y`` in a 3D axes (it is the ``"surface"`` render mode
of :class:`enb.analysis.ScalarNumeric3DAnalyzer`, which takes target columns ``("x", "y", "z")``). The samples can be
on a grid, or scattered (a random search, an optimizer, measurements at arbitrary parameters): scattered samples
are triangulated. The samples that share their ``(x, y)`` position (e.g., the same configuration measured on
several images) are replaced by their mean ``z``; samples with a missing or infinite coordinate are ignored.

.. code-block:: python

    analysis.plot(enb.analysis.Surface("Log2 block size", "Quantization step", "Throughput (MB per s)",
                                       elev=28, azim=-125))

.. figure:: _static/plot_modes/surface_grid.png
   :width: 70%

   Samples on a grid (four images per node): the color follows ``z`` and a color bar is drawn when only one group is
   shown.

The options (keywords of the spec, attributes of the analyzer, or entries of the
``[enb.analysis.ScalarNumeric3DAnalyzer]`` section of an ``enb.ini``) are:

- ``kind``: ``"surface"`` (default; a regular mesh for gridded samples and a triangulated one for scattered samples),
  ``"wireframe"`` (only the mesh lines) or ``"scatter"`` (one 3D point per sample, none is averaged).
- ``elev`` and ``azim``: the point of view, in degrees (matplotlib's default is ``30`` and ``-60``).
- ``z_min`` and ``z_max``: the limits of the z axis and of the color scale. If they are not given, the ``plot_min`` and
  ``plot_max`` of the z column (see :class:`enb.tables.ColumnProperties`) are used, and then the range of the data.
  The label of the z axis is the ``label`` of the column; the limits of x and y come from ``x_min``, ``x_max``,
  ``y_min`` and ``y_max`` or from their columns, as in the other plots.
- ``alpha``: transparency of the surface (by default ``0.9``, and ``0.55`` when several groups share the axes).
- ``color_map``: the matplotlib colormap that maps ``z`` to colors (``"viridis"``).

With ``group_by``, the surfaces of the groups are drawn in the same axes, each with the color of its group, with
transparency and one legend. Several semi-transparent surfaces that cross are hard to read from some angles: try other
``elev`` and ``azim``, or ``combine_groups=False``, which draws each group in its own panel (a grid with at most three
panels per row and, since they all show the same quantity, the same color scale and one color bar).

.. code-block:: python

    analysis.plot(enb.analysis.Surface("Log2 block size", "Quantization step", "Throughput (MB per s)",
                                       group_by="Codec", elev=24, azim=-130))
    analysis.plot(enb.analysis.Surface("Log2 block size", "Quantization step", "Throughput (MB per s)",
                                       kind="wireframe", where="Codec == 'Codec A'"))

.. figure:: _static/plot_modes/surface_groups.png
   :width: 70%

   Two codecs measured at 400 random configurations each: one surface per codec.

.. figure:: _static/plot_modes/surface_wireframe.png
   :width: 70%

   ``kind="wireframe"`` shows the triangulation of the scattered samples.

.. rubric:: Contour lines (efficiency profiles): ``enb.analysis.Contour``

When the quantity of interest depends on two variables, the classic way of reading it in a paper is a set of
iso-lines with their value written on them (an *efficiency profile*), which 2D axes show without hiding anything.
``enb.analysis.Contour(x, y, z)`` (the ``"contour"`` mode of the same analyzer) accepts the same data as ``enb.analysis.Surface``, gridded or
scattered, and the same ``z_min``, ``z_max`` and ``color_map``. Its own options are:

- ``levels``: the number of levels (rounded to "nice" values, ``8`` by default) or the list of the ``z`` values of the
  levels, e.g., ``levels=[10, 20, 40, 60]``.
- ``filled``: ``True`` fills the regions between levels with the colors of the colormap and adds a color bar.
- ``label_levels`` and ``label_format``: write the value of each level on its lines (``True`` by default), formatted as
  ``"{:g}"``, ``"{:.2f}"`` or ``"%.2f"``.
- ``show_points``: ``True`` marks the position of the samples with small dots.

.. code-block:: python

    analysis.plot(enb.analysis.Contour("Log2 block size", "Quantization step", "Throughput (MB per s)",
                                       group_by="Codec", levels=[10, 20, 40, 60]))

.. figure:: _static/plot_modes/contour_groups.png
   :width: 70%

   With ``group_by``, the iso-lines of each group have the color of the group (legend above). The same levels are
   used for all groups.

Filled contours cannot be drawn over each other, so with ``group_by`` and ``filled=True`` each group has its own
panel, with the same levels and colors in every panel and one color bar for all of them. ``combine_groups=False``
does the same for iso-lines.

.. code-block:: python

    analysis.plot(enb.analysis.Contour("Log2 block size", "Quantization step", "Throughput (MB per s)",
                                       group_by="Codec", filled=True, levels=10, show_points=True))

.. figure:: _static/plot_modes/contour_filled.png
   :width: 90%

   One panel per codec, with the position of the 400 samples of each.

Both specs also work with ``extra=`` like any other plot, and in
``analyzer.get_df(full_df=df, target_columns=[("x", "y", "z")], selected_render_modes=["surface"])``. ``facet_by`` is not
available for these two plots, and ``baseline=`` works as in ``enb.analysis.Colormap``: the mean ``z`` of the baseline group is
subtracted from the ``z`` of all the groups. The two plottable data classes, :class:`enb.analysis.SurfaceData` and
:class:`enb.analysis.ContourData`, can also be used directly with :func:`enb.analysis.render_plds_by_group`.

Other proposals that are not implemented yet (violin plots, clustered bars with error bars, mean and confidence
intervals over a sweep, ...) are discussed in ``doc/plot_ideas.md``.


Customizing plot appearance
---------------------------

If the default plot appearance does not suit you (axis limits, font size, color scheme, logarithmic scale, etc.),
`enb` offers several ways of customizing them, described in the following subsections.

Choosing a plot type
____________________

You can change the type of plot by selecting one of the available |Analyzer| classes.
See above for examples on all available classes.

Some analyzers provide several render modes. You can select one or more of them by
passing the `selected_render_modes` argument to your `get_df` calls.
By default, all render modes in an |Analyzer| are used.

Modifying your Analyzers
________________________

The |Analyzer| classes themselves have several attributes that affect the way they
produce plots. Some examples common to all |Analyzer| instances are as follows.

.. code-block:: text

        # List of allowed rendering modes for the analyzer
        valid_render_modes = set()
        # Selected render modes (by default, all of them)
        selected_render_modes = %(valid_render_modes)s
        # If more than one group is present, they are shown in the same subplot
        # instead of in different rows
        combine_groups = False

        # If not None, it must be a list of matplotlibrc styles (names or file paths)
        style_list = None
        # Default figure width
        fig_width = 5.0
        # Default figure height
        fig_height = 4.0
        # Relative horizontal margin added to plottable data in figures, e.g. 0.1 for a 10% margin
        horizontal_margin = 0
        # Relative vertical margin added to plottable data in figures, e.g. 0.1 for a 10% margin
        vertical_margin = 0
        # Margin between group rows (None to use matplotlib's default)
        group_row_margin = None

        # Show grid lines at the major ticks?
        show_grid = False
        # Show grid lines at the minor ticks?
        show_subgrid = False
        # If applicable, show a horizontal +/- 1 standard deviation bar centered on the average
        show_x_std = False
        # If applicable, show a vertical +/- 1 standard deviation bar centered on the average
        show_y_std = False
        # If True, display group legends when applicable
        show_legend = True
        # Default number of columns inside the legend
        legend_column_count = 2
        # Legend position (if configured to be shown). It can be "title" to show it above the plot,
        # or any matplotlib-recognized argument for the loc parameter of legend()
        legend_position = "title"
        # If more than one group is displayed, when applicable, adjust plots to use the same scale in every subplot?
        common_group_scale = True

        # Main title to be displayed
        plot_title = None
        # Show the number of elements in each group?
        show_count = True
        # Show a group containing all elements?
        show_global = False
        # If a reference group is used as baseline, should it be shown in the analysis itself?
        show_reference_group = True

        # Main marker size
        main_marker_size = 4
        # Secondary (e.g., individual data) marker size
        secondary_marker_size = 2
        # Thickness of secondary plot lines
        secondary_line_width = 1
        # Main plot element alpha
        main_alpha = 0.5
        # Thickness of the main plot lines
        main_line_width = 2
        # Secondary plot element alpha (often overlaps with data using main_alpha)
        secondary_alpha = 0.3
        # If a semilog y axis is used, y_min will be at least this large to avoid math domain errors
        semilog_y_min_bound = 1e-5

        # Number of decimals used when showing decimal values in latex
        latex_decimal_count = 3




Default values for these attributes can be set by placing a file with `.ini` extension
in your project root (where your scripts are placed). This file should contain a subset
of the attributes defined in the
`full enb.ini configuration file <https://github.com/miguelinux314/experiment-notebook/blob/dev/enb/config/enb.ini>`_.

.. note:: Attributes must be stored in sections with name given by the |Analyzer| class, e.g.,
    `'[enb.analysis.Analyzer]'` or `'[enb.analysis.ScalarNumericAnalyzer]'`.


You can install a copy of the full configuration file and then modify it as needed with:

    .. code-block:: bash

        enb install enb.ini ./your_project_folder/

Once an |Analyzer| has been instantiated, its attributes can be modified like any other object.
Attribute values are independently read for each call to `get_df`.


.. _column_hints:

Setting column plotting hints
_____________________________

All columns defined in |Table| subclasses (including |Experiment| subclasses)
have a corresponding |ColumnProperties| instance.

These instances contain rendering hints when plotting that column such as:

- axis labels (e.g., `label='Average duration (s)'`)
- plot limits (e.g., `plot_min=0`, `plot_max=60`, which can also be set to None for automatic limits)
- axis type (e.g., `semilog_x=True`)

As detailed in :doc:`basic_workflow`, these hints can be set when defining custom columns, e.g.,

.. code-block:: python

    class MyTable(enb.Table):
        @enb.tables.column_function(enb.tables.ColumnProperties(
            name="average_duration_seconds",
            label="Average duration (s)",
            plot_min=0,
            plot_max=60))
        def set_average_duration_seconds(self, file_path, row):
            row[_column_name] = # ... your code here

One can then pass the `column_to_properties` argument to an Analyzer's `get_df` method, e.g.,

.. code-block:: python

    mt = MyTable()
    df = # ... e.g., mt.get_df(), see examples above
    enb.analysis.ScalarNumericAnalyzer().get_df(
        full_df=df,
        column_to_properties=mt.column_to_properties)

See :meth:`enb.tables.ColumnProperties.__init__` for full details on all available attributes.

.. note::

    * You can modify |ColumnProperties| instances after they have been associated to a column, e.g.,

      .. code-block:: python

         mt.column_properties["average_duration_seconds"].plot_max = 30


    * You can create your own dictionary indexed by column name, containing |ColumnProperties| instances,
      and then pass it to `get_df`, e.g.,:

      .. code-block:: python

         enb.analysis.ScalarNumericAnalyzer().get_df(
            full_df=df,
            column_to_properties=dict(average_duration_seconds=enb.tables.ColumnProperties(
                plot_min=0, plot_max=30, label=r"$\Gamma$ routine execution time (seconds)")))



    * |Experiment| subclasses also offer the `joined_column_to_properties` property, which
       contains the columns defined in that experiment, and in the |Table| subclass employed
       for the dataset (see :doc:`experiments` for more information about experiments), e.g.:

      .. code-block:: python

            # Initialize and run experiment
            exp = MyExperimentClass()
            df = exp.get_df()

            # Analyze results
            scalar_columns = ["column_A", "column_B"]
            scalar_analyzer = enb.analysis.ScalarNumericAnalyzer()
            scalar_analyzer.get_df(
                full_df=df,  target_columns=scalar_columns,
                group_by="task_label",  selected_render_modes={"histogram"},

                # Experiments offer the `joined_column_to_properties` property
                column_to_properties=exp.joined_column_to_properties,
            )

.. _kwargs:

Setting `**render_kwargs` when calling `Analyzer.get_df`
________________________________________________________

The `get_df` method of all |Analyzer| subclasses accept a `**render_kwargs` parameter.

.. note:: Values passed in this parameter overwrite those defined in `column_properties`.

You can add one or more `key=value` arguments to the `get_df` call, as shown in the following example.

.. code-block:: python

    numeric_dict_analyzer = enb.analysis.DictNumericAnalyzer()
    hevc_df = pd.read_csv("./input_csv/hevc_frame_prediction.csv")
    numeric_dict_analyzer.secondary_alpha = 0
    analysis_df = numeric_dict_analyzer.get_df(
        full_df=hevc_df,
        target_columns=["mode_count"],
        group_by="block_size",
        column_to_properties=column_to_properties,
        group_name_order=sorted(hevc_df["block_size"].unique()),

        # Rendering options
        x_tick_label_angle=90,
        fig_width=7.5,
        fig_height=5,
        global_y_label_pos=-0.01)

Here, the labels of the x ticks are rotated 90 degrees, the figure dimensions are changed, and the global y
axis label is moved to account for very long y-axis labels.

Please refer to :meth:`enb.analysis.render_plds_by_group` for a list of all available parameters.
Note that the `pds_by_group_name` parameter and others are automatically set by your choice of |Analyzer| subclass.

.. _styles:

Using styles
____________

The `enb` library employs `matplotlib` for plotting.
Matplotlib's `styling features <https://matplotlib.org/stable/tutorials/introductory/customizing.html>`_
are available in two ways:

1. You can set the `style_list` attribute of your |Analyzer| subclass (default value or instance attribute).

2. You can pass the `style_list` argument to the call to `get_df` of your |Analyzer| subclass.

For instance, to set Matlplotlib's dark style, the following code can be used:

.. code-block:: python

    ## Option 1: modify analyzer instance
    scalar_analyzer = enb.analysis.ScalarNumericAnalyzer()
    scalar_analyzer.style_list = ["dark_background"]
    analysis_df = scalar_analyzer.get_df(
        full_df=iris_df, target_columns=["sepal_length", "sepal_width", "petal_length", "petal_width"],
        output_plot_dir=os.path.join(options.plot_dir, "scalar_numeric_dark", "instance"),
        group_by="class")

    ## Option 2: use get_df's **kwargs
    scalar_analyzer = enb.analysis.ScalarNumericAnalyzer()
    analysis_df = scalar_analyzer.get_df(
        full_df=iris_df, target_columns=["sepal_length", "sepal_width", "petal_length", "petal_width"],
        output_plot_dir=os.path.join(options.plot_dir, "scalar_numeric_dark", "kwargs"),
        group_by="class",
        style_list=["dark_background"])

The same plot in six very different styles (use the arrows; the code that makes them is ``doc/style_gallery_example.py``):

.. raw:: html

   <div class="enb-gallery" tabindex="0">
     <figure class="enb-gallery-item"><div class="enb-gallery-title">enb default</div><img src="_static/style_gallery/default.png" alt="The plot in enb's default style"></figure>
     <figure class="enb-gallery-item"><div class="enb-gallery-title">ieee: for IEEE papers (Times-like text, thin lines)</div><img src="_static/style_gallery/ieee.png" alt="The plot in the ieee style"></figure>
     <figure class="enb-gallery-item"><div class="enb-gallery-title">dark_background: for dark slides</div><img src="_static/style_gallery/dark_background.png" alt="The plot in the dark_background style"></figure>
     <figure class="enb-gallery-item"><div class="enb-gallery-title">seaborn-v0_8-darkgrid</div><img src="_static/style_gallery/seaborn-v0_8-darkgrid.png" alt="The plot in the seaborn-v0_8-darkgrid style"></figure>
     <figure class="enb-gallery-item"><div class="enb-gallery-title">ggplot</div><img src="_static/style_gallery/ggplot.png" alt="The plot in the ggplot style"></figure>
     <figure class="enb-gallery-item"><div class="enb-gallery-title">grayscale: for black and white print</div><img src="_static/style_gallery/grayscale.png" alt="The plot in the grayscale style"></figure>
   </div>

Each element in `style_list` (in declarative scripts, ``style="ieee"`` or a list of them) must be one of the following:

* The name of a style. The most useful ones (`enb show styles` or ``enb.analysis.get_available_styles()`` lists all the
  ones of your machine):

  .. list-table::
     :widths: 22 78

     * - enb
       - ``ieee``, ``single_column``, ``two_columns``, ``slides``
     * - matplotlib
       - ``classic``, ``bmh``, ``ggplot``, ``fivethirtyeight``, ``grayscale``, ``dark_background``, ``Solarize_Light2``,
         ``tableau-colorblind10``, ``petroff6``, ``petroff8``, ``petroff10``, ``fast``
     * - seaborn
       - ``seaborn-v0_8`` followed by nothing or by ``-bright``, ``-colorblind``, ``-dark``, ``-dark-palette``,
         ``-darkgrid``, ``-deep``, ``-muted``, ``-notebook``, ``-paper``, ``-pastel``, ``-poster``, ``-talk``,
         ``-ticks``, ``-white``, ``-whitegrid`` (e.g., ``seaborn-v0_8-whitegrid``)

  See also the `gallery of matplotlib's styles <https://matplotlib.org/stable/gallery/style_sheets/style_sheets_reference.html>`_.

* A color scale (not a style). Where a plot maps a number to a color (``color_map=`` of ``enb.analysis.Colormap``,
  ``enb.analysis.Surface``, ``enb.analysis.Contour``), any of matplotlib's colormaps works:

  .. list-table::
     :widths: 22 78

     * - Sequential
       - ``viridis``, ``plasma``, ``inferno``, ``magma``, ``cividis``, ``Blues``, ``Greens``, ``Oranges``, ``Purples``,
         ``Greys``, ``YlOrRd``, ``GnBu``
     * - Diverging
       - ``coolwarm``, ``RdBu``, ``RdYlGn``, ``PiYG``, ``PRGn``, ``Spectral``, ``seismic``
     * - Qualitative
       - ``tab10``, ``tab20``, ``Set1``, ``Set2``, ``Set3``, ``Paired``, ``Dark2``, ``Accent``
     * - Cyclic
       - ``twilight``, ``twilight_shifted``, ``hsv``
     * - seaborn
       - ``rocket``, ``mako``, ``flare``, ``crest``, ``vlag``, ``icefire`` (after ``import seaborn``, which registers
         them in matplotlib)

  The `colormap reference <https://matplotlib.org/stable/gallery/color/colormap_reference.html>`_ shows all of them;
  append ``_r`` to a name to reverse it (e.g., ``viridis_r``).

* The path of a matplotlib rc style.

  See `matplotlib's rc file documentation <https://matplotlib.org/stable/tutorials/introductory/customizing.html#the-matplotlibrc-file>`_
  for more information on how to create and modify this type of files.

  You can install an editable copy of Matplotlib's default rc file with:

    .. code-block:: bash

        enb install matplotlibrc .

.. note:: You can select any number of styles for your plots.
    When a list of styles is used for a plot, its elements are processed from left to right.
    Therefore, you can compose themes just like one would in
    Matplotlib `<https://matplotlib.org/stable/tutorials/introductory/customizing.html#composing-styles>`_.

.. warning:: Not all styles are necessarily intended for professional usage (-:

    .. figure:: _static/analysis_gallery/ScalarNumericAnalyzer-petal_length-histogram-groupby__class__xkcd.png
