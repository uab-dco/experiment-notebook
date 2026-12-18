.. include:: ./tag_definition.rst

.. _cluster_setup:

Running on several computers: ``enb run --ssh_csv``
===================================================

The stages of a project (see :doc:`running_stages`) can run on a group of computers instead of one. You list the
computers in a small CSV file and add ``--ssh_csv`` to ``enb run``; |enb| does the rest through ``ssh``, with ``ray``
inside the same container image on every computer. A cluster works **only** through ``enb run``.

What it gives you
-----------------

- **The same stages, on more computers.** The computer where you type ``enb run`` is the *head*: it runs the stage
  and decides what is computed where. The other computers (the *nodes*) join the head while the stage runs, and
  are removed when it ends.
- **Computers can come and go.** A node that is off at the start, is rebooted or loses the connection is joined again
  while the stage runs (see `Missing nodes`_), and the rows it was computing are computed again.
- **Little manual setup of the nodes**: ``ssh``, a container engine and ``sshfs``. |enb| has each node build the container
  image (or sends it, see `Building the image in the node`_), mounts the project folder and starts everything.
  The Python and the libraries of the nodes do not matter.
- **There is only one project folder**, that of the head: the nodes mount it. Results are stored there as they would
  be after a run on one computer, and running again resumes it.
- **You see every computer.** From ``-v`` the progress box has one line per computer, the
  head and each node, with its jobs, CPU, RAM, swap and disk, and the rows it computed (see :doc:`experiments`).

Requirements
------------

In the head (the computer where you run ``enb run``):

- Linux or MacOS (``ray`` is not supported on Windows), and what ``enb run`` needs anyway: podman (rootless is enough)
  or docker.
- ``ssh`` and the sftp server of openssh (package ``openssh-sftp-server``).
- ``ray`` listed in the ``dependencies.txt`` of the project, so that it is in the container image (|enb| warns that
  ``ray`` cannot be found otherwise).

In each node:

- A Linux computer you can reach with ``ssh <address>`` **without any interaction**, from the head. |enb| calls
  ssh with ``BatchMode=yes`` and passes only the address: the host name, port, user and key are what your
  ``~/.ssh/config`` says for that address (use a ``Host`` alias). If your key has a passphrase, unlock it (or your ssh
  agent) before running; |enb| never unlocks anything.
- podman (rootless is enough) or docker. By default |enb| uses the podman of the node and, if it has none, its docker;
  the ``engine`` column selects another.
- ``sshfs`` (package ``sshfs``), to mount the project of the head. With docker, also ``user_allow_other`` in
  ``/etc/fuse.conf`` (the docker daemon has to read the mount).
- The data that the project links to outside its folder, if the node needs it (see `Data in the nodes`_).
- The ray ports open between the head and the node, in both directions (see `Firewall`_).

The nodes do **not** need |enb|, Python or a copy of the project: they run the same image as the head, and |enb|
mounts the project folder of the head, read and write, with ``sshfs`` in ``~/.config/enb/mounts/<project path>/`` of
the node, which the container sees as ``/work``, as in the head. The head starts that connection, so the node does not
need to be able to ``ssh`` to the head. If the node does not have the image (or has another version of it), it builds
it itself (see `Building the image in the node`_). With ``send`` in the ``image_source`` column, |enb| sends it instead
with ``<engine> save | ssh <address> <engine> load``; the image it replaces is removed. If the ``image`` column names
an image, that image of the node is used instead and nothing is built nor sent.

The cluster CSV
---------------

The file has **one row per computer, the head included**, and the **same file can be used in every computer**, so
that you can start the run from any of them. Lines starting with ``#`` are comments. The columns are:

