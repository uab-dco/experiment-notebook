.. Experiments = data + tasks (with experiment.py)

.. include:: ./tag_definition.rst

Experiments = data + tasks
==========================

In the :doc:`basic_workflow` page, we saw the most basic usage of |Table|,
e.g., a list of inputs, and a list of columns to obtain the results dataframe.
Here, we discuss the basics of the |Experiment| class, which provides a more
complete tool for realistic experiments.

Often, we want to calculate a set of columns (e.g., metrics) for each element
in the dataset **and** for each of the defined tasks. For example, we may need
to run different algorithms, or the same algorithm with different parameters,
for a fixed test corpus. For this purpose, |enb| provides the |Experiment|
and |ExperimentTask| classes.

For this example, we have a `data/urls/` folder containing `.txt` files, each one
with a single line that is an IP address in plain text. We want to check whether
certain ports are open in any of these IP addresses.

Let's see the steps to create this experiment.
You can look at the sources in that link, or install a self-contained version into a new `ee` folder with:

.. code-block:: bash

   enb install port-experiment-example ee

The two |Table| s of an Experiment
-----------------------------------

The |Experiment| class combines two |Table| s:

    - One table contains information about your dataset.
      The `dataset_info_table` attribute is set to an |Table| instance upon instantiation of
      the |Experiment|. The instance is typically an :class:`enb.datasets.FilePropertiesTable`
      subclass, depending on the |Experiment| subclass itself. In other words, different
      experiments may retrieve different aspects from the test corpus files, as needed
      for the experiment.

    - **Experiment is a subclass of Table**.
      This means that experiment results are retrieved with the instance's `get_df` method.
      Furthermore, it means you can define as many data columns as you require.
      Nothing prevents you from inheriting from other |Experiment| subclasses to complete
      the set of defined columns.

The number of rows of the dataframe returned by an |Experiment|'s `get_df` method
depends on the |ExperimentTask| s used in it. The following figure illustrates how experiments
are structured.

.. figure:: img/experiment_diagram.png
    :width: 100%
    :alt: Experiment diagram
    :align: center

For our experiment, we will use a set of `.txt` files, each containing an IP address.
We can start defining our experiment class

.. code-block::python

    class PortExperiment(enb.Experiment):
        dataset_files_extension = "txt"

Since all of our samples are in `data/ips`, we can simply tell |enb|
where our data folder is, and it will recursively find all files with
the specified extension:

.. code-block::python

    enb.config.options.base_dataset_dir = "./data/ips"


.. note::

    Remember: |Experiment| classes inherit from |Table|. Check on the :doc:`basic_workflow` page
    if you need some help with the |Table| class.

Experiment tasks
----------------

The |ExperimentTask| class can be extended or used directly to define the tasks
that need to be performed for each input sample.

- The `enb.experiments.ExperimentTask.param_dict` attribute can be used to store
  as many parameters as needed.

- You can create subclasses of |ExperimentTask|, e.g., with a common method `f`.
  Then, in the definition of your |Experiment| columns, you can call that method
  `f` automatically for each input and each parameter combination, and obtain
  a clean table of results.

In our example, for each input IP address, we want to run the same procedure (checking whether something is open)
for a selection of parameters (ports). We can do this following these steps:

1. Inherit from |ExperimentTask|
2. Set up the `param_dict` attribute based on your needs.
3. Define any number of methods for that task.

The following code illustrates how to do this for our example:

.. code-block::python

    class CheckPort(enb.experiments.ExperimentTask):
    """Experiment task that can perform a check based on
    the selected port.
    """

    def __init__(self, port):
        assert 0 <= port <= 65353
        super().__init__(param_dict=dict(port=port))

    def check_one_port(self, url_file_path):
        """Check whether a given port for a given url in url_file_path is open.
        Return True if and only if a socket could be open to that url:port.
        """
        with open(url_file_path, "r") as url_file:
            url = url_file.readline().strip()
        a_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        location = (url, self.param_dict['port'])
        result_of_check = a_socket.connect_ex(location)
        return result_of_check == 0

.. note::

    Don't worry if you don't know what an IP or a port is.
    You can use your own input datasets and tasks, or reuse
    others created by the community.

What rows are created? How are they indexed?
--------------------------------------------

The |ExperimentTask| instances defined for an experiment, along with the dataset
files used as input determine the rows to be computed.

