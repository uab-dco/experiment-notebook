.. include:: ./tag_definition.rst

.. _reports:

Reports and slides: ``enb report``
==================================

An experiment ends in figures and tables: the PDF files of the plots and the ``.tex`` tables of the analyses.
``enb report`` makes the documents that use them (reports, slides, papers), from templates (kits) that enb or you provide:
the text is yours, the figures and tables are chosen by a short key (``perf:ratio``), so that re-running the experiment and
building the report refreshes them.

.. code-block:: bash

    enb init                              # a project to complete: stages, report/results (LaTeX) and report/slides (Beamer)
    enb report                            # the reports of the project: kit and state (built, out of date, never built, failed)
    enb report new report-latex results   # create report/results/, from a template; any name you like
    enb report new slides-beamer talk     # report/talk/, slides
    enb report build                      # build the reports whose inputs changed (or: enb report build results talk)
    enb report build --force              # build them all, even if nothing changed
    enb report results                    # short for `enb report build results`, for a report that exists
    enb report list                       # the keys that your documents use to choose plots
    enb report check                      # verify those references without building
    enb report kits                       # the templates, and the folder of yours

The documents are folders ``report/<name>/``, as many as you want. Nothing is built where there is no such folder, and ``enb run``
builds them when the stages end (see below): ``enb report build`` is the same build, so both agree on what is up to date. ``enb init
[dir]`` starts a project with two stages and two documents (the kits ``report-latex`` and ``slides-beamer``) whose TODO marks you
complete; it never overwrites a file that exists. The commands find the project from any of its subfolders (the first folder, going
up, that has ``report/`` or stage scripts); the ones that create something (``new``, ``init``) use the folder where you are.
Options that a command does not know are an error, and ``enb report <word>`` is a build only if ``report/<word>/`` exists.

The same from a script, after the plots were drawn:

.. code-block:: python

    enb.run_stage()                 # draw the figures now
    enb.build_report()              # every report of report/ (or enb.build_report("talk", compile_pdf=False))

``enb report`` runs the stage scripts (``s<x.y>_*.py``) in check mode, like ``enb check``: nothing is computed, but
each script tells which plots it declares, where they write their files and which tables it persists. The report
lists only the files that exist: run the experiment first. If no stage script declares a plot, the PDF and ``.tex`` files found
in ``output/`` (or in ``plots/`` and ``analysis/``, in a project with the former folders) are used.

Your own reports
----------------

Any folder ``report/<name>/`` with a ``.tex`` file that has a line starting with ``\documentclass`` (or a Markdown source) is a
report: ``enb report build <name>`` compiles it (``latexmk -pdf``, or ``pdflatex`` twice if ``latexmk`` is not installed; the PDF
is left next to the source and its path is printed). enb only writes ``_generated/`` in it (what the references of your sources
need): the sources are yours. Names that are commands (``build``, ``list``, ``new``, ``check``, ``kits``, ``docs``, ``help``,
``all``) or that have spaces or path separators cannot be the name of a report.

Advanced: to generate sources, add a ``build.py`` to the folder that defines ``build(context)``. It is run before the folder
is compiled, and it is part of what the report is built from:

.. code-block:: python

    # report/my_talk/build.py
    import os

    def build(context):
        lines = [r"\documentclass{beamer}", r"\usepackage{graphicx}", r"\begin{document}"]
        for figure in context.figures:
            lines.append(rf"\begin{{frame}}{{{figure.title}}}\includegraphics[width=\linewidth]{{{figure.relative_path}}}\end{{frame}}")
        lines.append(r"\end{document}")
        with open(os.path.join(context.output_folder, "talk.tex"), "w") as file:
            file.write("\n".join(lines))

The ``context`` (:class:`enb.reports.ReportContext`) has ``figures`` and ``tables`` (lists with ``title``, ``path`` and
``relative_path``), ``plots`` (each with its ``figures`` and ``tables``), ``data_tables`` (name, rows and columns of
the persisted tables), ``settings`` (:func:`enb.settings` as a dictionary), ``datasets``, ``title``, ``date``,
``project_root``, ``name`` (of the report) and ``output_folder``; ``missing_figures`` and ``missing_tables`` count the files that the plots should have written and are not
there yet.