.. list-table::
   :header-rows: 1
   :widths: 18 82

   * - Column
     - Meaning
   * - ``address``
     - Required. What |enb| passes to ``ssh`` to reach the node (typically a ``Host`` alias of ``~/.ssh/config``). It
       may not start with ``-`` nor contain spaces. It is not used for the head, but every row needs a value: use
       any name that helps you, as it also labels the node in the progress box.
   * - ``node_ip``
     - Required. The IP address at which the other computers reach this one (for instance, that of an IP tunnel).
       It has to be an IP address, not a host name, and it cannot repeat. |enb| does not look at network interfaces
       or routes: use the address that works.
   * - ``cpu_limit``
     - Optional. How many CPUs ray may use in the node. Empty: all of them. For the head it is used unless the option
       ``--ray_head_cpus`` is given (which also allows ``0``: the head only coordinates and the nodes compute).
   * - ``datasets``
     - Optional. Which dataset entries the node may run: a regular expression searched (not anchored) in the path of
       each entry relative to the base dataset folder, with alternatives joined with ``|``
       (e.g. ``mhdc|aviris_moffett``). Or cohorts of the |enb| datasets of the script (see :doc:`basic_workflow`),
       as ``cohort:scenes`` or ``cohort:scenes|masks``: the node runs the files of those cohorts. A regular expression can start with a name and an equal sign (``lowres=^raw/low``): the boxes show that name, never the expression. Empty or ``*``:
       every entry. Put the cell between double quotes if the
       expression has commas. The head always runs every entry, so its ``datasets`` is ignored (and the file can be
       the same everywhere). With filters, at most 8 remote nodes are supported. An invalid expression stops
       ``enb run`` at startup.
   * - ``image``
     - Optional. The name of an image that already exists in the node, to be used there instead of the project image
       (which then is not sent).
   * - ``engine``
     - Optional. ``podman`` or ``docker``, the container engine of the node. Empty: the podman of the node, or its
       docker if it has no podman.
   * - ``image_source``
     - Optional. How the node gets the project image. ``build`` or empty: the node builds it (see `Building the image
       in the node`_). ``send``: the head sends its own. With ``image``, nothing is built nor sent, and ``build`` cannot
       be written.
   * - ``memory_limit``
     - Optional. The memory that the rows may use in that computer (the head too), as a percentage or fraction of its RAM
       (``85%``, ``0.85``). Over 100% lets it use its swap; ``0`` or ``off``: no limit. It is the same as a ``ram_floor`` of
       1 minus it (do not give both). Empty: what the options say. See :ref:`ram_floor`.
   * - ``ram_floor``
     - Optional. The fraction of the RAM of that computer (the head too) that is kept free: at least 0 and less than
       1, e.g. ``0.15``. One more row only starts there while that much stays available, also if ``memory_limit`` is 0
       (see :ref:`ram_floor`). Empty: what the options say. An invalid value stops ``enb run`` at startup.

**Which row is the head?** The one whose ``node_ip`` is an address of one of the network interfaces of the computer that
runs ``enb run``. If no row matches, or more than one, ``enb run`` stops and says so. The head advertises its
``node_ip`` to the nodes. The file needs at least one more row than the head.

A complete example, for three computers (replace the names and addresses by yours):

.. code-block:: text

    # One row per computer, the head included. The same file in every computer.
    address,node_ip,cpu_limit,datasets,image,engine,ram_floor
    node1,10.0.0.1,8,,,,0.2
    node2,10.0.0.2,16,"mhdc|aviris",,podman,
    node3,10.0.0.3,,,,docker,0.1

Run from ``node1`` (whose address is ``10.0.0.1``), the head runs every entry with at most 8 CPUs, ``node2`` runs only
the entries whose path matches ``mhdc`` or ``aviris`` with 16 CPUs, and ``node3`` runs everything with all its CPUs and
docker. ``node1`` keeps 20% of its RAM free and ``node3`` 10%. Run from ``node2``, the same file makes ``node2`` the head.

You can get a template with:

.. code-block:: bash

    enb install cluster-config .

which writes ``enb_cluster.csv`` in the current folder. You can edit the file with a spreadsheet, as long as you keep
it as CSV.

