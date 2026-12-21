.. include:: ./tag_definition.rst

.. _whats_new:

What changed in |enb| 2.0
=========================

This page highlights what a project written for |enb| 1.x has to know. The complete list, entry by entry, is in
the ``CHANGELOG.md`` of the repository.

The new way of writing experiments
----------------------------------

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - 1.x
     - 2.0
   * - ``glob.glob("data/*.txt")`` passed as ``target_indices``
     - ``enb.Dataset("data", cohorts={...})``, given to a table as ``Table(dataset=...)`` or to an experiment (compression
       experiments too) as ``dataset=`` (new; ``dataset_paths=`` keeps working); with cohorts, the table has a ``cohort``
       column (one row per file; a file in several cohorts gets the first), e.g. ``group_by="cohort"``
   * - ``enb.aanalysis.ScalarNumericAnalyzer().get_df(full_df=df, target_columns=[...], ...)``
     - ``enb.Analysis(experiment).plot(enb.analysis.Boxplot("column", group_by=...))`` (new; the analyzers keep working)
   * - ``TwoNumericAnalyzer`` (``scatter``, ``line``), ``ScalarNumericAnalyzer`` (``histogram``, ``hbar``,
       ``boxplot``), ``DictNumericAnalyzer``, ``ScalarNumeric2DAnalyzer``, ``ScalarNumericJointAnalyzer``
     - ``Scatter``, ``Line``, ``Histogram``, ``MeanBars``, ``Boxplot``, ``Colormap``, ``JointTable``, and,
       new, ``CDF``, ``Surface``, ``Contour``, all in ``enb.analysis``
   * - ``analyzer.reference_group="..."``
     - ``baseline="..."``
   * - a modified dataframe computed by hand before plotting
     - ``analysis.transform("name", fn)`` and ``transform="name"`` in the plot
   * - ``enb run s1`` and ``enb run s1_search.py``
     - ``enb run`` (every stage), ``enb run search`` (by name), ``enb run 1`` (by number); stages are ``s<x.y>_*.py``
       or ``stage<x.y>_*.py``
   * - ``os.chdir(...)`` at the start of each stage
     - nothing: stages run from the project root, where the shared modules can be imported
   * - plots drawn when ``get_df`` is called
     - drawn when the script ends, or with ``enb.run_stage()``; ``enb check`` verifies datasets without computing

Every plot specification also accepts ``extra=`` (elements such as :class:`enb.analysis.LineData` or
:class:`enb.analysis.Callout`, drawn in each subplot). :class:`enb.analysis.Custom` calls a function of yours with the
matplotlib axes once the figure is drawn. What each plot accepts is in :ref:`sec_plot_inputs`.

Every plot specification also accepts ``facet_by="column"`` (a grid of panels, :ref:`sec_facets`), ``name="..."``
(the name of its files), ``x_label=``, ``y_label=`` and, for several columns in ``group_by``, ``group_layout`` and
``group_label_separator``. ``enb.analysis.Grid`` puts several plots in one figure, ``enb.analysis.Image`` shows a
picture of the table, and ``Scatter(..., fit=True)`` draws the linear fit (:ref:`sec_grids`).
``enb.analysis.CDF``, ``vary_line_styles=True``, ``enb.analysis.ParetoFront``, ``enb.analysis.Surface`` (a numeric column over two
continuous ones, in 3D) and ``enb.analysis.Contour`` (iso-lines or filled contours of it) are described in :ref:`sec_more_plots`.
Bars from the minimum to the maximum or between quantiles (``x_spread=``, ``y_spread=``, ``center="median"``,
:ref:`sec_spread_bars`), markers for some groups and lines for others (``draw_as=``, :ref:`sec_draw_as`), and labeled
reference lines whose position may depend on the data (:ref:`sec_reference_lines`) are new too.
Misspelled options and columns are an error as soon as ``analysis.plot(...)`` is called.

Layout of a project
-------------------

A new project keeps everything that its stages produce in ``output/``: the stored tables in ``output/persistence/`` and,
in ``output/<script>/``, the figures of each script next to the tables behind them (``.pdf``, ``.png``, ``.csv``,
``.tex``). A project that already has ``persistence/``, ``plots/`` or ``analysis/`` at its root, or that sets
``persistence_dir``, ``plot_dir`` or ``analysis_dir``, keeps using those folders. ``enb init [dir]`` starts a project:
two stages and two documents to complete (:doc:`running_stages`).

Reports and slides
------------------

``enb report`` is the place for the documents of a project: reports, slides and papers, each a folder ``report/<name>/``
made from a template (a *kit*: ``enb report kits``, ``enb report new <kit> <name>``) whose text is yours and whose look is
in its ``style/`` folder. The documents choose the figures and tables of the plots by key (``\enbfigure{perf:ratio}``,
``{{figure perf:ratio}}``; ``enb report list`` prints the keys), and ``enb run`` builds the ones whose inputs changed when
its last stage ends (``enb report build`` does the same by hand). The ``report/default_report`` and
``report/default_slides`` that enb used to generate, and ``enb install default-report``, are gone: the kits replace them.
Your own kits live in folders that you add with ``enb report kits add <folder>``. See :doc:`reports`.

Modules and class names (breaking)
----------------------------------