``enb check`` lists each report of the project in its checklist, with the state of its last build (the one that
``.enb-built`` remembers, not the times of the files): built and up to date, out of date, never built or failed, with the
``enb report build <name>`` that fixes it.

Choosing plots by reference
---------------------------

Every plot has a short **key**, ``<stage>:<name>``: the stage script that declares it (``s2_performance.py`` is
``performance``; ``2`` or ``s2`` work too) and the ``name=`` of the plot, or its kind and columns if it has none
(``scatter_bpp_vs_ratio``). ``enb report list`` prints them, with how many of their figures and tables exist; give it a
reference to filter them (``enb report list 'perf:*'``).

A *reference* is what you type in your documents: ``performance:ratio_vs_time``, ``perf:ratio`` (a unique prefix of the
stage and of the name), ``perf:*`` or ``*:ratio*`` (globs), with optional filters ``perf:ratio[group=codec]``. A name that
is ambiguous is an error that lists the candidates; a name with a ``*`` chooses all that match. When no key matches, the
name of the figure file works too (``perf:scatter_ratio_vs_bpp`` for ``output/s2_performance/scatter_ratio_vs_bpp.pdf``: the
file of a plot without ``name=`` has the columns as *y vs x*, its key in the order that you gave them).

Two plots of a stage with the same kind and columns and no ``name=`` get the keys ``..._vs_ratio`` and ``..._vs_ratio_2`` in
the order in which the script declares them, so moving them in the script changes what a reference shows: ``enb report list``
marks those plots and ``enb report check`` warns about the references to them. Give them a ``name=``.

Two more parts of a reference pick among things that look alike:

- **The type of the plot.** When the same data is drawn in several ways (a ``Scatter`` and a ``Line`` of the same columns, without
  names), ``perf:*bpp_vs_ratio[type=line]`` chooses by the class of the plot (``type`` also accepts a part of it, in any case). Giving
  the plots a ``name=`` is the clean way: the key is then yours and does not depend on the type.
- **One figure of a plot.** A plot that draws several figures (one per column) has *variants*, which ``enb report list`` shows. Write
  ``perf:speeds/bpp_vs_time`` to take that one: after ``/`` goes its column (``bpp_vs_time``), the start of it if unique
  (``bpp_vs_t``) or its position (``2``). The same goes for its tables (``\enbtable{perf:speeds/2}``). A variant on a plot with a
  single figure, or one that matches none or several, is an error that lists the variants.

In LaTeX, a document in ``report/<name>/`` loads the macros that enb writes in ``report/<name>/_generated/`` (a folder
that enb owns and rewrites in each build; the files of your document are never touched):

.. code-block:: latex

    \input{_generated/enbplots}
    \begin{document}
    \enboverview                                      % project, date, datasets
    \enbfigure[width=0.8\linewidth]{perf:ratio}        % the image only (an \includegraphics)
    \enbfigure[caption={\enbtitle}]{perf:ratio}        % a figure float; \enbtitle is the title of the plot
    \enbtable{perf:ratio}                             % the table of the analysis, centered, no float
    \enbtable[caption={Ratios}]{perf:ratio}           % a table float with that caption above it
    \enbtabular{perf:ratio}                           % the bare table, for your own environment
    \enbgallery{perf:*}                               % all the figures that match

``\enbfigure`` and ``\enbtable`` are only the image and the table, unless ``caption=`` is among their options: then they are
a ``figure`` or ``table`` float and set the labels ``fig:<key>`` and ``tab:<key>`` with ``-`` for the ``:`` (``\ref{fig:performance-ratio_vs_time}``);
``label=name`` sets another label. Options are read as ``key=value``: ``caption`` and ``label`` are for enb (the caption may have
commas, brackets or ``\cite`` if it is in braces), all the others go to ``\includegraphics`` (``width=\linewidth`` by default), and
the last value of a key wins; ``caption={}`` still makes a float. The figures of a plot that has several get
``fig:<key>-<variant>``. The caption of a table goes above it, and a table wider than the line is made smaller to fit.
``\enbgallery`` is ``\enbfigure`` with ``caption={\enbtitle}`` (yours replaces it). ``\enbplot`` is the name that ``\enbfigure`` had
at first and does the same. The macro says what is taken, so there is no ``@table`` or ``@figure`` in a reference (``enb report
list perf:ratio@table`` still shows the table files).