Running
-------

Pass the file to ``enb run``, **after the stage selector** (everything after it goes to the scripts of the stages, as
explained in :doc:`running_stages`):

.. code-block:: bash

    enb run 1 --ssh_csv cluster.csv          # stage group 1 on the cluster
    enb run --dry-run 1 --ssh_csv cluster.csv  # only show what would be run

Instead of the option you can set ``ssh_cluster_csv_path = cluster.csv`` in the ``enb.ini`` of the project (the path is
relative to the project folder), which ``enb run`` also reads; ``ssh_cluster_csv_path = None`` (or removing the option)
runs on one computer again. Beware that an ``enb.ini`` that names a file that does not exist only prints
``... is not a valid file. Setting to None instead.`` and runs on the head alone. A path given with ``--ssh_csv`` that
cannot be read is an error. Other options of |enb| are given after the stage as usual (``-vv`` for the information
level, see :doc:`command_line_interface`).

What happens
++++++++++++

1. After the image is built, and before the first stage, |enb| checks every node: it connects to it, sends the image (if it is
   set to be sent; a node that builds its image is not waited for, see below),
   mounts the project, looks for the data it needs and starts a container that reads the project and reaches the head.
   A node that does not answer (off, unreachable) is left out for the moment and the run starts without it. A node
   that answers but is set up wrong (``ssh`` refuses the connection, there is no container engine or ``sshfs``, the
   image cannot be sent, the project cannot be mounted, needed data is missing, the head cannot be reached...) **stops
   the run before the first stage**, with a message that tells what is wrong.
2. The stage starts in a container of the head, with host networking, which is the ray head.
3. At the same time, and for every node on its own, |enb| has the node build the image if needed (or sends it), mounts the project and, when the
   head accepts connections, starts the same image, with host networking, in a container of the node
   (``ray start --address <head ip>:<ray port>``). Before computing rows, the head waits for the nodes that are being
   set up (up to 5 minutes; a node that does not answer is only waited for a few seconds) and shows the nodes and CPUs
   of the cluster with ``-v``.
4. While the stage runs, |enb| joins again the nodes that are missing (see `Missing nodes`_).
5. When the stage ends, the containers of the nodes are removed and the project is unmounted. The next stage starts
   them again.

The rows are sent to the least used computer, so every node works from the start. Parallelism applies to the rows
computed by |Table| subclasses (``get_df``), as on one computer. With ``-v``, a box at the start lists the computers
with their CPUs, state and dataset filter. From ``-v`` the progress box shows one line per
computer, labeled with the hostname of the head and the ``address`` of each node, and next to it the rows that
computer computed so far. When the table is done, each line also tells its share of them, to compare the computers
(see :ref:`live-progress-and-reports`).

With ``--dry-run`` nothing is run: |enb| prints the ssh, sshfs and container commands it would run, the dataset filter of
each node (if there are filters) and the firewall commands described below.

Memory of the nodes
+++++++++++++++++++

The rows of a node wait while its memory is low, so that a computer with many CPUs and little RAM does not run out of
it (see :ref:`ram_gate`, also for the ``ram_gate_floor`` and ``ram_gate`` options). The ``ram_floor`` column gives a
computer a margin of its own, e.g., a larger one for a head that is also in use for other things.

Missing nodes
+++++++++++++

No node is required: once the run has started, the stage runs with the computers that can take part at each moment,
at least the head (unless ``--ray_head_cpus 0``, in which case the rows wait for a node).

- A node that is off or unreachable, or that breaks or turns out to be set up wrong while a stage runs, is left out
  and tried again: first after 60 seconds, a wait that doubles with each failure up to 30 minutes, and starts over
  once the node has joined. Change the first wait with ``--ray_rejoin_seconds`` (``ray_rejoin_seconds`` in an
  ``enb.ini``); ``0`` tries each node only once per stage.
