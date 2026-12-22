.. installation

Installation
============

.. rubric:: In one minute (works most of the time)

.. code-block:: bash

   python3 -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
   pip install enb
   enb install --list                                      # the codecs and templates you can add

Needs Python 3.10 or newer. If something goes wrong, or you need a container engine or a compiler, read on.

This page provides help on how to install `enb` in a single computer.

.. tip:: `enb` is agent-friendly (plain Python, declarative experiments, deterministic persistence, ``enb check``).
   To let an AI agent set up and run your experiments, give it the skill file described in :doc:`agents`
   (``enb install agent-skill .``).

Before you install: your working environment
--------------------------------------------

* **Python 3.10 or newer**, with ``pip``. Check it with ``python3 --version``.
* **A virtual environment per project** keeps `enb` and its dependencies apart from the system's Python:
  ``python3 -m venv .venv`` and then ``source .venv/bin/activate`` (Windows: ``.venv\\Scripts\\activate``).
* **A container engine** (podman or docker), only to run stages with ``enb run``: it builds the container that
  runs your project in a reproducible environment. Plain ``python my_script.py`` does not need it.
* **LaTeX and pandoc**, only to build the reports and slides of ``enb report`` on the machine; without them, those
  documents are built in a shared container (podman or docker), see :doc:`reports`.
* **A compiler** (``make``, ``cmake``, ``gcc``), only for the plugins that build third-party codecs.
* **Platforms.** Linux is the supported platform. On macOS and Windows the core works, see :ref:`platforms`.

.. _platforms:

Platforms: what works where
---------------------------

**Linux** is where enb is developed and where everything works.

**macOS and Windows** support the core: tables and experiments run in parallel, their persistence, the plots and LaTeX
tables of the analyzers, CSV export, and new projects (``enb init``) with their stages run by ``python``. The tests of
that core (``test/test_platform.py`` and ``test/test_core.py``) run on the three systems on GitHub Actions
(``.github/workflows/tests.yml``). The rest of the test battery runs there too, but on macOS and Windows its failures
are only reported.

.. list-table::
   :header-rows: 1
   :widths: 34 16 25 25

   * - Feature
     - Linux
     - macOS
     - Windows
   * - Tables, experiments, persistence, plots, CSV
     - yes
     - yes
     - yes
   * - Time and memory of external codecs
     - yes (GNU ``time``)
     - yes (``gtime`` if installed, else built in)
     - yes (built in; the memory is the committed one)
   * - Holding rows back so that they fit in the RAM
     - yes
     - approximate (no shared-memory or cgroup accounting)
     - approximate
   * - PDF reports and slides
     - yes
     - with LaTeX installed, or a container engine
     - with LaTeX installed, or a container engine
   * - ``enb run`` (stages in a container)
     - yes
     - not tested
     - not tested
   * - Plugins that compile third-party codecs
     - yes
     - some, with a compiler (not tested)
     - not supported
   * - Clusters (``--ssh_csv``, ray)
     - yes
     - not tested
     - not supported

Terminals whose fonts have few characters (the Linux console, the old Windows console) get a plainer drawing of the
same boxes: ``enb`` detects them, and the environment variable ``ENB_GLYPHS`` says it where it cannot (``full``,
``basic`` or ``ascii``; e.g., ``ENB_GLYPHS=basic`` in ``tmux`` on the Linux console).

In your scripts, keep what runs the experiment under ``if __name__ == "__main__":``: Windows starts the processes of the
pool by importing the script again, and each of them takes a few seconds to start. For the same reason, what a script
changes at run time in the classes and variables of its modules (a class attribute set after the import, a ``mock.patch``)
is not seen by those processes on Windows; the options of ``enb`` are, as they are sent with each row.

Instructions are provided for:

* Linux
* Mac OS, Windows
* RaspberryOS (Raspberry Pi)

If you want to set up a cluster of multiple computers for distributed
execution of your experiments, see :doc:`cluster_setup`.

Linux
-----