For instance, if we have tasks with name properties `CheckPort__port=80` and
`CheckPort__port=443`, and input files `ip1.txt` and `ip2.txt`,
then enb will create 4 (2*2) rows, indexed as follows:

.. code-block:: text

    ('ip1.txt', 'CheckPort__port=80'),
    ('ip1.txt', 'CheckPort__port=443'),
    ('ip2.txt', 'CheckPort__port=80'),
    ('ip2.txt', 'CheckPort__port=443'),

Those pairs are the index of the dataframe that `get_df` returns (a ``MultiIndex`` with unnamed levels; the
``file_path`` and ``task_name`` columns hold the same values): ``df.loc[("ip1.txt", "CheckPort__port=80")]`` is
one row and ``df.loc["ip1.txt"]`` all the rows of that file. The file is a path field (see :ref:`sec_row_keys`).

By default `get_df` processes every file with every task. ``files=`` and ``tasks=`` select some of them (tasks are
given as objects or names), and ``get_df(fill=False, all=True)`` returns everything that is stored without computing:

.. code-block:: python

    df = exp.get_df(files=["data/ips/ip1.txt"], tasks=["CheckPort__port=80"])


What columns are created?
-------------------------

You can define as many columns in your |Experiment| class as you need.
To do so, we follow the same basic idea as in :doc:`basic_workflow`.

In our example, we can simply define a single column (`port_open`), whose value is
set to whatever is returned by our `CheckPort` tasks::

    class PortExperiment(enb.Experiment):
        """Example experiment that checks whether certain ports are open.
        """
        dataset_files_extension = "txt"

        def column_port_open(self, sample, row):
            url_file_path, checkport_task = self.index_to_path_task(sample)
            return checkport_task.check_one_port(url_file_path)


.. note::

    The :meth:`enb.Experiment.index_to_path_task` transforms the index
    of an experiment's row into a tuple `(path, task)`, where `path` is the file path
    of the row's dataset element, and `task` is the |ExperimentTask| instance
    corresponding to that row.

    The `sample` that column functions and :meth:`enb.experiments.ExperimentTask.apply` receive is the tuple
    `(file_path, task_name)` with attributes: `sample.file_path`, `sample.task_name`, `sample.task` (the task
    object) and `sample.file` (the row of that file in the dataset table, e.g. `sample.file["size_bytes"]`).

Final steps
-----------

We are all set up to retrieve and analyze the results. In the following snippet,
you can see the how to obtain the `result_df` dataframe and how to display
messages for those ports found to be open::

    if __name__ == '__main__':
        # This is the list of inputs. Each one contains one IP in a single line.
        enb.config.options.base_dataset_dir = "./data/ips"

        # This is the list of tasks to be run
        tasks = [CheckPort(port=p) for p in [53, 22, 80, 443, 8008]]

        # Obtain the full table of results
        exp = PortExperiment(tasks=tasks)
        result_df = exp.get_df()

        # Display a list of observed open ports
        open_port_df = result_df[result_df["port_open"]]
        for url_file_path, url_df in open_port_df.groupby("file_path"):
            print(f"Found open ports in {open(url_file_path, 'r').read().strip()}:\n - ", end="")
            print("\n - ".join(str(d['port']) for d in url_df["param_dict"]))

An example output could be as follows:

.. code-block:: text

    Found open ports in 192.168.1.1:
     - 443
     - 53
     - 80
    Found open ports in 192.168.1.2:
     - 80


Saving results: chunks and `save_period`
-----------------------------------------

The rows of a table are computed in *chunks*: a chunk is the unit of task computation and checkpointing,
i.e., the results of a chunk are made persistent before the next one is started. If a run is interrupted,
only the work of the chunk in progress is lost.

By default, enb saves the results every `save_period` seconds (900, i.e. 15 minutes, by default, set with the `--save_period`
command-line option or the `save_period` entry of `enb.ini`). The number of rows per chunk is adaptive:
the first chunk is a small probe, and the size of each following chunk is chosen from the observed speed
(including the time spent saving) so that it takes about `save_period` seconds. Rows that are already
stored take almost no time, so chunks quickly grow when nothing needs to be computed.

The `chunk_size` option (and the `chunk_size` argument of `get_df`) is deprecated. If it is given,
it overrides `save_period`: chunks then have a fixed number of rows (`-1` requests a single chunk with all the rows),
and enb logs a message once. The chunk size only affects when results are saved, never the results.

