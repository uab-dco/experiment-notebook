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
         <a class="enb-button" href="walkthrough.html">Walkthrough</a>
         <a class="enb-button" href="https://github.com/miguelinux314/experiment-notebook">GitHub</a>
       </p>
     </div>
   </div>

   <h2 class="enb-section">At a glance</h2>

   <div class="enb-glance">
     <div class="enb-glance-code">
       <h3>A few lines of code</h3>
   <div class="highlight"><pre><span></span><span class="kn">import</span> <span class="nn">glob</span>
   <span class="kn">import</span> <span class="nn">enb</span>
   
   
   <span class="k">class</span> <span class="nc">WikiTable</span><span class="p">(</span><span class="n">enb</span><span class="o">.</span><span class="n">atable</span><span class="o">.</span><span class="n">ATable</span><span class="p">):</span>
       <span class="k">def</span> <span class="nf">column_line_count</span><span class="p">(</span><span class="bp">self</span><span class="p">,</span> <span class="n">file_path</span><span class="p">,</span> <span class="n">row</span><span class="p">):</span>
           <span class="k">with</span> <span class="nb">open</span><span class="p">(</span><span class="n">file_path</span><span class="p">)</span> <span class="k">as</span> <span class="n">file</span><span class="p">:</span>
               <span class="k">return</span> <span class="nb">sum</span><span class="p">(</span><span class="mi">1</span> <span class="k">for</span> <span class="n">line</span> <span class="ow">in</span> <span class="n">file</span><span class="p">)</span>
   
       <span class="k">def</span> <span class="nf">column_word_count</span><span class="p">(</span><span class="bp">self</span><span class="p">,</span> <span class="n">file_path</span><span class="p">,</span> <span class="n">row</span><span class="p">):</span>
           <span class="k">with</span> <span class="nb">open</span><span class="p">(</span><span class="n">file_path</span><span class="p">)</span> <span class="k">as</span> <span class="n">file</span><span class="p">:</span>
               <span class="k">return</span> <span class="nb">len</span><span class="p">(</span><span class="n">file</span><span class="o">.</span><span class="n">read</span><span class="p">()</span><span class="o">.</span><span class="n">split</span><span class="p">())</span>
   
   
   <span class="k">if</span> <span class="vm">__name__</span> <span class="o">==</span> <span class="s2">&quot;__main__&quot;</span><span class="p">:</span>
       <span class="n">paths</span> <span class="o">=</span> <span class="n">glob</span><span class="o">.</span><span class="n">glob</span><span class="p">(</span><span class="s2">&quot;data/wiki/*.txt&quot;</span><span class="p">)</span>
       <span class="n">df</span> <span class="o">=</span> <span class="n">WikiTable</span><span class="p">()</span><span class="o">.</span><span class="n">get_df</span><span class="p">(</span><span class="n">target_indices</span><span class="o">=</span><span class="n">paths</span><span class="p">)</span>
       <span class="n">enb</span><span class="o">.</span><span class="n">aanalysis</span><span class="o">.</span><span class="n">TwoNumericAnalyzer</span><span class="p">()</span><span class="o">.</span><span class="n">get_df</span><span class="p">(</span>
           <span class="n">full_df</span><span class="o">=</span><span class="n">df</span><span class="p">,</span>
           <span class="n">target_columns</span><span class="o">=</span><span class="p">[(</span><span class="s2">&quot;line_count&quot;</span><span class="p">,</span> <span class="s2">&quot;word_count&quot;</span><span class="p">)])</span>
   </pre></div>
       <p>Columns are plain methods; <code>enb</code> computes them in parallel, stores them, and plots them.
          Run the stages of a project with <code>enb run</code>.</p>
     </div>
     <div class="enb-glance-out">
       <h3>Figures out</h3>
       <div class="enb-carousel">
         <div class="enb-slides">
         <figure>
           <img src="_static/frontpage/gallery/histogram.png" alt="Histograms by group" loading="lazy">
           <figcaption>Histograms by group <span>(ScalarNumericAnalyzer)</span></figcaption>
         </figure>
         <figure>
           <img src="_static/frontpage/gallery/scatter.png" alt="Scatter plot with linear regressions" loading="lazy">
           <figcaption>Scatter plot with linear regressions <span>(TwoNumericAnalyzer)</span></figcaption>
         </figure>
         <figure>
           <img src="_static/frontpage/gallery/boxplot.png" alt="Boxplots with the individual samples" loading="lazy">
           <figcaption>Boxplots with the individual samples <span>(ScalarNumericAnalyzer)</span></figcaption>
         </figure>
         <figure>
           <img src="_static/frontpage/gallery/colormap.png" alt="Colormap of a 2D function" loading="lazy">
           <figcaption>Colormap of a 2D function <span>(ScalarNumeric2DAnalyzer)</span></figcaption>
         </figure>
         <figure>
           <img src="_static/frontpage/gallery/line.png" alt="Lines against a reference group" loading="lazy">
           <figcaption>Lines against a reference group <span>(TwoNumericAnalyzer)</span></figcaption>
         </figure>
         <figure>
           <img src="_static/frontpage/gallery/dict.png" alt="Dictionary-valued columns (HEVC mode counts)" loading="lazy">
           <figcaption>Dictionary-valued columns (HEVC mode counts) <span>(DictNumericAnalyzer)</span></figcaption>
         </figure>
         </div>
         <button type="button" class="enb-prev" aria-label="Previous figure">&#10094;</button>
         <button type="button" class="enb-next" aria-label="Next figure">&#10095;</button>
         <div class="enb-dots"></div>
       </div>
       <p>Plots and <code>.csv</code>/<code>.tex</code> tables, ready for publications. Example data: the Iris data set and
          small test functions.</p>
     </div>
     <div class="enb-glance-progress">
       <h3>Progress while it runs</h3>
       <div class="enb-scroll-x">
         <img src="_static/frontpage/live_report.gif" alt="The live progress box of enb with two computers, animated">
       </div>
     </div>
   </div>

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

* ``pandas`` and ``numpy``: tables and arrays. Your experiment is a table whose columns are Python methods.
* **Apache Parquet** (through ``pyarrow``): the persistence format. Each table is stored as blocks in a ``.parquet``
  folder inside your project, readable by any tool that reads Parquet, and exportable to CSV with ``enb csv``.
* ``matplotlib``: all figures, with ready-made style files for papers, columns and slides.
* ``rich``: the live progress box and the styled command-line help.
* ``pathos``: parallel computation in several processes. ``ray`` (optional): parallel computation across computers.
* ``podman`` or ``docker`` (optional): the containers in which ``enb run`` runs your stages.
* ``scipy`` and ``psutil``: statistics, and the monitoring of CPU, RAM, swap and disk shown in the progress box.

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