If the document is in a subfolder (e.g. ``tex/``), define ``\newcommand{\enbroot}{../../..}`` (the path from the document to
the project) before the ``\input``. In Markdown the same are ``{{figure ref}}`` and ``{{table ref}}`` (only the image and the
table), ``{{figure ref | Caption text}}`` and ``{{table ref | Caption text}}`` (with a caption), ``{{gallery ref}}`` (each figure with the
title of its plot as caption), ``{{frames ref}}`` (a ``##`` slide for each figure, for slides-md), ``{{overview}}`` and ``{{datasets}}``. ``enb report check`` verifies every reference
of every report (file and line) without building anything, and a wrong reference stops the build of that report.

Kits: start from a styled template
----------------------------------

.. code-block:: bash

    enb report kits                               # the templates: kind, format, where from, style folder
    enb report new report-md summary --title "Results" --authors "A. Author"
    enb report build summary                      # builds report/summary/ (PDF, and a single HTML page for Markdown)

A *kit* is a template folder with a ``kit.ini`` (``kind`` report, slides or paper; ``format`` latex or markdown; the file to
build, or the pandoc commands, or the ``build`` command of a template that has its own build system). The kits of enb are
generic and carry no logo and **no mention of enb** in the documents that they produce: ``report-latex``, ``report-md``,
``slides-beamer``, ``slides-md`` and the paper kits ``paper-ieee``, ``paper-ieee-conf``, ``paper-acm``,
``paper-elsevier`` and ``paper-arxiv`` (a preprint for arXiv, which has no official template, on the community
``arxiv.sty``, MIT license). Everything that gives a document its look is in the ``style/`` folder of the kit, which is copied into
``report/<name>/style/`` (the title block and authors, the class or theme, templates, logos): the document files
(``main.tex``, ``slides.tex``, ``report.md``) keep only your text, and to restyle you edit or add files in ``style/``. ``enb report new /path/to/folder <name>`` uses any template folder as a kit; the next section keeps your own kits always at hand. ``report/<name>/report.ini`` remembers which kit it came from and
how to build it.

Your own kits: your institution's or group's templates
-------------------------------------------------------

Your own kits are not part of enb and do not show in a fresh installation: you keep them in a folder of yours (a Git
repository, a synchronized folder, ...) and tell enb where it is once. Then they are listed by ``enb report kits`` and used by
``enb report new`` in every project, next to those of enb. A kit of yours hides one of enb with the same name.

.. code-block:: bash

    enb install custom-kits ~/my_kits       # three examples to adapt: a LaTeX report, Beamer slides, a Markdown report
    enb report kits add ~/my_kits           # remembered in your enb.ini: option report_kits_dir (see below)
    enb report kits                         # my-report, my-slides and my-report-md are now there ("user")
    enb report new my-slides defense --title "Thesis defense"
    enb report kits remove ~/my_kits        # forget the folder (its files are not touched)

``enb report kits add`` writes ``report_kits_dir`` in the ``[enb.config.options]`` section of the ``enb.ini`` of your user
configuration folder (``~/.config/enb/enb.ini`` on Linux), a list of folders separated by ``:``; you can also edit it by hand,
and the folder ``report_kits/`` of that configuration folder is always read too. A kit is a folder ``<name>/`` inside one of
those folders:

.. code-block:: text

    my_kits/
      my-report/
        kit.ini             # kind (report|slides|paper), format (latex|markdown), description, main (the file to build)
        main.tex            # your text, with @@title@@, @@subtitle@@, @@authors@@ and @@date@@ where they go
        style/              # everything that gives the look: class, theme, templates, logos
          enbreport.cls
          style.tex
          logo.png

The examples show the usual changes: ``style/logo.png`` is the logo (replace the file; the LaTeX report puts it in the page
header, Beamer on every slide, the Markdown report in the PDF header and the HTML page) and ``brand`` is the colour of the
headings (change the ``\definecolor{brand}{HTML}{...}`` line, or ``--brand`` in ``style/report.css``). To use the template that
you already have (a class of your institution, a thesis template), copy it into ``<name>/``, put the class, images and
configuration in ``style/``, change the ``\documentclass`` and ``\input`` lines of the main file to read them from there, and
put ``@@title@@`` and the others where they go. A template that has its own build system (a Makefile) says how to build it in
``kit.ini`` (``build =`` the command, ``output =`` the file it makes); a Markdown kit gives the pandoc command of each output
(``pdf =``, ``html =``), see ``report-md``. Kits are copied into the report, so changing a
kit does not change the reports already made from it.

A LaTeX report you can move (Overleaf)
--------------------------------------

The folder ``report/<name>/`` of a LaTeX report (the kits for papers of IEEE, ACM and Elsevier, and your own) is
self-contained. When it builds, enb copies the plots and tables that your references choose into
``report/<name>/_generated/files/`` and writes ``_generated/enbplots.tex`` so that it includes them from there. The folder
then compiles with any TeX distribution and without enb installed: drag it into Overleaf (*New Project*, *Upload Project*,
after zipping it) or keep it synchronized with Overleaf (its Git integration or Dropbox sync) and share it with coauthors.

It works both ways. enb only rewrites ``_generated/``: your sources (``main.tex``, ``sections/``, ``references.bib``, ...) are
yours, so what you or your coauthors change in Overleaf can be brought back into the folder and you keep working with it.
After running the experiment again, ``enb report <name>`` refreshes the copies of the figures and tables, and that is what you
synchronize. Do not edit ``_generated/``; keep it in Git (it has the figures), and ignore what LaTeX writes (``enb report new``
adds a ``.gitignore`` for that). Markdown reports are not meant for Overleaf.

Where LaTeX and pandoc run
--------------------------

By default the programs of the machine are used if they are installed. Otherwise (or with ``enb report build --container``) the
documents are built in a container: one image ``enb-docs:<hash>``, shared by all the projects of the machine, with LaTeX
(including the classes of the publishers), latexmk, pandoc and poppler. The first use builds it (a few minutes, once per
machine); its definition is in ``<user configuration folder>/docs/`` and the image is in the local storage of podman or
docker, so nothing about it is in a project. ``enb report docs`` shows its state, ``enb report docs build`` builds it now and
``enb report docs remove`` removes it. ``enb report build --host`` never uses the container.

Limitations
-----------

- The titles and the names of the files may have any character that LaTeX can write, but pdfLaTeX does not know every Unicode
  letter (e.g. Greek ones in the name of the project folder, which is the default title): the error of LaTeX names the character.
  ``{`` and ``}`` in the name of a figure file are not supported.
- In the HTML page of a Markdown report the tables of the plots, which are LaTeX, are left out.
- The ``.tex`` tables of ``enb.analysis.JointTable`` plots are not a single ``tabular`` and are left out of the report (their figure
  is included). The tables of the panels of a ``facet_by`` plot are not listed.
- ``enb report`` learns the plots from the stage scripts, up to the first computation of a table (as ``enb check``
  does): a plot declared after it is not seen, unless no script declares any (then the folders are scanned).


Reports in ``enb run``
----------------------

When the last stage of ``enb run`` ends, the reports of the project are built: every folder of ``report/`` (the
``report_dir`` option) that exists, in parallel, and **only those whose inputs changed** since their last build. Their inputs are
the files of their folder (``style/`` included; not ``_generated/``, not what LaTeX leaves), the figures and tables that their
references choose and, for the folders with a ``build.py``, all the plots and the stored tables. The last build, successful or not,
is remembered in ``report/<name>/.enb-built`` (the kits make Git ignore it); if you delete the PDF, the report is built again.
``enb report build`` is the same build (add ``--force`` to build a report whose inputs did not change) and ``enb report`` shows
the state of each report.

The box of ``enb run`` shows them under the stages, which are all done: a row for each report, with a bar that is estimated from
the time that its last build took, and, when it ends, the path of the file that it rendered (``up to date`` for those that
were skipped). A report that fails does not stop the others (its row says ``FAILED`` and the error is logged), and ``enb run``
ends with status 1. ``run_reports = False`` in an ``enb.ini`` turns this off: ``enb report build`` still builds them.
A project with no folders in ``report/`` has nothing to build (``enb report new <kit> <name>`` makes one).