Note that if some rows fail, the error is reported after the chunk that contains them.

Speed: sharing the table between rows (`reuse_row_context`)
------------------------------------------------------------

Rows are computed in parallel by worker processes. By default, each worker receives
the table (and its column functions and tasks, e.g., codecs) **once per chunk**, and uses that one
copy for all the rows it computes in the chunk. The copy is discarded when the chunk ends.
(Here, a *chunk* is the unit of task computation and checkpointing, see the previous section.)
For a compression experiment with 1,673 files and 16 codecs on 4 CPUs, this
raised the throughput from about 600 to about 1,470 rows per second compared to giving each row its own
copy of the table.

This imposes a contract on everything that runs while a row is computed (column functions,
the `compress`/`decompress` methods of codecs, any method of a task):

- Nothing may depend on state left by a previous row. Every attribute of `self` that is set must be
  (re)assigned before it is read within the same call.
- Caches keyed by row (e.g., by file path) are fine. Do not rely on mutations of shared tables
  or DataFrames.
- Workers do not share state, and mutations of `self` are neither seen by the main process nor by
  other workers.
- Results must not depend on which worker computes a row or in which order.

To restore the previous behavior, in which every row received a pristine copy of the table,
set the class attribute in your table or experiment subclass::

    class MyExperiment(enb.Experiment):
        reuse_row_context = False

The same can be set for all tables with the `--reuse_row_context` command-line option or the
`reuse_row_context` entry of `enb.ini` (``True`` or ``False``). If a class sets the `reuse_row_context`
class attribute to ``True`` or ``False``, the class attribute takes precedence over the option; if it is left
as ``None`` (the default), the option is used (``True`` unless changed).

To check that your code respects the contract, compute your table once with `reuse_row_context = False`
and once with ``True`` (using different persistence files) and compare the resulting DataFrames, ignoring
columns that measure time or memory.

Preventing out-of-memory events (`memory_limit` and `min_ram_scale`)
---------------------------------------------------------------------

Rows are computed in parallel, so many of them may be using memory at the same time. To use as much of the memory as
possible without running out of it, |enb| measures what each row needs and starts the rows to compute as they fit
(rows loaded from persistence are not affected):

- Each row measures, in its worker, the peak of the memory of the worker and of the programs it runs (e.g. an external
  codec), above what the worker used before its first row. Memory shared among processes is divided among them.
- From the rows that finish, |enb| learns how much RAM each kind of row needs: a fixed part plus a part proportional
  to the size of its input (for an |Experiment|, the dataset file). The kind of a row is `Table.row_ram_key(index)`:
  by default, all the rows of a table are of the same kind; in an |Experiment|, the rows of the tasks of each class.
- Rows are started in order, so the rows of the same file (the order of dispatch is controlled by the
  `dispatch_order` attribute of |Experiment|, all the tasks of a file together by default) tend to run together
  and read the same, cached, file. A new row only starts when the memory in use (or what is expected for the running
  rows, if that is more) plus what the new row is expected to need is within the `memory_limit` (90% of the RAM by default) of the
  machine (and within 97% of the cgroup memory limit, if any). A row always runs if it is the only one.
- While no row of a kind and input size finished, only 2 such rows run at once (the number doubles every 30 seconds),
  and each is assumed to need at least what the running rows use on average.
- `min_ram_scale` (a parameter of the table, 1 by default) is a lower bound until rows of the kind finish: a row counts
  for at least the size of its input times it (`input_ram_scale` is its deprecated name). With ray, once rows finished it
  is not used any more: what they measured decides.
- Swapped memory counts as in use, both for the limit and for what each row needed. |enb| does not kill rows to free
  memory: a spike beyond the limit goes to swap (the containers of `enb run` may use all the swap of the host), and
  new rows wait.
- The `memory_limit` is one value for the memory that the rows may use: a percentage of the RAM (``90%``), the same as a
  fraction (``0.9``), or a size (``24GB``, ``512M``, powers of 1024). Above the RAM (``120%``, or a size over it) the swap
  may be used up to that limit; 0 or ``off`` disables the limit. In `enb.ini` a percent sign is written twice
  (``memory_limit = 90%%``) or the fraction is used. `ram_fraction` is its former name. With ray (several computers),
  the limit works differently, see :ref:`ram_gate`.