- Whether a node that joined is still there is what ray tells the head: |enb| asks nothing to the node. It is also
  taken as missing if the connection that serves its project mount ends.
- A node that comes back gets everything it got the first time: image, project mount (what a reboot or a lost
  connection left mounted is unmounted first), token and a new ray container.
- The rows that were running on a lost node (or on a worker process that died, e.g. killed for using too much memory,
  also on one computer) are computed again. A row that is lost more than 3 times within 12 hours fails (see
  `Failed rows`_).
- Nothing is printed about a missing node while the stage runs. The progress box shows it: below the head, one line
  for every node of the file that is missing, with the rows it computed, its state, for how long, when it is tried
  again and the last error. This also happens with ``-v``, where the nodes that work have no line. Without ``-v``
  there is no progress box, and so nothing tells that a node is missing.

.. code-block:: text

    host-a  80 ━━━ Jobs: 4/4 ━━━ ━ CPU: 62% ─ ━ RAM: 48% ─
    node-b  60 ━━━ Jobs: 5/8 ─── ━ CPU: 70% ─ ━ RAM: 48% ─
    node-c  20 down 3m05s, retry in 42s: No route to host

The states are:

``connecting``
    Not reached yet in this run.

``joining``
    It answers, and it is being set up (sending the image can take a while).

``down``
    It cannot be reached, or it stopped being part of the cluster.

``error``
    There is something to fix: ``ssh`` refuses the connection, there is no container engine, the image cannot be sent,
    the project cannot be mounted, needed data is missing, the ray container stops at once or never joins... It is
    retried too, so it joins once fixed.

Failed rows
+++++++++++

A row fails when a column function raises an exception (or does not set its value), when a value has the wrong type
for its column (see :ref:`sec_column_types`), or when it is lost more than 3 times within 12 hours. This is so with
and without a cluster:

- The other rows are computed, in all chunks, and every good row is saved.
- The stage goes on computing its tables, but makes **no plots and no summaries** (their data would be incomplete and
  misleading). ``get_df`` returns the table without the failed rows.
- The script ends with the list of failed rows and a failing exit status, so ``enb run`` stops before the next stage.
- Running again computes only the failed rows.

A table that takes its input from a table with failed rows is not computed either: ``get_df`` returns an empty
DataFrame, nothing is stored, and the end of the script lists those tables. Other tables are computed as usual. |enb|
knows where an input comes from when it is:

- the DataFrame that ``get_df`` or ``load_saved_df`` returned, or what pandas derives from it keeping its
  ``attrs``: a selection of rows or columns, a column (``df["x"]``), a copy. This covers ``enb.SummaryTable(df)``,
  ``dataset=`` and ``target_indices=`` (also the ``files`` of experiments);
- the index of that DataFrame itself (``dataset=df.index``);
- the file properties of an experiment, or the original properties of a ``FileVersionTable``: the rows of the files
  that failed there fail too.

It does **not** know it if the script builds the input in another way (``list(df.index)``, ``df[df.x > 0].index``,
``df["x"].unique()``, a ``merge`` or ``groupby`` may also lose the mark), if a column function reads another table,
or in a later run or another script that reads what is stored. Such a table is computed from the rows that there are:
the end of the script lists the tables computed after the first failure, and you should compute again (``-f``) the
ones that depend on an incomplete one. A script can ask ``enb.tables.has_failed_rows()``.

Failures and stopping
+++++++++++++++++++++

- If the stage fails, ``enb run`` reports the status and stops, and the containers of the nodes are removed.
- To stop, press Ctrl-C once, as with one computer: the stage ends, what was already saved is kept, and the
  containers of the nodes are removed. A second Ctrl-C forces the exit. Running again resumes the work.
- Removing the containers and unmounting the project is attempted in the nodes that answer; one that does not answer
  then is left as it is (its container stops when it cannot reach the head, and the next run replaces it and unmounts
  what is left).
