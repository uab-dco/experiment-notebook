.. _image_compression_codecs:
.. Available image compression codecs

.. include:: ./tag_definition.rst

Using existing image compression codecs
=======================================

The |enb| library offers a set of codecs that can be installed 
    * via the `enb install` command-line interface (CLI).
    * via the :meth:`enb.plugins.install` method within your scripts via 

Installation via enb install
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
In the CLI, you can list the available codecs by performing a search among all available plugins:

.. code-block:: bash

    enb install --list compression

And then, for instance to install the `zip` plugin one can simply run:

.. code-block:: bash

    enb install zip installation_folder

Installation via :meth:`enb.plugins.install`
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

You can add a line like the following to your script so that it automatically
installs and imports a plugin

.. code-block:: python
    
    enb.plugins.install("huffman")
    
.. autofunction:: enb.plugins.install
    :noindex:


Codec availability
~~~~~~~~~~~~~~~~~~

Different codecs are available for different data types and bit depths. The `test-codecs` plugin installs all the
compression plugins and checks, for every codec and for many data types (bit depth, signedness, endianness and number
of bands), whether it works and whether it is lossless:

.. code-block:: bash

    enb install test-codecs tc --include_privative_codecs=True

and then run the `test_all_codecs.py` script, e.g., with:

.. code-block:: bash

    python tc/test_all_codecs.py

The results are split in two parts:

* **Public codecs**: their sources or binaries are distributed with |enb|, or they come from the Python or system
  libraries.
* **Privative codecs**: they need external downloads (their binaries or sources are not distributed with |enb|),
  and installing them may fail on your platform. Use ``--include_privative_codecs=False`` to leave them out.

There is one figure for each part. The codecs that are not available for any data type (e.g., because a
third-party tool is missing on your system) are not drawn: they are listed, with the first line of their error, in
``tc/output/test_all_codecs/never_available.txt``, next to the figures.

.. note:: This command will take a relatively long time to complete, as it will test
	all codecs on all data types.

A snapshot of the output follows (the figures of the public and of the privative codecs).

.. figure:: _static/test_codecs/public.png

   Public codecs.

.. figure:: _static/test_codecs/privative.png

   Privative codecs.
