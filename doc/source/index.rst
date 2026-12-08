.. Experiment Notebook documentation master file.

.. rst-class:: enb-hidden-title

Experiment Notebook (enb) user manual
=====================================

.. raw:: html

   <div class="enb-hero">
     <img class="enb-hero-logo" src="_static/frontpage/enb_logo.png" alt="enb logo">
     <div class="enb-hero-text">
       <h1>Experiment Notebook</h1>
       <p class="enb-tagline">Focus on what is new in your experiment.<br>
          <code>enb</code> deals with the repetitive stuff.</p>
       <p class="enb-buttons">
         <a class="enb-button enb-button-main" href="installation.html">Install</a>
         <a class="enb-button" href="basic_workflow.html">Tutorial</a>
         <a class="enb-button" href="https://github.com/miguelinux314/experiment-notebook">GitHub</a>
       </p>
     </div>
   </div>

   <div class="enb-cards">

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

     <a class="enb-card enb-card-wide" href="experiments.html">
       <svg viewBox="0 0 48 48" aria-hidden="true">
         <rect x="5" y="9" width="38" height="30" rx="3" /><path d="M10 28h8l4-10 6 14 4-8h6" />
       </svg>
       <h2>Live reports</h2>
       <p>While it computes, <code>enb</code> shows the rows done, the speed and the time left, and the jobs, CPU, RAM,
          swap and disk of every computer.</p>
       <img src="_static/frontpage/live_report.gif" alt="The live progress box of enb with two computers, animated">
     </a>

   </div>

   <p class="enb-index">
     <a href="installation.html">Installation</a>
     <a href="basic_workflow.html">Basic workflow</a>
     <a href="experiments.html">Experiments</a>
     <a href="analyzing_data.html">Analyzing data</a>
     <a href="data_curation.html">Data curation</a>
     <a href="image_compression.html">Image compression</a>
     <a href="command_line_interface.html">Command line</a>
     <a href="cluster_setup.html">Clusters</a>
     <a href="api.html">API</a>
   </p>

.. program-output:: bash ../decolorize_enb_version.sh

``enb`` is based on well-known python libraries such as ``pandas`` and ``matplotlib``; no prior knowledge of
them is required. Multi-computer parallelization needs Linux or MacOS, see :doc:`cluster_setup`.
The code is on `the enb github page <https://github.com/miguelinux314/experiment-notebook>`_.

.. toctree::
   :hidden:
   :maxdepth: 1
   :caption: Documentation contents:

   installation
   basic_workflow
   running_stages
   experiments
   analyzing_data
   data_curation
   image_compression
   command_line_interface
   cluster_setup
   api
   thanks
