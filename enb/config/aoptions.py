#!/usr/bin/env python3
"""
Implementation of the classes for the enb.config.options and CLI interface

Option configuration in enb is centralized through enb.config.options. Several key aspects should be highlighted:

    - Properties defined in `enb.config.options` are used by enb modules, and can also be used by
      scripts using enb (host scripts).

    - Many core enb functions have optional arguments with default None values.
      Those functions will often substitute None for the corresponding value in enb.config.options,
      e.g., to locate the plot output directory.

    - Scripts using enb (host scripts) may alter values in enb.config.options, e.g., before calling enb methods.
      Properties are accessed and modified with `enb.config.options.property`
      and `enb.config.options.property = value`, respectively. You may want to use the `from enb.config import options` line
      in your host scripts to enable less verbosity.

    - The CLI can be used to set initial values of enb.config.options properties using `-*` and `--*` arguments.
      Running with `-h` any script that imports enb will show you detailed help on all available options and
      their default values.

    - The default values for enb.config.options and its CLI is obtained through enb.config.ini, described below.

An important note should be made about the interaction between enb.config.options and ray.
When ray spawns new (local or remote) processes to serve as workers, the Options singleton
is initialized for each of those process, with the catch that ray does **not** pass the user's CLI parameters.
Therefore, different enb.config.option values would be present in the parent script and the ray workers.
To mitigate this problem, the @`enb.parallel._ray.remote` decorator is provided in substitution of :meth:`ray.remote`
so that options at the time of calling the remote method are available to that method at
its regular location (enb.config.options).
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2019/08/04"

from typing import TYPE_CHECKING
import argparse
import os
import tempfile

from .. import default_base_dataset_dir
from .. import default_persistence_dir
from .. import default_output_plots_dir
from .. import default_analysis_dir
from .. import calling_script_dir
from .. import is_enb_cli
from . import ini
from . import singleton_cli as _singleton_cli

if TYPE_CHECKING:
    from typing import Any

# Allowed message types
# ("warn" and "info" are the names of the logger's levels, "warning" and "informative" their longer aliases)
_logging_level_names = ["core", "error", "warning", "warn", "message", "verbose", "informative", "info", "debug"]


def _parse_bool(value: object) -> bool:
    """Interpret booleans and the strings accepted from the command line or .ini files:
    true/false, yes/no, on/off and 1/0, in any case. Anything else raises an argparse.ArgumentTypeError
    (a ValueError for argparse is not enough to print the accepted values).
    """
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
        raise argparse.ArgumentTypeError(
            f"invalid boolean value {value!r}: use true, false, yes, no, on, off, 1 or 0")
    return bool(value)


def resolve_project_root(value: object) -> str:
    """Absolute path of the project root given its value in the options: a leading ~ is expanded, and a relative path
    is relative to the folder of the calling script.
    """
    return os.path.abspath(os.path.join(calling_script_dir, os.path.expanduser(str(value))))


class OptionsBase(_singleton_cli.SingletonCLI):
    """Global options for all modules, without any positional or required argument.
    """

    @property
    def non_default_properties(self) -> dict[str, Any]:
        non_default_properties = dict()
        for k, v in self._name_to_property.items():
            try:
                if v == ini.get_key("enb.config.options", k):
                    continue
            except KeyError:
                pass
            non_default_properties[k] = v
        non_default_properties["verbose"] = self.verbose
        return non_default_properties

    def normalize_dir_value(self, value: str | os.PathLike) -> str:
        """Absolute paths are stored relative to the project root, which is the working dir of the scripts that
        import enb. The enb command line tool has no project root (it would be the folder where it is installed)
        and does not change its working dir, so it keeps them as they are.
        A leading ~ is expanded. Relative paths (e.g., from an .ini file) are relative to the project root.
        """
        value = os.path.expanduser(str(value))
        if value and value[0] == os.sep and not is_enb_cli:
            value = os.path.relpath(value, resolve_project_root(self.project_root))
        return value

    def __str__(self) -> str:
        s = "Summary of enb.config.options:\n\t- "
        s += "\n\t- ".join(f"{k:30s} = {repr(v)}"
                           for k, v in sorted(self.non_default_properties.items())
                           if k[0] != "_")
        return s


@_singleton_cli.property_class(OptionsBase)
class GeneralOptions:
    """Group of uncategorized options.
    """

    @OptionsBase.property("v", action="count")
    def verbose(self, value):
        """Be verbose? Repeat for more. Change at any time to increase the logger's verbosity.
        Each repetition shows one more level of messages than selected_log_level.
        """
        from .._console import log

        log.logger.selected_log_level = log.get_level(
            name=self.selected_log_level, lower_priority=float(value))

        return value

    @OptionsBase.property("ini", nargs="*", type=str)
    def extra_ini_paths(self, value) -> None:
        """Additional .ini files to be used to attain file-based configurations,
        in addition to the default ones (system, user and project).
        If defined more than once, the last definition sets the list instead of appending
        to a common list of extra ini paths. In an .ini file, a list of paths (relative to that file's folder)
        can also be given, e.g., `extra_ini_paths = ["../common.ini"]`.
        """
        pass


@_singleton_cli.property_class(OptionsBase)
class ExecutionOptions:
    """General execution options.
    """

    @OptionsBase.property(type=int)
    def cpu_limit(self, value) -> int | None:
        """Maximum number of CPUs to use for computation in this machine
        See https://miguelinux314.github.io/experiment-notebook/cluster_setup.html for
        details on how to set the resources employed in remote computation nodes.
        """
        if value is None:
            return value
        value = int(value)
        if value <= 0:
            value = None
        return value

    @OptionsBase.property("f", "overwrite", action="count")
    def force(self, value) -> int:
        """Force calculation of pre-existing results, if available?

        Note that should an error occur while re-computing a given index,
        that index is dropped from the persistent support.
        """
        return int(value)

    @OptionsBase.property("q", action="count")
    def quick(self, value) -> int:
        """Perform a quick test with a subset of the input samples?

        If specified q>0 times, a subset of the first q target indices is employed
        in most get_df methods from Table instances
        """
        return int(value)

    @OptionsBase.property("cohort", type=str, default=None)
    def cohort(self, value) -> list[str] | None:
        """Names (separated by commas) of the cohorts of an `enb.Dataset` to use, e.g. `--cohort scenes,masks`;
        None (the default) uses all of them. A dataset that has none of these cohorts is an error. A cohort chosen
        in the code (`data["scenes"]`) is always that cohort.
        """
        if value is None:
            return None
        if not isinstance(value, str):
            value = ",".join(str(v) for v in value)
        names = [name.strip() for name in value.split(",") if name.strip()]
        return names or None

    @OptionsBase.property("render_only", action="store_true")
    def no_new_results(self, value) -> bool:
        """If True, Table's get_df method relies entirely on the loaded persistence data, no new rows are computed.
        This can be useful to speed up the rendering process, for instance to try different
        aesthetic plotting options. Use this option only if you know you need it.
        """
        return _parse_bool(value)

    @OptionsBase.property("keep_removed_columns", action="store_true")
    def keep_removed_columns(self, value) -> bool:
        """By default, the stored columns that a table no longer defines are dropped from its persistence the next time
        rows are stored (the columns you add are always computed). With this option they are kept: the rows that
        are stored later leave them empty, and the rows that were already stored keep their values.
        """
        return _parse_bool(value)

    @OptionsBase.property(type=int)
    def chunk_size(self, value) -> int | None:
        """Deprecated: use save_period instead.
        If not None, a fixed number of rows per chunk used when running Table's get_df(), which overrides
        save_period. A chunk is the unit of task computation and checkpointing: each processed chunk is
        made persistent before processing the next one.
        If None (the default), the chunk size is adaptive so that results are saved every save_period seconds.
        """
        return int(value) if value is not None else None

    @OptionsBase.property(action=_singleton_cli.PositiveIntegerAction)
    def repetitions(self, value) -> int:
        """Number of repetitions when calculating execution times.

        This value allows computation of more reliable execution times in some experiments, but
        is normally most representative in combination with -s to use a single execution process at a time.
        """
        _singleton_cli.PositiveIntegerAction.assert_valid_value(value)
        return int(value)

    @OptionsBase.property(action="store_true")
    def report_wall_time(self, value) -> bool:
        """If this flag is activated, the wall time instead of the CPU time is reported by default by
        enb.tools.get_status_output_time.
        """
        return _parse_bool(value)

    @OptionsBase.property(action="store_true")
    def force_sanity_checks(self, value) -> bool:
        """If this flag is used, extra sanity checks are performed by enb during the execution of this script.
        The trade-off for rare error condition detection is a slower execution time.
        """
        return _parse_bool(value)

    @OptionsBase.property(type=float)
    def save_period(self, value) -> float:
        """Target number of seconds between two saves of the results to persistent storage (default 900, i.e.
        15 minutes).
        The tables' get_df() process the rows in chunks (the unit of task computation and checkpointing)
        whose size is adapted to the observed speed so that each chunk takes about save_period seconds. Whatever the
        chunks take, the rows that finished are also stored every save_period seconds while a chunk is computed,
        including its saving time. Shorter periods lose less work if a run is interrupted; longer periods
        spend less time saving. The (deprecated) chunk_size option overrides this one.
        """
        value = float(value)
        if value <= 0:
            raise ValueError(f"save_period must be positive, not {value}")
        return value

    @OptionsBase.property(type=int)
    def persistence_block_rows(self, value) -> int:
        """Maximum number of rows per block file of the Parquet persistence of the tables (default 2**15; 2**16 is
        also reasonable). Blocks are rewritten when rows are appended, so smaller blocks mean cheaper checkpoints
        and smaller files to synchronize (e.g., with Dropbox). If the rows are very wide, fewer rows are used so that
        a compressed block stays around 4 MiB.
        """
        value = int(value)
        if value < 1:
            raise ValueError(f"persistence_block_rows must be positive, not {value}")
        return value

    @OptionsBase.property(type=_parse_bool, choices=[True, False])
    def reuse_row_context(self, value) -> bool:
        """If True (default), each parallel worker keeps one unpickled copy of the table, its column functions
        and its tasks (e.g., codecs) for all the rows it processes in a chunk, so rows computed by the same worker
        share one table object. This is faster (e.g., 1.2-2.5x for compression experiments) but requires that
        nothing a row computation does depends on state left by a previous row.
        If False, every row receives a pristine, isolated copy of the table.
        A table class that sets its `reuse_row_context` class attribute to True or False overrides this option.
        """
        return _parse_bool(value)

    @OptionsBase.property(type=str)
    def memory_limit(self, value) -> str:
        """Default of the `memory_limit` parameter of the tables (default 90%%): the memory that the rows may use. It is
        a percentage of the RAM of the machine (`90%%`, `120%%`), the same as a fraction (`0.9`, `1.2`), or a size
        (`24GB`, `512M`: powers of 1024). More than the RAM (over 100%%, or a size above it) lets the rows use the swap
        up to that limit; 0 or `off` disables the limit. It is never more than 97%% of the memory limit of the container,
        if any. A row starts while the memory in use plus what it is expected to need, learned from the rows that
        finish, fits (a row always runs if it is the only one running). With ray, the rows are not planned like this:
        in each node they wait while its available RAM is low (see `ram_gate`; `memory_limit` is also a column of the
        cluster CSV, for a limit per machine).
        """
        from .. import _misc
        _misc.parse_memory_limit(value)  # raises ValueError if it is not valid
        return str(value)

    @OptionsBase.property(type=str)
    def ram_fraction(self, value) -> str | None:
        """Former name of `memory_limit` (not set by default). If it is set, it is used instead of `memory_limit`."""
        if value is None or str(value).lower() == "none":
            return None
        from .. import _misc
        _misc.parse_memory_limit(value, name="ram_fraction")
        return str(value)

    @OptionsBase.property(type=_parse_bool, choices=[True, False])
    def ram_gate(self, value) -> bool:
        """With ray: if True (default), the rows of each node of the cluster wait, one decision at a time, while its
        memory is low: its available RAM under the floor (see `ram_gate_floor`) or /dev/shm almost full. One row per
        node always runs, and a row that waits long is handed back, so that its CPU is used by another row or it runs
        in another node. If False (or with `ram_fraction` 0, in the machines without a `ram_floor` in the cluster CSV),
        rows start as soon as ray gives them a CPU. It has no effect without ray, where `ram_fraction` limits the
        rows.
        """
        return _parse_bool(value)

    @OptionsBase.property(type=float)
    def ram_gate_floor(self, value) -> float | None:
        """With ray and `ram_gate`: fraction of the RAM of a node (or of the memory limit of its container) that must
        remain available for one more row to start there. Not set by default: it is then what `ram_fraction` leaves
        free (0.1 with the default 0.9), and nothing if `ram_fraction` is 1 or more, so that the swap can be used.
        0: the RAM is not looked at (only /dev/shm). The `ram_floor` column of the cluster CSV gives a machine its own
        floor, which has priority over this option.
        """
        if value is None:
            return None
        value = float(value)
        if not 0 <= value < 1:
            raise ValueError(f"ram_gate_floor must be at least 0 and less than 1, not {value}")
        return value

    @OptionsBase.property(type=_parse_bool, choices=[True, False])
    def ram_gate_evict(self, value) -> bool:
        """With ray and `ram_gate` (default False): kill a row when its node is about to run out of RAM (less than 3%%
        available), instead of planning every row for the worst case. The row that most exceeds what it was expected to need
        (else the youngest) is killed with its worker and the programs it runs, one eviction per 15 seconds and node, and
        never the only row of the node. The head computes it again, planned for at least what it had needed until 20 rows
        of its kind and input size finish. Together with a low `ram_gate_percentile` (e.g., 50) it lets the rows use
        the RAM of the node, at the price of some rows computed twice: sensible when rows are short. Rows shorter than
        a fraction of a second are not measured, so they are never killed.
        """
        return _parse_bool(value)

    @OptionsBase.property(type=float)
    def ram_gate_percentile(self, value) -> float:
        """With ray and `ram_gate` (default 100): which of the memory that the finished rows of a kind and input size needed
        is expected of the next row, as a percentile of their peaks. 100 is the most that any of them needed: safe,
        but a few big rows make the gate hold back many others, so that RAM is left unused. With a lower value, e.g.
        50 (the median) or 90, the rows are planned for a typical peak: more rows run at once, and a row that needs
        more than that can push the machine into swap, with `memory_limit` (the floor of RAM that must stay
        available for a row to start) as the only safety net. It is used once 10 rows of the kind and size finished
        (before that, the largest is used), and the peak of a running row no longer raises what the others of its
        kind are expected to need.
        """
        value = float(value)
        if not 0 < value <= 100:
            raise ValueError(f"ram_gate_percentile must be over 0 and at most 100, not {value}")
        return value

    @OptionsBase.property(type=float)
    def min_ram_scale(self, value) -> float:
        """Default of the `min_ram_scale` parameter of the tables (default 1): lower bound of the RAM that a row is
        expected to need, as a factor of the size of its input: 1 means at least one full copy of the input, 2 two copies.
        What the rows need is measured while they run, so this only matters if it is larger than that. See
        `ram_fraction`.
        """
        value = float(value)
        if value < 0:
            raise ValueError(f"min_ram_scale must not be negative, not {value}")
        return value

    @OptionsBase.property(type=float)
    def input_ram_scale(self, value) -> float | None:
        """Deprecated name of `min_ram_scale` (not set by default); it is used, with a warning, if `min_ram_scale` is
        not given.
        """
        if value is None:
            return None
        value = float(value)
        if value < 0:
            raise ValueError(f"input_ram_scale must not be negative, not {value}")
        return value

    @OptionsBase.property(nargs="+", type=str)
    def selected_columns(self, value) -> None:
        """List of selected column names for computation.

        If one or more column names are provided,
        all others are ignored. Multiple columns can be expressed,
        separated by spaces.
        """
        assert value, f"If provided, at least one column must be defined"

    @OptionsBase.property(type=float)
    def progress_report_period(self, value) -> float:
        """Default minimum time in seconds between progress report updates,
         when get_df() is invoked and computation is being processed in parallel.
         """
        return float(value)

    @OptionsBase.property(action="store_true")
    def disable_progress_bar(self, value) -> bool:
        """If this flag is enabled, no progress bar is employed
        (useful to minimize the stdout volume of long-running experiments).
        """
        return _parse_bool(value)


@_singleton_cli.property_class(OptionsBase)
class DirOptions:
    """Options regarding default data directories.
    """

    @OptionsBase.property(action=_singleton_cli.ReadableDirAction)
    def project_root(self, value) -> str:
        """Project root path. It should not normally be modified.
        By default, it is the folder of the script. The relative paths of the other options (e.g., from an .ini
        file) are relative to it, and it is the working dir of the script. If it is relative, it is relative to
        the folder of the script.
        """
        value = resolve_project_root(value)
        _singleton_cli.ReadableDirAction.assert_valid_value(value)
        return value

    @OptionsBase.property(action=_singleton_cli.ReadableOrCreableDirAction, 
                          default=None)
    def base_dataset_dir(self, value) -> str:
        """Directory to be used as source of input files for indices in the get_df method
        of tables and experiments.

        It should be an existing, readable directory.
        """
        value = value or ini.get_key("enb.config.options", "base_dataset_dir")
        value = self.normalize_dir_value(value=value)
        _singleton_cli.ReadableOrCreableDirAction.assert_valid_value(value)
        return value

    @OptionsBase.property(action=_singleton_cli.WritableOrCreableDirAction,
                          default=None)
    def persistence_dir(self, value) -> str:
        """Directory where persistence files are to be stored.
        """
        value = value or ini.get_key("enb.config.options", "persistence_dir")
        value = self.normalize_dir_value(value=value)
        _singleton_cli.WritableOrCreableDirAction.assert_valid_value(value)
        return value

    # Reconstructed version dir
    @OptionsBase.property(action=_singleton_cli.WritableOrCreableDirAction)
    def reconstructed_dir(self, value) -> str:
        """Base directory where a copy of the reconstructed versions of data are to be stored.
        """
        value = value or ini.get_key("enb.config.options", "reconstructed_dir")
        value = self.normalize_dir_value(value=value)
        _singleton_cli.WritableOrCreableDirAction.assert_valid_value(value)
        return value
    
    @OptionsBase.property(action=_singleton_cli.WritableOrCreableDirAction)
    def compressed_copy_dir(self, value) -> str:
        """Base directory where a copy of the compressed versions of data are to be stored.
        """
        value = value or ini.get_key("enb.config.options", "compressed_copy_dir")
        value = self.normalize_dir_value(value=value)
        _singleton_cli.WritableOrCreableDirAction.assert_valid_value(value)
        return value

    # Versioned data dir
    @OptionsBase.property(action=_singleton_cli.WritableOrCreableDirAction,
                          default=None)
    def base_version_dataset_dir(self, value) -> str:
        """Base dir for versioned folders.
        """
        value = value or ini.get_key("enb.config.options", "version_dataset_dir")
        value = self.normalize_dir_value(value=value)
        _singleton_cli.WritableOrCreableDirAction.assert_valid_value(value)
        return value

    # Temp dir
    for default_tmp_dir in ["/dev/shm", "/var/run", tempfile.gettempdir()]:
        try:
            _singleton_cli.WritableDirAction.assert_valid_value(default_tmp_dir)
            break
        except AssertionError:
            pass
    else:
        default_tmp_dir = os.path.expanduser("~/enb_tmp")
    ini.set_computed_default("base_tmp_dir", default_tmp_dir)

    @OptionsBase.property(action=_singleton_cli.WritableOrCreableDirAction)
    def base_tmp_dir(self, value) -> str:
        """Temporary dir used for intermediate data storage.

        This can be useful when experiments make heavy use of tmp and memory is limited,
        avoiding out-of-RAM crashes at the cost of potentially slower execution time.

        The dir is created when defined if necessary.
        """
        value = os.path.expanduser(str(value))
        _singleton_cli.WritableOrCreableDirAction.assert_valid_value(value)
        return value

    # Base dir for external binaries (e.g., codecs or other tools)
    default_external_binary_dir = os.path.join(calling_script_dir, "bin")
    default_external_binary_dir = default_external_binary_dir \
        if _singleton_cli.ReadableDirAction.check_valid_value(default_external_binary_dir) else None
    # (it has no default if there is no bin/ folder next to the script)
    ini.set_computed_default("external_bin_base_dir", default_external_binary_dir)

    @OptionsBase.property(action=_singleton_cli.ReadableDirAction, required=False)
    def external_bin_base_dir(self, value) -> str:
        """External binary base dir.

        In case a centralized repository is defined at the project or system level.
        """
        value = os.path.expanduser(str(value))
        _singleton_cli.ReadableDirAction.assert_valid_value(value)
        return value

    # Output plots dir
    @OptionsBase.property(action=_singleton_cli.WritableOrCreableDirAction)
    def plot_dir(self, value) -> str:
        """Directory to store produced plots.
        """
        value = self.normalize_dir_value(value=value)
        _singleton_cli.WritableOrCreableDirAction.assert_valid_value(value)
        return value

    # Output analysis dir
    @OptionsBase.property(action=_singleton_cli.WritableOrCreableDirAction)
    def analysis_dir(self, value) -> str:
        """Directory to store analysis results.
        """
        value = self.normalize_dir_value(value=value)
        _singleton_cli.WritableOrCreableDirAction.assert_valid_value(value)
        return value


@_singleton_cli.property_class(OptionsBase)
class RayOptions:
    """Options related to the ray library, used for parallel/distributed computing
    only when --ssh_cluster_csv_path (or, equivalently --ssh_csv) are employed.
    """

    @OptionsBase.property("ssh_csv", type=str, default=None)
    def ssh_cluster_csv_path(self, value) -> str | None:
        """Path to the CSV file containing a enb ssh cluster configuration.
        See https://miguelinux314.github.io/experiment-notebook/cluster_setup.html.
        None means no cluster, also when an `enb.ini` file selects one.
        """
        if value is None:
            return None
        if not os.path.exists(value):
            print(f"Selected ssh_cluster_csv_path={repr(value)}, but it is not a valid file. "
                  f"Setting to None instead.")
            value = None
        return value

    @OptionsBase.property(type=int)
    def ray_head_cpus(self, value) -> int | None:
        """Number of CPUs that the head of a ray cluster started by `enb run` offers for computation (it defaults to
        cpu_limit, or all of them if that is not set). 0 is allowed: the head then only coordinates, and the rows are
        computed by the remote nodes of the cluster. With 0, every dataset entry must be allowed to some node (see the
        `datasets` column of the cluster CSV), or enb stops instead of waiting forever for a CPU.
        """
        if value is None:
            return None
        value = int(value)
        if value < 0:
            raise ValueError(f"ray_head_cpus must be 0 or greater, not {value}.")
        return value

    @OptionsBase.property(type=str)
    def ray_temp_dir(self, value) -> str | None:
        """Folder where the head of ray keeps its temporary files, including the objects that do not fit in the
        object store and are spilled to disk (`<dir>/session_*/ray_spilled_objects`). Ray's default is /tmp/ray (in
        a container, the container's own storage: mount a big disk there, e.g., with
        `enb run --engine-opts "-v /big/disk/ray:/tmp/ray"`).
        """
        return value if value else None

    @OptionsBase.property(type=float)
    def ray_object_store_gb(self, value) -> float | None:
        """Size in GB of the ray object store of the head and the nodes started by `enb run` (ray's default, a
        fraction of the RAM, if not set). What does not fit is spilled to disk, see ray_temp_dir.
        """
        if value is None:
            return None
        value = float(value)
        if value <= 0:
            raise ValueError(f"ray_object_store_gb must be greater than 0, not {value}.")
        return value

    @OptionsBase.property(type=float)
    def ray_rejoin_seconds(self, value) -> float:
        """While a stage of a cluster run by `enb run` runs, a missing node (off, rebooted, unreachable or whose setup
        failed) is tried again after this many seconds, a wait that doubles with each failure up to 30 minutes.
        0: each node is only tried once per stage.
        """
        value = float(value)
        if value < 0:
            raise ValueError(f"ray_rejoin_seconds must be 0 or greater, not {value}.")
        return value

    @OptionsBase.property(action="store_true")
    def disable_swap(self, value) -> bool:
        """If this flag is used, then swap memory will not be allowed by ray. By default, swap memory is enabled.
        Note that your system may become unstable if swap memory is used (specially a big portion thereof).
        """
        return _parse_bool(value)

    @OptionsBase.property(type=str)
    def worker_script_name(self, value: str) -> str:
        """Base name of ray's worker scripts, invoked to run tasks in parallel processes.
        You don't need to change this unless you want to use custom ray workers.
        """
        if value != os.path.basename(value):
            raise SyntaxError("The worker_script_name parameter must be a base name, i.e., a file name "
                              f"including any extension, and without any path indication. Found {value} instead")
        return str(value)

    @OptionsBase.property(type=float)
    def preshutdown_wait_seconds(self, value) -> float:
        """A wait period (seconds) can be held before shutting down ray. This allows displaying messages produced by
        child processes (e.g., stack traces) in case of abrupt termination of enb client code.
        """
        return max(float(value), 0.0)

    @OptionsBase.property(action=_singleton_cli.PositiveIntegerAction)
    def ray_port(self, value) -> int:
        """Ray port and first port that need to be open in case a cluster
        is to be set up. Refer to https://miguelinux314.github.io/experiment-notebook/cluster_setup.html
        for further information on this.
        """
        _singleton_cli.PositiveIntegerAction.assert_valid_value(value)
        return int(value)

    @OptionsBase.property(action=_singleton_cli.PositiveIntegerAction)
    def ray_port_count(self, value) -> int:
        """Total number of consecutive ports that can be assumed to be open after `ray_port`.
        For instance, if `ray_port` is 11000 and `ray_port_count` is 1000, then
        ports 11000-11999 will be used for parallelization and (if so-configured) enb clusters.
        """
        _singleton_cli.PositiveIntegerAction.assert_valid_value(value)
        return int(value)


@_singleton_cli.property_class(OptionsBase)
class LoggingOptions(OptionsBase):
    """Options controlling what and how is printed and/or logged to files.
    """

    @OptionsBase.property(type=str, choices=_logging_level_names)
    def selected_log_level(self, value) -> str:
        """Maximum log level / minimum priority required when printing messages (before applying `verbose`, which
        shows one more level per repetition).
        """
        from .._console import log

        value = str(value)
        log.logger.selected_log_level = log.get_level(name=value, lower_priority=float(self.verbose or 0))
        return value

    @OptionsBase.property(type=str, choices=_logging_level_names)
    def default_print_level(self, value) -> str:
        """Selects the default log level equivalent to a regular print-like message. It is most effective
        when combined with log_print set to True.
        """
        return str(value)

    @OptionsBase.property(type=_parse_bool, choices=[True, False])
    def log_level_prefix(self, value) -> bool:
        """If True, logged messages include a prefix, e.g., based on their priority.
        """
        from .._console import log

        log.logger.show_prefixes = _parse_bool(value)
        return log.logger.show_prefixes

    @OptionsBase.property(type=str, choices=_logging_level_names)
    def show_prefix_level(self, value) -> None:
        """If True, a prefix indicating the priority level of each message is shown 
        preceding those messages.
        """
        from .._console import log

        log.logger.show_prefix_level = log.logger.get_level(value)
        
    @OptionsBase.property(type=_parse_bool, choices=[True, False])
    def estimate_progress(self, value) -> bool:
        """If True (the default), the live box of `enb run` shows how much of each stage and table is already stored
        in the persistence, as a small bar, estimated from the rows that each table needed the last time that it ran
        (while the script of the stage does not change) and from a check of the stages that nothing is known about, which
        runs in the background with the lowest priority and a time limit. Set it to False to not read or write these
        estimates and not check anything.
        """
        return _parse_bool(value)

    @OptionsBase.property(type=_parse_bool, choices=[True, False])
    def live_screen(self, value) -> bool:
        """If True (the default), `enb run` in a terminal with -v or more uses the whole screen for the progress: the
        box with the stages and the tables at the top and the log messages, with the time since the start, in an area
        at the bottom that can be scrolled with PgUp and PgDn. Nothing of it is left in the scrollback; the log and the
        final box are written when the stage ends. Set it to False to write the progress in the scrollback as it goes.
        """
        return _parse_bool(value)

    @OptionsBase.property(type=_parse_bool, choices=[True, False])
    def force_live_progress(self, value) -> bool:
        """If True, the progress panels shown by Table are forced to be updated live
        even if the output is not an interactive terminal.
         
        Enabling this option will significantly increase the size of any log file
        to which the output is redirected, because the output will include the periodic
        screen writes and deletions produced, e.g., every second.
        """
        return _parse_bool(value)


class Options(GeneralOptions, ExecutionOptions, DirOptions, RayOptions, LoggingOptions):
    """Class of the `enb.config.options` object, which exposes
    options for all modules, allowing CLI-based parameter setting.

    Classes wishing to expand the set of global options can be defined above,
    using the @OptionsBase.property decorator for new properties.
    Making :class:`Options` inherit from those classes is optional,
    but allows IDEs to automatically
    detect available properties in `enb.config.options`.

    Parameters in this class should defined so that no positional or otherwise mandatory
    arguments. This is due to interactions with ray for parallelization purposes, which
    results in `sys.argv` differing in the orchestrating and host processes.
    """
    pass


def set_options(new_option_dict: object) -> None:
    """Update global options with a dictionary of values
    """
    if Options() is not new_option_dict:
        for k, v in new_option_dict.__dict__.items():
            Options().__setattr__(k, v)


