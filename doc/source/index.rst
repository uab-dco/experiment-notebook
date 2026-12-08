.. Experiment Notebook documentation master file.

.. rst-class:: enb-hidden-title

Experiment Notebook (enb) user manual
=====================================

.. raw:: html

   <div class="enb-front">
   <div class="enb-hero">
     <img class="enb-hero-logo" src="_static/frontpage/enb_logo.png" alt="enb logo">
     <div class="enb-hero-text">
       <h1>Experiment Notebook</h1>
       <p class="enb-tagline">Focus on what is new in your experiment.<br>
          <code>enb</code> deals with the repetitive stuff:</p>
       <ul class="enb-automates">
         <li><strong>Reproducible:</strong> stages run in containers, from one project folder.</li>
         <li><strong>Disseminable:</strong> results kept as Parquet, exportable to CSV and LaTeX, ready to share.</li>
         <li><strong>Plotting:</strong> figures and tables ready for publications, straight from your columns.</li>
         <li><strong>Progress monitoring:</strong> a live box with rows, speed, CPU, RAM and disk of every computer.</li>
         <li><strong>Resumable across sessions:</strong> stop, add data, run again: only what is new is computed.</li>
       </ul>
       <p class="enb-buttons">
         <a class="enb-button enb-button-main" href="installation.html">Install</a>
         <a class="enb-button" href="walkthrough.html">Walkthrough</a>
         <a class="enb-button" href="https://github.com/miguelinux314/experiment-notebook">GitHub</a>
       </p>
       <p class="enb-hero-nav">
         <a href="walkthrough.html">Walkthrough</a>
         <a href="image_compression.html">Image compression</a>
         <a href="command_line_interface.html">Command line</a>
         <a href="cluster_setup.html">Clusters</a>
         <a href="api.html">API</a>
       </p>
     </div>
   </div>
   <div class="enb-main">

.. raw:: html
   :file: _frontpage_carousel.html

.. raw:: html

   <div class="enb-glance">
     <div class="enb-glance-incremental">
       <h3>Run a part, add more, continue</h3>
       <ul>
         <li><strong>Run only what you need:</strong> one stage, or a few of your datasets.</li>
         <li><strong>Add more datasets later</strong> and run again: what was already computed is read from the
             persistence, and only the new rows are computed.</li>
         <li><strong>Add a column</strong> to your table and only that column is computed.</li>
         <li><strong>Interrupted?</strong> Run it again: it continues from what was already saved.</li>
         <li>The same holds across stages, containers and computers: the results live in your project folder.</li>
       </ul>
     </div>
     <div class="enb-glance-progress">
       <h3>Progress while it runs: two stages and one increment</h3>
       <div class="enb-scroll-x">
         <img src="_static/frontpage/live_report.gif" alt="The live progress box of enb: an experiment on 64 rows, 32 more rows added later and computed alone, then its analysis">
       </div>
     </div>
   </div>
   </div>
   </div>

.. raw:: html

   <div class="enb-cards enb-cards-4">

     <a class="enb-card" href="experiments.html">
       <svg viewBox="0 0 48 48" aria-hidden="true">
         <path d="M8 14h32M8 24h32M8 34h32" /><circle cx="14" cy="14" r="3" /><circle cx="26" cy="24" r="3" />
         <circle cx="34" cy="34" r="3" />
       </svg>
       <h2>Reproducible, persistent, disseminable</h2>
       <p>Every result is stored as it is computed and reused in the next run, by you and by whoever gets your project
          folder. <code>enb run</code> runs your stages in a container (podman or docker), also across several
          computers.</p>
     </a>

     <a class="enb-card" href="image_compression.html">
       <svg viewBox="0 0 48 48" aria-hidden="true">
         <rect x="6" y="10" width="36" height="28" rx="3" /><path d="M6 32l10-10 8 8 6-6 12 12" /><circle cx="32" cy="19" r="3" />
       </svg>
       <h2>Flexible, with image compression in focus</h2>
       <p>A table, a few Python methods, any experiment. Image sets, lossless and lossy codecs, distortion metrics
          and plugins for external codecs come ready to use.</p>
     </a>

     <a class="enb-card" href="analyzing_data.html">
       <svg viewBox="0 0 48 48" aria-hidden="true">
         <path d="M6 40h36M6 40V8" /><rect x="12" y="24" width="6" height="16" /><rect x="22" y="14" width="6" height="26" />
         <rect x="32" y="20" width="6" height="20" />
       </svg>
       <h2>Automatic plotting and stages</h2>
       <p>Columns in, figures and tables out: histograms, scatter and line plots, colormaps, all drawn in one parallel
          batch. Split the work into stages that <code>enb run</code> runs one after the other.</p>
     </a>

     <a class="enb-card" href="experiments.html#live-progress-and-reports">
       <svg viewBox="0 0 48 48" aria-hidden="true">
         <rect x="5" y="9" width="38" height="30" rx="3" /><path d="M10 28h8l4-10 6 14 4-8h6" />
       </svg>
       <h2>Live reports</h2>
       <p>While it computes, <code>enb</code> shows the rows done, the speed and the time left, and the jobs, CPU, RAM,
          swap and disk of every computer.</p>
     </a>

   </div>


.. rst-class:: enb-section

Where to start
--------------

**Walkthrough.** A guided tour, step by step: :doc:`installation`, your :doc:`first experiment <basic_workflow>`,
:doc:`running a project in stages <running_stages>`, :doc:`custom experiments <experiments>` and
:doc:`analyzing the data <analyzing_data>`. Start with the :doc:`walkthrough`.

**Image processing and compression.** The main use case of ``enb``: image sets, lossless and lossy codecs,
distortion metrics, plugins for external codecs, and how to add your own. See :doc:`image_compression`.

**Reference.** The :doc:`command line <command_line_interface>`, :doc:`running on several computers <cluster_setup>`,
the :doc:`API <api>` and the :doc:`credits <thanks>`.

.. program-output:: bash ../decolorize_enb_version.sh

.. rst-class:: enb-section

Built on well-known tools
-------------------------

No prior knowledge of them is required, but you will meet them:

* ``pandas``: the tables. Your experiment is a table whose columns are Python methods.
* ``numpy``: the arrays, e.g. the images and signals your columns read.
* **Apache Parquet** (through ``pyarrow``): the persistence format. Each table is stored as blocks in a ``.parquet``
  folder inside your project, readable by any tool that reads Parquet, and exportable to CSV with ``enb csv``.
* ``matplotlib``: all figures, with ready-made style files for papers, columns and slides.
* ``rich``: the live progress box and the styled command-line help.
* ``pathos``: parallel computation in several processes of one computer.
* ``ray`` (optional): parallel computation across computers.
* ``podman`` or ``docker`` (optional): the containers in which ``enb run`` runs your stages.
* ``scipy``: the statistics shown in the analyses.
* ``psutil``: the monitoring of CPU, RAM, swap and disk shown in the progress box.

Multi-computer parallelization needs Linux or MacOS, see :doc:`cluster_setup`.
The code is on `the enb github page <https://github.com/miguelinux314/experiment-notebook>`_.

.. toctree::
   :hidden:
   :maxdepth: 2
   :caption: Walkthrough

   walkthrough

.. toctree::
   :hidden:
   :maxdepth: 2
   :caption: Image processing and compression

   image_compression

.. toctree::
   :hidden:
   :maxdepth: 1
   :caption: Reference

   command_line_interface
   cluster_setup
   api
   thanks