- Do not start two ``enb run`` of the same project at once. If a run was killed and left a container in a node
  (named ``enb-ray`` followed by the project path), the next run replaces it.

The project in the nodes
------------------------

The nodes read and write the **live project folder** of the head, through the network: there is no copy of the code
taken when the run starts, so **do not edit the scripts while a stage runs** (a node that joins later would run other
code than the rest). The containers of the nodes do not write ``__pycache__`` files in it. The nodes can write in it
(e.g., the files of a versioning table), but tables are stored by the head: do not make a column function compute a
persisted table, or several computers would write it at once.

.. warning::

    While a stage runs, ``~/.config/enb/mounts/<project path>/`` of a node **is** the project folder of the head:
    removing files there removes them in the head. |enb| never removes anything there; it only unmounts it.

Earlier versions copied the code into ``~/.config/enb/remote/`` of the nodes. Those copies are not used nor removed
anymore: delete them by hand if you wish.

Building the image in the node
------------------------------

Building the image in each node is the default (``build`` in the ``image_source`` column, or empty): the node builds
the image with its own engine, and the head only sends what it is built from, typically a few tens of MB. The node
needs internet access. With ``send``, the head sends its whole image (often several GB) over the network whenever it
changes (and the node does not need internet access):

.. code-block:: text

    address,node_ip,cpu_limit,image_source
    node1,10.0.0.1,8,
    node2,10.0.0.2,16,send

Your ``dependencies.txt`` says which packages you need, and the head decides their versions: the node does not
resolve them again. After building its own image, the head reads from it the versions of Python and of all the
packages (``pip freeze``, the ones you did not list included, ``ray`` among them) and the digest of its base image.
They are recorded in ``image_versions.json``, in the folder of the container definition of the project. The node is
sent the Containerfile (with the base image given by that digest and pip constrained to those versions),
``dependencies.txt``, the list of versions and, if |enb| is installed from source, its copy of |enb|; then it runs
``<engine> build``. The stage does not wait for a build: it starts when the nodes that have their image are checked, the progress box
shows the node as ``building`` and it joins when its image is ready. The first build takes about as long as that of the head; later ones reuse the layer cache of the
node, and nothing is built while the inputs do not change (the image is labelled with their hash). The image it
replaces is removed. The engines of the head and the node may differ (e.g., docker and podman).

The nodes that answer build their image when they are checked, before the first stage, which waits for them. A node
that was away then is built when it joins, during a stage; if the stage ends first, the build is interrupted and
starts again in the next one (the steps that had finished are in the layer cache of the node).

Once built, the Python and package versions of the node's image are compared with those of the head's. If they are
not the same, the image is not used and ``enb run`` says which ones differ. A build that fails, or that gives other
versions, is handled like any other node that cannot be set up.

What is and is not guaranteed:

- The same Python, and the same version of every Python package.
- **Not** bit-identical images: the files may differ (timestamps, compiled bytecode, how a package without a wheel is
  compiled in each node).
- The base image is the same, but what a Containerfile of yours installs with the system's package manager (e.g.,
  ``apt-get install``) is whatever is available when the node builds, and may differ from the head's.
- The node needs **internet access**, to get the base image and the packages. A package that cannot be downloaded
  anymore (e.g., removed from the index) cannot be built in the node either.
- A package that ``dependencies.txt`` gives as a URL is downloaded again from it, and only its version is compared:
  use URLs whose contents do not change (a release, or a commit, not a branch).
- The Containerfile can only use what |enb| puts in the build context (``dependencies.txt`` and ``enb_src``), and its
  ``FROM`` lines must name an image of a registry, without variables.

Data in the nodes
-----------------

Data in the project folder is read through the mount, over the network. Stages usually read big data from a folder
outside the project, which the project has as a symbolic link (for instance ``datasets/corpus1`` pointing to
``/data/corpus1``; see :doc:`running_stages`). Such a link is **resolved in the node's own filesystem**: the folder
of the node at that path is mounted in its container. So each node needs its own copy (or a mount of yours) of the
linked data that it uses. Nothing else is mounted from the head.