Both can be passed to the initializer of the table or experiment (subclasses of |Experiment| should accept them
and pass them on)::

    exp = MyExperiment(tasks=tasks, memory_limit="60%", min_ram_scale=2)

When they are not given (or are ``None``), the `--memory_limit` command-line
option (or its entry of `enb.ini`) is used, and 1 for `min_ram_scale`. Custom tables with a different notion of input can override
`Table.row_input_bytes(index)`, the input size of a row in bytes, and `Table.row_ram_key(index)`, its kind. By
default, if the index (or the first element of a tuple or list index, as in an |Experiment|) is an existing path, the
size is that of the file it finally points to (symbolic links are dereferenced); otherwise it is 0, and what the rows
of that kind need is learned all the same.

.. _ram_gate:

Memory of the nodes of a cluster
---------------------------------------------

With ray (:doc:`cluster_setup`), ray gives each node one row per CPU, whatever the memory they need. The head does
not plan the RAM of the rows as it does on one computer: each node holds back its own rows, which wait while its memory
is low. Nothing is printed about this wait. The workers of a node coordinate, one row at a time:

- One row per node always runs, so the computation cannot stop.
- Another one starts only if the available RAM of the node (or of the memory limit of its container; for a computer
  with its own floor, see :ref:`ram_floor`), minus what it is expected to need and what the running rows have not allocated yet, stays above the floor. What rows need is learned
  in each node from those that finished and from the peaks of the running ones, as described above. With inputs of
  different sizes, each row counts for what its size needs: once a row of its kind has finished, a running row with a
  bigger input only counts for a smaller one in proportion to their sizes.
- Only a few rows run at once until what they need is known (see :ref:`ram_gate_warmup`), however much memory is free.
- Rows also wait while less than 5% of ``/dev/shm`` is free.
- The waiting is not part of the time of a row. The jobs bars of the progress box count the rows that are computing,
  not those that wait.

