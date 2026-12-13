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
  while the stage runs (see `Missing nodes`_).
- **No manual setup of the nodes** besides ``ssh`` and a container engine: |enb| sends the container image, copies the
  code of the project and starts everything. The Python and the libraries of the nodes do not matter.
- **Results stay in the project folder of the head.** Only the head writes ``persistence/``, ``plots/`` and
  ``analysis/``, so the project is as it would be after a run on one computer, and running again resumes it.
- **You see every computer.** With the information level (``-vv``) the progress box has one line per computer, the
  head and each node, with its jobs, CPU, RAM, swap and disk, and the rows it computed (see :doc:`experiments`).

Requirements
------------

In the head (the computer where you run ``enb run``):

- Linux or MacOS (``ray`` is not supported on Windows), and what ``enb run`` needs anyway: podman (rootless is enough)
  or docker.
- ``ssh`` and ``rsync``.
- ``ray`` listed in the ``dependencies.txt`` of the project, so that it is in the container image (|enb| warns that
  ``ray`` cannot be found otherwise).
- Only if some data has to be mounted in the nodes (see `Data in the nodes`_): ``dpipe`` (package ``vde2``) and
  the sftp server of openssh.

In each node:

- A Linux computer you can reach with ``ssh <address>`` **without any interaction**, from the head. |enb| calls
  ssh with ``BatchMode=yes`` and passes only the address: the host name, port, user and key are what your
  ``~/.ssh/config`` says for that address (use a ``Host`` alias). If your key has a passphrase, unlock it (or your ssh
  agent) before running; |enb| never unlocks anything.
- ``rsync`` (to receive the code of the project).
- podman (rootless is enough) or docker. By default |enb| uses the podman of the node and, if it has none, its docker;
  the ``engine`` column selects another.
- ``sshfs`` (package ``sshfs``), only for the read-only mounts of `Data in the nodes`_.
- The ray ports open between the head and the node, in both directions (see `Firewall`_).

The nodes do **not** need |enb|, Python, the datasets (see below) or the project in any particular place: they run the
same image as the head, and |enb| copies the code of the project, without ``.git``, ``run/``, ``persistence/``,
``plots/`` and ``analysis/``, into ``~/.config/enb/remote/<project path>/`` of the node, which the container sees as
``/work``, as in the head. If the node does not have the image (or has another version of it), |enb| sends it with
``<engine> save | ssh <address> <engine> load``; the image it replaces is removed. If the ``image`` column names an
image, that image of the node is used instead and nothing is sent.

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
       as ``cohort:scenes`` or ``cohort:scenes|masks``: the node runs the files of those cohorts. Empty or ``*``:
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

**Which row is the head?** The one whose ``node_ip`` is an address of one of the network interfaces of the computer that
runs ``enb run``. If no row matches, or more than one, ``enb run`` stops and says so. The head advertises its
``node_ip`` to the nodes. The file needs at least one more row than the head.

A complete example, for three computers (replace the names and addresses by yours):

.. code-block:: text

    # One row per computer, the head included. The same file in every computer.
    address,node_ip,cpu_limit,datasets,image,engine
    node1,10.0.0.1,8,,,
    node2,10.0.0.2,16,"mhdc|aviris",,podman
    node3,10.0.0.3,,,,docker

Run from ``node1`` (whose address is ``10.0.0.1``), the head runs every entry with at most 8 CPUs, ``node2`` runs only
the entries whose path matches ``mhdc`` or ``aviris`` with 16 CPUs, and ``node3`` runs everything with all its CPUs and
docker. Run from ``node2``, the same file makes ``node2`` the head.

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

1. The stage starts in a container of the head, with host networking, which is the ray head.
2. At the same time, and for every node on its own, |enb| checks it (``ssh <address> true`` and the container engine),
   sends the image if needed and copies the code of the project.
3. When the head accepts connections, |enb| mounts the data that the node lacks and starts the same image, with host
   networking, in a container of the node (``ray start --address <head ip>:<ray port>``). Before computing rows, the
   head waits for the nodes that are being set up (up to 5 minutes; a node that does not answer is only waited for a
   few seconds) and shows the nodes and CPUs of the cluster with ``-v``.
4. While the stage runs, |enb| watches the nodes and joins again those that are missing (see `Missing nodes`_).
5. When the stage ends, the containers of the nodes are removed. The next stage starts them again.

The rows are sent to the least used computer, so every node works from the start. Parallelism applies to the rows
computed by |Table| subclasses (``get_df``), as on one computer. With ``-v``, a box at the start lists the computers
with their CPUs, state and dataset filter. With ``-vv`` the progress box shows one line per
computer, labeled with the hostname of the head and the ``address`` of each node. When the table is done, each line
tells how many rows that computer computed and its share, to compare the computers (see
:ref:`live-progress-and-reports`).

With ``--dry-run`` nothing is run: |enb| prints the ssh, rsync and container commands it would run, the dataset filter of
each node (if there are filters) and the firewall commands described below.

Missing nodes
+++++++++++++