A node that lacks a linked folder that it needs is set up wrong. A node with a ``datasets`` filter does not need a
folder whose dataset entries all are excluded by its filter (with cohort filters, every linked folder is needed).

The same applies to ``persistence/``, ``plots/`` and ``analysis/``: inside the project they are those of the head; as
links to folders outside, the nodes resolve them in their own filesystem, so keep ``persistence/`` inside the project
if the rows read tables of earlier stages.

Firewall
--------

The ray ports must be reachable between the head and each node. They are ``--ray_port`` (``ray_port`` in an ``enb.ini``,
default 11000) and the ``--ray_port_count`` ports from it (default 1000, so 11000 to 11999): at least 6, all of them
between 1025 and 65535 and not including 4664 or 4665. ``enb run`` writes the exact commands for a ``ufw``
firewall, bound to the address of the other computer, so the ports are not open to anybody else:

.. code-block:: text

    on the head: sudo ufw allow from 10.0.0.2 to any port 11000:11999 proto tcp comment 'enb-ray'
    on node2: sudo ufw allow from 10.0.0.1 to any port 11000:11999 proto tcp comment 'enb-ray'

|enb| only prints them (at the information level, and with ``--dry-run``): you run them, once, with ``sudo``, in each
computer. With another firewall, allow the same traffic.

.. warning::

    **Do not open the ray ports to an unprotected network.** Ray authenticates the computers of the cluster with a token,
    which |enb| makes new and random for every run: the head reads it from a private file, each node receives it through ssh
    (standard input, never a command line) in a file that only its user can read, and all of them are removed when the run
    ends. Nothing is to be configured, but the token does not make the ports safe to expose. Ray's usage statistics are
    turned off in the containers.

Troubleshooting
---------------

These are the messages of |enb|, and what to do. Those about a node are shown in its line of the progress box (see
`Missing nodes`_), without its address.

``down ...: No route to host``, ``... Connection refused``, ``... Connection timed out``
    The node is off or unreachable. Nothing to do if that is expected: it joins when it is back.

``error ...: Permission denied``, ``... Host key verification failed``
    ``ssh <address> true`` does not work without interaction. Try it by hand from the head, fix the ``~/.ssh/config``
    entry or the key, or unlock your key or agent: the node joins at the next attempt.

``Neither podman nor docker can be run`` / ``The container engine <engine> cannot be run ...``
    Install one in the node (rootless podman needs no root to run), or fix the ``engine`` column.

``sshfs cannot be run`` / ``Cannot mount the project ... with sshfs`` / ``Cannot create the mount point``
    Install ``sshfs`` in the node, and check that its user can use FUSE (with docker, ``user_allow_other`` in
    ``/etc/fuse.conf``).

``Something is still mounted in ~/.config/enb/mounts/...``
    A previous mount could not be removed: unmount it in the node with ``fusermount3 -u <folder>``. Never delete what
    is inside.

``... is not in <node>: the project links to it and the node needs it``
    Put the data in the node at that path, or restrict the node with the ``datasets`` column.

``A container of <node> cannot run the image with the project mounted and reach the head``
    The message shows the output of the container. Check the `Firewall`_ if the connection to the head timed out.

``The sftp server of openssh is needed in this computer``
    Install it in the head (package ``openssh-sftp-server``).

``Cannot send the image`` or ``The image ... does not exist locally``
    The image is sent from the head; run ``enb run`` once on the head to build it, or check the disk space of the node.

``enb run: nothing was run. Fix <node> ...``
    A node is set up wrong (the messages above it tell what). Fix it, or remove it from the cluster file.

``Cannot build the image in <address>``
    The end of the output of the build tells why: often no internet access from the node, or no disk space. The build
    inputs stay in ``~/.config/enb/node_build/`` of the node, to try by hand there.