The modules are now organized in packages (``enb.tables``, ``enb.datasets``, ``enb.experiments``,
``enb.compression``, ``enb.analysis``, ``enb.plugins``, ``enb.tools``, ``enb.parallel``) and the former names are gone.
``ATable`` is now ``Table``, the plot ``enb.Table`` is ``enb.analysis.JointTable``, and ``enb.plotdata.Table`` is
``enb.analysis.TableData``. Stored results are kept. Rewrite a project with ``tools/migrate_names.py`` of the
repository (``--dry-run`` shows the changes first); the full table of names is in ``CHANGELOG.md``.

Renamed
-------

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Before
     - Now
   * - ``input_ram_scale`` (parameter, option, ``enb.ini``)
     - ``min_ram_scale`` (the old name still works, with a warning)
   * - ``enb plugin install`` and ``enb plugin list``
     - ``enb install <name> [dir]`` and ``enb install --list`` (the old ones still work, hidden, with a note)
   * - ``enb export-csv``
     - ``enb csv``
   * - tags ``codec`` and ``data compression``; ``project``
     - ``compression``; ``template``
   * - ``pgm_to_raw`` and ``ppm_to_raw`` in ``enb.compression.pgm`` (now ``enb.datasets``)
     - ``read_pam`` and ``write_pam`` (and the new ``PAMWrapperCodec``, ``PNGCodec``)

Removed
-------

- The CSV written when the process ends, and the ``write_csv`` parameter and option of ``get_df``: use ``enb csv``.
- ``target_columns`` of ``Table.get_df``; ``Table.write_persistence`` (the persistence is a Parquet folder, see
  below, with ``export_csv()`` and ``remove_persistence()``).
- The in-process cluster mode (``enb.parallel_ray.RemoteNode``, ``no_remote_mount_needed``) and the former cluster
  CSV columns (``head_ip``, ``node_interface``, ``ssh_user``, ...): use ``enb run --ssh_csv`` (:doc:`cluster_setup`).
- ``global_y_label_margin`` (the label is always placed next to the tick labels).
- ``enb.render.parallel_render_plds_by_group``, ``enb.misc.LapTimer``, ``enb.misc.csv_to_latex_tabular``,
  ``enb.config.propagates_options``, ``enb.atable.string_or_float`` and ``get_nonscalar_value``, and a few more
  unused helpers (see the changelog).
- ``h5py``, ``sortedcontainers`` and ``astropy`` as core dependencies: the plugins that need them install them.

Changed behavior
----------------

- **Row keys (breaking):** `get_df` and `load_saved_df` return dataframes indexed by the key values (a
  ``MultiIndex`` for several key fields) instead of internal strings such as ``"('data/a.raw',)"``: replace
  ``df.loc[enb.atable.indices_to_internal_loc(x)]`` (1.x names) with ``df.loc[x]`` (also on ``self.dataset_table_df``). Only
  declared path fields are rewritten (:ref:`sec_row_keys`), and ``Experiment.get_df`` takes ``files=`` and
  ``tasks=``. Stored results are found as before.
- **Persistence:** each table is a Parquet folder, ``output/persistence/<Table>.parquet/``, saved every ``save_period``
  seconds (900 by default; it was 60); old ``persistence_<Table>.csv`` files are imported once. Every table is now
  stored automatically, also a plain |Table| (before, it needed a ``csv_support_path``); ``persist=False`` disables
  it, and the ``csv_support_path`` argument is no longer needed.
- **Analyzers:** ``get_df`` is now ``plan`` + rendering; ``analyzer.plan(...)`` only queues a figure and
  ``analyzer.render()`` or ``enb.analysis.render_all([...])`` draws everything in one parallel batch. Figures are
  described by picklable ``PlotJob`` objects and one ``PlotConfig`` (the old keyword arguments are still accepted).
  A failing figure raises ``PlotBatchError`` after the others are drawn. PDFs have no creation date
  (``deterministic_output=False`` restores it).
- **Parallel rows:** a worker shares one table object per chunk (``reuse_row_context=True``): column functions must
  not depend on state left by a previous row.
- **RAM:** the dispatcher learns what each kind of row needs (``Table.row_ram_key``, ``row_input_bytes``) and keeps
  the use within ``memory_limit`` (90% by default; ``ram_fraction`` is its former name; :doc:`experiments`).
- **Containers:** ``enb run`` keeps its container definition outside the project (in your user configuration
  folder), with one copy of the |enb| code per version shared by all the projects; ``enb clean`` and ``enb clean --all``
  remove what it keeps.
- **Interrupting:** Ctrl-C ends ``enb`` with one line and status 130, never with a traceback.
- ``ReindexedVersion`` writes in ``version_base_dir``, like the other file versions.

New templates
-------------

- ``enb install native-c`` and ``enb install native-rust`` (tag ``native``): a C library or a Rust crate with ctypes
  bindings for numpy arrays, called from an |Experiment| in the parallel workers, with a benchmark
  (:doc:`native_code`).
- ``enb install custom-kits <dir>``: three example kits (a LaTeX report, Beamer slides, a Markdown report) with a logo
  and a colour in their ``style/``, to adapt into your own (:doc:`reports`).
- ``enb install agent-skill <dir>``: the skill file for AI agents (:doc:`agents`).
