.. include:: ./tag_definition.rst

.. _reports:

Reports and slides: ``enb report``
==================================

An experiment ends in figures and tables: the PDF files of the plots and the ``.tex`` tables of the analyses.
``enb report`` collects them into a LaTeX report and a set of slides, so that the first version of a document
costs one command, and re-running the experiment and ``enb report`` refreshes it. The files are referenced by relative
path (``../../plots/...``), never copied.

.. code-block:: bash

    enb report                   # report/default_report/report.pdf and report/default_slides/slides.pdf
    enb report default_slides    # only the slides
    enb report --no-pdf          # write the .tex files, do not compile them
    enb report my_talk           # your own report/my_talk/ (see below)

The same from a script, after the plots were drawn:

.. code-block:: python

    enb.run_stage()                 # draw the figures now
    enb.build_report()              # or enb.build_report("default_slides", compile_pdf=False)

``enb report`` runs the stage scripts (``s<x.y>_*.py``) in check mode, like ``enb check``: nothing is computed, but
each script tells which plots it declares, where they write their files and which tables it persists. The report
lists only the files that exist: run the experiment first. If no stage script declares a plot, the PDF files of the
``plots/`` folder and the ``.tex`` files of ``analysis/`` are used.

The default documents
---------------------

``report/default_report/report.tex``
    A technical report: a title block with the name of the project (its folder) and the date, an overview (the
    datasets and their cohorts), the persisted tables with their number of rows and their columns, and for each plot a
    section with its figure and its analysis table. It uses the class ``report/default_report/enbreport.cls``, which is
    copied there the first time and is yours to edit: ``enb report`` never overwrites it.

``report/default_slides/slides.tex``
    A beamer presentation (the Frankfurt theme) with a title slide and **one figure per slide**, whose only text is the
    name of the plot (the ``name=`` of the plot, or the plot itself, e.g. ``Scatter('size', 'half')``). Nothing else
    is written: no numbers, no claims.

Both start with a comment line saying that the file is rewritten by ``enb report``. While that line is there, the
file is generated again every time. To customize it:

- copy the folder to a new name (``cp -r report/default_slides report/my_talk``) and edit the copy: ``enb report
  my_talk`` compiles it, and ``enb report`` never writes in it; or
- delete the first line of the file: ``enb report`` then only compiles it.

``enb install default-report .`` copies the two folders (the class and the skeletons) into the working folder, if you
want to edit the class before the first run.

Your own reports
----------------

Any folder ``report/<name>/`` with a ``.tex`` file that has a ``\documentclass`` is a report: ``enb report <name>``
compiles it (``latexmk -pdf``, or ``pdflatex`` twice if ``latexmk`` is not installed; the PDF is left next to the
source and its path is printed). ``enb`` never writes in a folder that is not ``default_report`` or ``default_slides``.
Write the LaTeX by hand, including the figures and tables by relative path.

To generate it, add a ``build.py`` to the folder that defines ``build(context)``. ``enb report <name>`` runs it, then
compiles the ``.tex`` files that the folder has:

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
the persisted tables), ``settings`` (:func:`enb.settings` as a dictionary), ``datasets``, ``title``, ``date`` and
``output_folder``. The functions ``enb.reports.default_report_tex(context)`` and ``default_slides_tex(context)``
return the text of the default files, if you want to start from them.

``enb check`` lists the documents of ``report/<name>/``, ``report/*.tex`` and ``slides/*.tex`` in its checklist, and
suggests ``enb report`` when the default ones are missing or their PDF is older than the figures.

Limitations
-----------

- The ``.tex`` tables of ``enb.analysis.JointTable`` plots are not a single ``tabular`` and are left out of the report (their figure
  is included). The tables of the panels of a ``facet_by`` plot are not listed.
- ``enb report`` learns the plots from the stage scripts, up to the first computation of a table (as ``enb check``
  does): a plot declared after it is not seen, unless no script declares any (then the folders are scanned).