``The image built in <address> does not have the versions of the head``
    The message lists the differences, usually due to a Containerfile of yours that installs packages in some other way
    than with pip. The image is kept in the node with the tag ``enb-building`` and is not built again while the inputs
    do not change; remove it there to force a new build, or use ``send`` for that node.

``Cannot tell the registry digest of the base image``
    The base image tag of the head names a newer image than the one its image was built with, or the base is a local
    image. Build the head image again, as the message says, or use ``send``.

``The cluster file ... has no column(s) ...``, ``... has a row (...) without a value for ...``, ``Invalid node_ip ...``, ``... has the same node_ip in several rows``
    The file does not follow `The cluster CSV`_.

``This computer is not in the cluster file ...``
    No ``node_ip`` of the file is an address of this computer; the message lists the addresses of the file and those of the
    computer. Run ``enb run`` from one of the nodes, or fix the addresses (for instance, if the nodes talk through a VPN,
    use the address of the VPN interface).

``More than one row of the cluster file ... has an address of this computer``
    Two rows have addresses of this computer: leave only one.

``The cluster file ... defines no remote node``
    Besides the head, the file needs at least one more row.

``The cluster file ... is in the former format``
    The file has one of the columns ``head_ip``, ``node_interface`` or ``head_interface``. See `Moving from the former mechanism`_.

``Invalid ray ports ...`` / ``The ray ports ... include the port 4664 (or 4665), which is reserved``
    Select other ports with ``--ray_port`` and ``--ray_port_count``.

``A cluster CSV is selected ... but this script was not started by `enb run```
    You ran a stage script with ``python`` and a cluster selected (from the command line or an ``enb.ini``). Use
    ``enb run <stage> --ssh_csv <file>``, or deselect the cluster (``ssh_cluster_csv_path = None``) to use one computer.

``The ray node stopped right after starting``
    The message shows the last output of the container. Most often the node cannot reach the head (see `Firewall`_ and
    check that ``node_ip`` is reachable from the node) or has little memory.

``Invalid regular expression ... in the datasets filter of a cluster node``, ``At most 8 remote nodes are supported ...``
    Fix the ``datasets`` column.

``No node of the cluster can run the dataset entry ...``
    With ``--ray_head_cpus 0``, some dataset entry matches the ``datasets`` filter of no node, and would wait forever.

``'ray' could not be found in the path``
    Add ``ray`` to the ``dependencies.txt`` of the project and run again.

To see exactly what |enb| runs, use ``--dry-run``, and ``-v`` or ``-vv`` for more detail while it runs.

Moving from the former mechanism
--------------------------------

Earlier versions started the ray head from the script itself and mounted the project in the nodes with ``sshfs``, using
a CSV with one row per remote node and the columns ``ssh_user``, ``ssh_port``, ``local_ssh_file``, ``head_ip``,
``node_interface`` and ``head_interface``. That mechanism (including ``enb.parallel_ray.RemoteNode`` and the
option ``no_remote_mount_needed``) is gone. To move your cluster:

1. Put your stages in a project and run them with ``enb run``; add ``ray`` to ``dependencies.txt``. Scripts that are
   not started by ``enb run`` can no longer use a cluster: they stop at startup if one is selected.
2. Move the ssh user, port and key of each node to ``~/.ssh/config`` under a ``Host`` alias, and use it as ``address``.
3. Remove ``ssh_user``, ``ssh_port``, ``local_ssh_file``, ``head_ip``, ``node_interface`` and ``head_interface`` from
   the CSV, and add a row for the head with its ``node_ip``. The same file now works in every computer.
4. Nodes no longer need |enb|, Python or ``ray`` installed: only ssh, sshfs and podman or docker. The ray ports no longer
   need to be open to everybody: allow the head and the nodes to reach each other with the commands that ``enb run``
   prints.
5. Run ``enb run <stage> --ssh_csv cluster.csv`` (or set ``ssh_cluster_csv_path`` in the ``enb.ini``).