What you control is the **memory limit**: the `memory_limit` option (the same for all the computers), the `memory_limit`
column of the cluster CSV (one computer's own, see :ref:`ram_floor`) and the F6 editor of the live screen, which starts
from those values and changes them while the stage runs. A limit of 90% keeps 10% of the RAM of the node free for one more
row to start there; with 100% or more the RAM is not looked at (only ``/dev/shm``), so that the swap can be used; 0 lets
every row start as soon as it has a CPU (except in the computers with a `memory_limit` in the cluster CSV)::

    enb run experiment.py --ssh_csv cluster.csv --memory_limit 85%

The rest is chosen by enb so that the limit is reached, and is not an option: once 10 rows of a kind and input size
finished, a row is expected to need the median of their peaks (before that, the most that any of them needed, and at least
the `min_ram_scale` of its table times its input, if the table sets one), and the peak of a running row does not raise
what the others of its kind are expected to need. A row that needs more than that can push the node near its limit, so
when the RAM available in a node falls under 3% of it and another row runs there, the row that most exceeds what it was
expected to need (else the youngest) is killed, with its worker and the programs it runs, never the only row of the node and
at most one per 15 seconds. The head computes it again (as a lost row), planned for at least the memory that it had needed,
until 20 rows of its kind and input size finish. A few rows are therefore computed twice, which is little when the rows are
short. With ``-vv``, a row that waits says every minute what it waits for.

A row whose worker or machine dies (killed for using too much RAM, evicted, or a node that is lost) is not done: the head
starts it again at once, up to 3 times in a row (then it is reported lost when the rows of the table are collected, as
any lost row), does not count it in the rows that are done and writes a warning for each.

What the nodes learn is kept for the next run: ``enb run`` gives the head container a folder next to the container
definition of the project (``~/.config/enb/run/<project>/ram_model``, which `enb clean` removes with it). Every 30
seconds, and when the run ends, the head saves there what the nodes learned (the peaks of the finished rows and their
number), and gives it to every node that joins, and to all of them as they learn (every node knows what the others measured, not only what its own rows needed), so that a restart does not begin with the few rows at a time of
:ref:`ram_gate_warmup` for rows that are known. Delete that folder, or run `enb clean`, to forget it.

.. _ram_gate_warmup:

**The first rows.** What a row uses when it starts says little about what it will need: many allocate their memory long
afterwards. So the number of rows that run at once in a node grows only with what is learned there:

- While no row of a kind (and input size) finished, 2 such rows run at once, started at least 2 seconds apart. A kind
  that has none running may also have one, up to 4 rows of unknown kinds.
- Each row of a kind that finishes doubles how many of that kind may run: 4 after the first one, then 8, 16...
- Without waiting for rows to finish, more may start while the memory of the running ones does not grow: up to twice
  as many as have gone 30 seconds without growing, and up to 4 once the oldest one has run for 30 seconds, 8 after 90,
  16 after 210, 32 after 450... So rows that need little memory use every CPU after a few minutes even if they are
  long.
- None starts that way while a row that started more than 30 seconds ago is still growing: by more than 64 MiB (or 2%
  of what it held, if that is more) in 30 seconds.

In all cases, the memory that is free still has to be enough. Rows that need much memory and keep growing therefore run
2 at a time until the first ones finish.

.. _ram_floor:

**A floor per computer.** The `ram_floor` column of the cluster CSV (see :doc:`cluster_setup`) gives one computer its
own floor, the head included::

    address,node_ip,cpu_limit,ram_floor
    node1,10.0.0.1,,0.2
    node2,10.0.0.2,,

Here ``node1`` keeps 20% of its RAM free, and ``node2`` does what the options say.

- A computer with a value is held back with that floor, whatever the `memory_limit` option says (also 0). The `memory_limit` column gives the same as `ram_floor` as
  a percentage or fraction of the RAM of that computer (``85%`` is a `ram_floor` of 0.15; 100% or more, none). With ``0``,
  only ``/dev/shm`` is looked at. The F6 editor shows that value (``85%``) for the computer, and changing it there replaces it while the stage runs.
- The floor is a fraction of the physical RAM of the computer, compared with what is available in it, whatever uses it.
  Inside a container that is still the RAM of the computer. The container of the head has a memory limit (95% of the
  RAM, unless `--engine-opts` sets another one), and the rows also stay below 97% of that limit, so that nothing is
  swapped while RAM is free: with the default limit, a floor under 0.08 cannot be reached there.
- One row per computer always runs, and the estimates can fall short, so this is not a hard limit: leave a margin that
  covers the largest single row.
- With ``-v``, the box at the start of the run shows the floor of each computer.

A waiting row holds its CPU, so fewer rows than CPUs may be computing in a node. After a few seconds (5, then 10, then
15 each time) a waiting row is given up and started again: in another node, if one has a free CPU, or else behind the
rows that are still to start. So a node with little memory does not keep rows that others could compute, and rows that
need little memory are not kept waiting by rows that need much.

This does not keep every CPU busy all the time. Each running row counts for the most that a row of its kind was seen to
need (for its input size), not for what it holds at the moment, as it may still grow. So when rows of a kind differ
much in what they need, or need it only for a while, rows wait although much memory looks free: a node runs about as
many rows as its free RAM above the floor divided by the need of the largest ones. When many rows that need much memory
are queued before rows that need little, the CPUs that cannot take one of the former are idle for those first seconds
of each of them, until the light rows are reached: order the light rows first, or mix them, to avoid it. Once only
heavy rows are left, the memory decides how many run. The number of CPUs that ray uses is limited by the ``cpu_limit``
column in each computer; in the head, `--ray_head_cpus` has priority over it, and `--cpu_limit` only applies if neither
is given (it does not limit the other nodes).

The estimates cannot foresee everything: rows that keep their memory flat for minutes and then allocate much more, when
nothing like them has finished in their node yet, may still take more than there is (e.g., 8 of them may be running if
they grow 90 seconds after they start, and 16 if they do after 210). Limiting the ``cpu_limit`` of that computer, or
giving it a larger ``ram_floor``, leaves more margin. A row that waits for other tasks does not hold back other rows
while it does so through `enb` (computing a table, or `enb.parallel.get`), but not if it calls ``ray.get`` directly.

Freeing the disk space used by `enb run` (`enb clean`)
------------------------------------------------------

For each project, `enb run` keeps a container image (often several GB), a local build context and a container
definition in your user configuration dir. To remove them for the project in the working dir, or for all the
projects of the host, run respectively::

    enb clean
    enb clean --all

Images share a layer only if it and all the layers below it come from the same build steps. Projects whose
container dependencies differ typically share just the base Python image, and each one stores its own copy of
every package it installs, so the disk fills up quickly.

`enb clean --all` removes the `enb-run-*` images and the unnamed images left by their builds, with both podman
and docker (and `$ENB_CONTAINER_ENGINE`), plus all build contexts and container definitions. Changes you made to
those definitions are lost, whereas the `dependencies.txt` file of each project is not touched. The next `enb run`
of a project creates everything again, with the package versions installed at that moment. Images used by a
container are kept, and so are other images and the nodes of a ray cluster. Do not run it while `enb run` is
building a container.

.. _live-progress-and-reports:

Live progress and reports
-------------------------

While a stage runs, |enb| shows a live screen in the terminal (from ``-v``): a line for each computer (workers as blocks,
CPU, RAM, swap and disk), the checklist of the stages and, under "Current stage", a bar for each table with the rows done
over the total, the time that it has taken and a plot of the rows per second. The checklist and the options of the run that are
not the default are at the top. When a script that you run with ``python`` ends, the screen is replaced by a box with the stages and the tables, each with its
time and its description; the stages of ``enb run`` leave one line each (:doc:`running_stages`). When a stored table is read again, its rows are loaded and only the new ones are computed (below: 1200 stored rows
loaded and 100 new ones computed).

.. image:: _static/frontpage/session2.gif
   :align: center
   :alt: A second run of a stage in a terminal: 1200 stored rows loaded, 100 new rows computed

When a ray cluster is used (see :doc:`cluster_setup`) the head and each remote node have their line from ``-v``,
starting with the name of the host; a node of the file that is missing has a line too, with its state and its last error. When the
stage ends, a table tells for each computer the average number of workers and CPU use, the rows that it computed and its rows per
second. Only the rows computed in this run are counted, not those loaded from persistence. A row that ray runs again (e.g., its
worker died) counts once, for the host that finished it.

If the output is not a terminal (a log file, a pipe, a CI job) there is no live screen: each table prints a box of its own,
with its dataset, the rows done and their speed, and the average jobs and CPU and the peak RAM of each computer
(``Avg. Jobs``, ``Avg. CPU``, ``Peak RAM``).

Other interfaces can show the same information and the log messages through ``enb._console.reporting``. The box is shown only on
interactive terminals; use ``--force_live_progress`` to show it anyway (e.g., when recording a terminal) and
``--disable_progress_bar`` to turn it off.

What's next?
------------

The next page, :doc:`analyzing_data`, shows the |enb| tools for analyzing and plotting the columns you computed.

After the walkthrough, :doc:`image_compression` has the topics specific to experiments on lossless and lossy image
compression.


Live fields of a table
----------------------

The box of a table in the live screen of ``enb run`` shows its description, and under it a few *live fields*: values that the
tasks report while they run and that the table combines as it likes. A fuzzing campaign can show how many crashes were found
so far, a search the best value until now, and so on. enb only counts the rows by itself.

A task (a column function, or the ``apply`` of an :class:`enb.experiments.ExperimentTask`) reports the latest value of each
field with :func:`enb.tables.report`::

    def column_found(self, index, row):
        for second in range(3600):
            ...
            enb.tables.report(crashes=crashes, executions=executions)   # numbers, texts or booleans
        return crashes

Reporting costs a small file write, and does nothing outside a running row. Each machine keeps the reports of its own rows,
so a cluster needs nothing more; the head reads them about once per second (those of the nodes of a ray cluster come with
what each node tells the head every 2 seconds). They are display only: they are not stored with the table, so whatever
has to be kept should also be a column of the row.

The table decides what is shown, in two methods that run in the process of ``enb run`` (never in the workers) and set
``self.live``, a dict from field name to value::

    class Campaign(enb.Experiment):
        found = 0

        def on_row_done(self, row):                  # once for each row that finishes in this run
            self.found += row["found"]

        def on_live(self, running):                  # about once per second: one dict for each row that runs now
            self.live = {"crashes": self.found + sum(r.get("crashes", 0) for r in running),
                         "running": len(running)}

The default ``on_live`` shows the sum of each numeric field over the rows that run now, and the default ``on_row_done`` does
nothing. An exception in either is logged at the debug level and does not stop the run. Rows that last less than about a
second can be missed by ``on_live``: use ``on_row_done`` for exact totals.