Basic installation
^^^^^^^^^^^^^^^^^^

The `enb` library and all its dependencies are available by default in most Linux distributions.

You may install it easily with pip,

.. code-block:: bash

   pip install enb

.. note::

    You might need to call the following instead if you are not using a virtual environment or
    and you don't have root privileges:

    .. code-block:: bash

          pip install enb --user

Plugin installation
^^^^^^^^^^^^^^^^^^^

The `enb` library comes with many installable plugins and project templates.
After you complete the basic installation of `enb`, you can use its command line interface
to install them (see :doc:`command_line_interface` for more details).

In several cases, plugins consist of source code that needs to be compiled before using the plugin.
Therefore, you might need to install tools such as `make`, `cmake`, `gcc`, `g++`, etc.
In Debian-based systems like Ubuntu, you might want to install `build-essential` and `cmake`, which allow
the compilation of most plugins:

.. code-block:: bash

    sudo apt install build-essential cmake

Additional information on plugins specific for image compression is provided in :doc:`image_compression_plugins`.

Cluster installation
^^^^^^^^^^^^^^^^^^^^

Running on several computers is done with ``enb run --ssh_csv`` (see :doc:`cluster_setup`): the requirements of each
computer, and what to do when one of them is missing, are listed there.


Windows and MacOS
-----------------

Installation of `enb` for Windows and MacOS can be performed via pip:

.. code-block:: python

    pip install enb

You might need to install `python` and the `pip` system manually. The following related (external) resources
might be of help:

* `Python installer download <https://www.python.org/downloads/>`_
* `Creation of virtual environments on Windows <https://docs.python.org/3/library/venv.html>`_
* `Python installation and virtual environment setup on MacOS <https://sourabhbajaj.com/mac-setup/Python/virtualenv.html>`_

To install some of the plugins available in `enb`, you may need additional tools such as `make`, `cmake`, `gcc`, etc:
In MacOS, you might want to use Homebrew (`https://brew.sh/`) and/or `xcode-select --install`.


Raspberry Pi
------------
Installation on RaspberryOS is identical to that of other Linux distributions, but requires manual installation
of some packages.

It is recommended to install the system versions of the following packages:

.. code-block:: bash

   sudo apt install python3-{matplotlib,scipy,numpy,pandas,pyarrow}

And then configure a virtual environment with the `--system-site-packages` flag, e.g.,

.. code-block:: bash

    python -m venv --system-site-packages ~/venv

.. note::

    You might need to install specific versions of some packages. For instance, if you get the following error:

    .. code-block:: text

        ImportError: Pandas requires version '3.0.0' or newer of 'jinja2' (version '2.11.3' currently installed).

    Then you may need to run

    .. code-block:: bash

        pip install --force jinja2==3.0.0


Sources and development version
-------------------------------

.. note:: You may safely skip this section unless you intend to study or develop `enb`.

To get the latest version of enb, you can clone `enb` with

.. code-block:: bash

    git clone https://github.com/uab-dco/experiment-notebook.git
    cd experiment-notebook.git

You can access the development version with

.. code-block:: bash

    git clone https://github.com/uab-dco/experiment-notebook.git
    cd experiment-notebook.git
    git checkout dev

.. note:: You can clone only the last commit and avoid a bulky download by using istead:

    .. code-block:: bash

    	git clone --depth=1 -b dev https://github.com/uab-dco/experiment-notebook.git

You can install a symbolic link to your local copy of the code (for whichever
branch is checked out) with

.. code-block:: bash

    git clone https://github.com/uab-dco/experiment-notebook.git
    cd experiment-notebook.git
    pip install -e .

To update your repository, simply go into your `experiment-notebook.git` folder and type

.. code-block:: bash

    git pull

Feel free to `submit pull_requests <https://github.com/uab-dco/experiment-notebook/pulls>`_
for your desired contributions.

.. warning::

    The development version is discouraged for inexperienced users.
    These are advised to employ the latest stable version.
    Don't forget to report in github any bugs you would like removed.
