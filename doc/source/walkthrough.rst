.. include:: ./tag_definition.rst

Walkthrough
===========

This tour takes you from installing |enb| to running a multi-stage experiment and plotting its results. Each page builds
on the previous one; the next page is always the one linked at the bottom.

|enb| is agent-friendly: experiments are plain, declarative Python scripts, stored results make every run
deterministic and resumable, and ``enb check`` verifies a project without computing anything. If an AI agent writes or
runs your experiments, see :doc:`agents`, which also offers a ready-made skill file.

#. :doc:`installation`: install the library (and, optionally, podman or docker to run projects in containers).
#. :doc:`basic_workflow`: your first experiment, a table with a few columns, computed in parallel, stored, and plotted.
#. :doc:`running_stages`: organize an experiment in numbered stage scripts and run them with ``enb run`` inside a
   container; ``enb touch`` and ``enb clean``.
#. :doc:`experiments`: experiments as a table of data samples and tasks, parameter families, memory, and chunks.
#. :doc:`analyzing_data`: histograms, scatter plots, line plots, colormaps and tables, from the columns you computed.

When you are comfortable with these, continue with :doc:`image_compression` for image sets and codecs, or consult the
reference pages: :doc:`command_line_interface`, :doc:`cluster_setup` and the :doc:`api`.

Two tours, to compare
---------------------

The tour above goes concept by concept. :doc:`walkthrough_b` is an alternative: one compression project that grows in
five short sessions (a first answer, your data in groups, your own measurements, figures for a paper, a project others
can rerun). Both are kept for now.

.. toctree::
   :hidden:
   :maxdepth: 1

   installation
   basic_workflow
   running_stages
   experiments
   analyzing_data
   walkthrough_b