No node is required: the stage runs with the computers that can take part at each moment, at least the head (unless
``--ray_head_cpus 0``, in which case the rows wait for a node).

- A node that is off, unreachable or cannot be set up does not stop ``enb run``. While the stage runs, it is tried
  again every 60 seconds: change it with ``--ray_rejoin_seconds`` (``ray_rejoin_seconds`` in an ``enb.ini``);
  ``0`` tries each node only once per stage.
- A node that joined is checked every 15 seconds. It is taken as missing if its container is gone (e.g. it was
  rebooted), if the data mounted from the head is lost, or if ``ssh`` fails twice in a row. If only ``ssh`` was lost
  and the container is still there when it is back, it is not restarted.
- A node that comes back gets everything it got the first time: image, code, token, data mounts (dead ones are
  removed first) and a new ray container. The code is copied as it is then, so do not edit it while a stage runs.
- The rows that were running on a lost node are computed again by ray on another computer. Ray retries each row a
  limited number of times (3 by default): a row whose computer is lost more times than that fails.
- Nothing is printed about it while the stage runs. The progress box shows it: below the head, one line for every node
  of the file that is missing, with its state, for how long, the rows it computed, when it is tried again and the
  last error. This also happens with ``-v``, where the nodes that work have no line. Without ``-v`` there is no
  progress box, and so nothing tells that a node is missing.

.. code-block:: text

    host-a           ━━━ Jobs: 4/4 ━━━ ━ CPU: 62% ─ ━ RAM: 48% ─ ━ Rows: 80 ──
    node-b           ━━━ Jobs: 5/8 ─── ━ CPU: 70% ─ ━ RAM: 48% ─ ━ Rows: 60 ──
    node-c           down 3m05s, 20 rows, retry in 42s: No route to host

The states are:

``connecting``
    Not reached yet in this run.

``joining``
    It answers, and it is being set up (sending the image can take a while).

``down``
    It cannot be reached, or it stopped being part of the cluster.

``error``
    There is something to fix: ``ssh`` refuses the connection, there is no container engine, the image or the code
    cannot be copied, the ray container stops at once... It is retried too, so it joins once fixed.

If ray still has a node that |enb| cannot reach, its bars are shown, with that line below them. The line is also shown
below a node that joined if some data could not be mounted in it: the rows that read it will fail there.

Failures and stopping
+++++++++++++++++++++

- If the stage fails, ``enb run`` reports the status and stops, and the containers of the nodes are removed.
- To stop, press Ctrl-C once, as with one computer: the stage ends, what was already saved is kept, and the
  containers of the nodes are removed. A second Ctrl-C forces the exit. Running again resumes the work.
- Removing the containers is attempted in the nodes that answer; one that does not answer then is left as it is
  (its container stops when it cannot reach the head, and the next run replaces it).
- Do not start two ``enb run`` of the same project at once. If a run was killed and left a container in a node
  (named ``enb-ray`` followed by the project path), the next run replaces it.

Data in the nodes
-----------------

Stages usually read the data from a folder outside the project, which the project has as a symbolic link
(for instance ``datasets/corpus1`` pointing to ``/data/corpus1``). |enb| mounts the targets of those links in the
containers at the same path (see :doc:`running_stages`). In a node, for each of them:

- If the path **exists in the node** (e.g. a copy of the data at ``/data/corpus1``), it is used as it is. This is
  the best choice for big datasets: nothing travels over the network, and a node can hold only a part of the data if its
  ``datasets`` filter says so.
- If it does **not exist**, the head makes it available there read only, with ``sshfs``, started from the head through
  ``dpipe`` (so the node does not need to be able to ssh to the head), and cached in the RAM of the node. Every
  file is then read through the network.

The ``persistence/`` folder of the project is always mounted that way in the nodes, read only, as ``/work/persistence``,
so rows can read the tables written by earlier stages; the head is the only writer. The nodes see the tables as they
are when they read them, so do not change a table that the rows read while a stage runs. ``analysis/`` and
``plots/`` are neither copied nor mounted: if the rows read them, put those files in a place that every node has.

Beware of writing big files from the rows: what a node writes inside the project folder is not sent to the head.
Rows should return their results, and the head stores them.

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

``Cannot copy the project with rsync``
    Check that ``rsync`` is installed in the node and that the user can write in its home folder.

``Cannot send the image`` or ``The image ... does not exist locally``
    The image is sent from the head; run ``enb run`` once on the head to build it, or check the disk space of the node.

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

``rows that read ... will fail: dpipe (package vde2) and the sftp server of openssh are needed in this host`` / ``rows that read ... will fail: Cannot mount ... with sshfs``
    Install those in the head, and ``sshfs`` in the node (or put the data in the node, at the same path).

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
4. Nodes no longer need |enb|, Python or ``ray`` installed: only ssh, rsync and podman or docker. The ray ports no longer
   need to be open to everybody: allow the head and the nodes to reach each other with the commands that ``enb run``
   prints.
5. Run ``enb run <stage> --ssh_csv cluster.csv`` (or set ``ssh_cluster_csv_path`` in the ``enb.ini``).
