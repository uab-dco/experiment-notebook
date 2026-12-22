.. include:: ./tag_definition.rst

The `enb` command-line tools
============================

|enb| is friendly with the command line interface (CLI). Two main ways of using the CLI
with enb:

- Using the `enb` program from the command line
- Setting the values of |options| from the command line when invoking your enb-using scripts.

Each way is explored in the following sections


The `enb` program
-----------------

If you installed `enb`, most likely you can run `enb` from your command line and access its main CLI.
An example output of running `enb help` (to display usage help) is shown next:

.. program-output:: enb help

Commands for projects
+++++++++++++++++++++

.. code-block:: bash

    enb init my_experiment      # start a project: two stages, report/results and report/slides to complete
    enb check                   # every stage in check mode: datasets, stored rows, plots and reports, computing nothing
    enb run -v                  # every stage in order, in a container, then the reports whose inputs changed
    enb report                  # the reports of report/<name>/ and their state; enb report -h for new, build, list, ...
    enb csv                     # export the stored tables (output/persistence/) as CSV files
    enb clean                   # remove what enb run keeps for the project outside it

Each command has its help (``enb run -h``, ``enb report new -h``, ...). They are described in :doc:`running_stages`
(``init``, ``run``, ``touch``, ``clean``) and :doc:`reports` (``report``). Ctrl-C ends any of them with one line and
status 130.


Listing available plugins and templates
+++++++++++++++++++++++++++++++++++++++

The |enb| library comes packed with several plugins and templates. To access them, use `enb install`.
In particular, `enb install -h` shows all available options.

Use `enb install --list` to see the categories of the available plugins and templates and how many each has.
Add a category or any other word to list the matching ones (e.g., `enb install --list compression`), `-v` to list
the plugins of every category, and `-vv` for more details (authors, URLs, ...).

.. program-output:: bash ../decolorize_plugin_list.sh

Plugin and template installation
+++++++++++++++++++++++++++++++++++++++

To install a plugin or template, use the following syntax

.. code-block:: bash

    enb install <plugin-name> <destination-folder>

For example, `enb install zip ./codecs/zip_codecs` should produce something similar to:


.. code-block:: text

    Installing zip into [...]/codecs/zip_codecs...
    Building zip into [...]/codecs/zip_codecs...
    Plugin 'zip' successfully installed into './codecs/zip_codecs'.

.. note:: You can add calls to the :meth:`enb.plugins.install` method within your scripts
   to automatically install (unless already installed) and import a plugin, e.g.,
    
    .. code-block:: python

        enb.plugins.install("zip")
        
    .. autofunction:: enb.plugins.install
        :noindex:

CLI with scripts using `enb`
----------------------------

If your script includes `import enb`, then you can pass `--option=value` arguments when invoking
it to set the values of |options|.

In addition, to get a list of all of all available options, you can run your script with the `-h`
options. An example option of this is shown next:

.. program-output:: python ../../enb/plugins/template_basic_workflow_example/basic_workflow.py -h

.. note:: `*.ini` files in the project root are searched for to look for default values for the
  attributes of |options|. You can copy and modify the default enb.ini template to your project
  if you would like to use file-based configuration.

  The value of an option is the first of: the command line; the `[enb.config.options]` section of the `*.ini` files
  (the project's, then those given with `--ini` or listed in `extra_ini_paths`, override the user's
  `~/.config/enb/enb.ini`, which overrides the one installed with enb); the default that enb computes from the
  script's location (e.g., `output/<script>`, `output/persistence`, `bin/`). A key set to `None` in an ini file also means
  the computed default. This holds for every option, including `plot_dir`, `analysis_dir`, `base_tmp_dir`,
  `external_bin_base_dir`, `project_root` and `extra_ini_paths`. Relative paths are relative to the project root
  (by default, the script's folder, which is also the working dir). Booleans accept
  `true/false`, `yes/no`, `on/off` and `1/0` in any case; a wrong value, or a misspelled option name, is reported
  naming the file, the key and the value.

  Options are matched by their full name: an argument of your own script such as `--plot` is never taken as an
  abbreviation of `--plot_dir`. `selected_log_level` is the level shown by default, and each `-v` shows one more
  level.

.. note:: You can also modify |options| in your code as in `enb.config.options.verbose = 5`.
  If you do, this is applied after the CLI parameter recognition, and therefore overwrites
  any values set via `--option=value`.


A set of predefined parameters are available in `enb.config.options`, the single instance
of the :class:`enb.config.AllOptions` class.
When running a script that import enb.config, "-h" can be passed as argument to show
a help message with all available options.


All these options (whether provided via the CLI or not) can be read and/or changed with code like the following:

.. code-block:: python

    from enb.config import options
    print(f"Verbose level: {options.verbose}")

