.. Experiment Notebook documentation master file.

.. rst-class:: enb-hidden-title

Experiment Notebook (enb) user manual
=====================================

.. raw:: html

   <div class="enb-front">
   <div class="enb-left">
   <div class="enb-hero">
     <a class="enb-hero-link" href="index.html" title="Front page"><img class="enb-hero-logo" src="_static/frontpage/enb_logo.png" alt="enb logo"></a>
     <h1>Experiment NoteBook<sup>*</sup></h1>
     <p class="enb-tagline">Reproducible parallel computer experiments</p>
     <div class="enb-features" role="tablist">
       <button type="button" class="enb-feature enb-feature-active" data-panel="reproducible"><strong>Reproducible</strong><span>containers, multiplatform, standard formats</span></button>
       <button type="button" class="enb-feature" data-panel="reports"><strong>Easy result reporting</strong><span>plots and tables embedded in documents</span></button>
       <button type="button" class="enb-feature" data-panel="flexible"><strong>Flexible</strong><span>any computer-based experiment</span></button>
       <button type="button" class="enb-feature" data-panel="fast"><strong>Fast &amp; self-calibrating</strong><span>parallel by default, on one computer or a cluster</span></button>
       <button type="button" class="enb-feature" data-panel="multisession"><strong>Multisession</strong><span>append results across multiple runs</span></button>
     </div>
     <p class="enb-buttons">
       <a class="enb-button enb-button-main" href="installation.html">Install <span class="enb-os"><i class="fa fa-linux" title="Linux: supported, tested on every change"></i><i class="fa fa-apple" title="macOS: tested in CI"></i><i class="fa fa-windows" title="Windows: tested in CI"></i></span></a>
       <a class="enb-button" href="showcase.html">Get started</a>
       <a class="enb-button" href="walkthrough.html">User/agent manual</a>
     </p>
     <span class="enb-not-jupyter">*not a Jupyter notebook</span>
   </div>
   <div class="enb-developed-at">
     <span class="enb-maintained">Maintained by the <a href="https://dco.uab.cat/">Data Compression Observatory</a> - DEIC - UAB</span>
     <a href="https://www.uab.cat" title="Universitat Autònoma de Barcelona"><img class="enb-logo-uab" src="_static/frontpage/logo_uab.png" alt="Universitat Autònoma de Barcelona"></a>
     <a href="https://deic.uab.cat" title="Departament d'Enginyeria de la Informació i de les Comunicacions (DEIC)"><img class="enb-logo-deic" src="_static/frontpage/logo_deic_box.png" alt="DEIC"></a>
   </div>
   </div>
   <div class="enb-main">

.. raw:: html
   :file: _frontpage_carousel.html

.. raw:: html

   </div>
   </div>

.. toctree::
   :hidden:
   :maxdepth: 2
   :caption: Getting started

   showcase
   getting_started

.. toctree::
   :hidden:
   :maxdepth: 2
   :caption: Manual

   walkthrough
   agents
   reports

.. toctree::
   :hidden:
   :maxdepth: 2
   :caption: Image processing and compression

   image_compression
   lossless_compression_example
   lossy_compression_example
   image_compression_plugins
   defining_new_compressors
   image_manipulation
   data_curation

.. toctree::
   :hidden:
   :maxdepth: 1
   :caption: Reference

   command_line_interface
   cluster_setup
   native_code
   api
   whats_new
   authorship
   thanks
