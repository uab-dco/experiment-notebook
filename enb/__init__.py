#!/usr/bin/env python3
"""Experiment notebook (enb) library.

Please see https://github.com/miguelinux314/experiment-notebook
for further information.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2020/03/31"

# pylint: disable wrong-import-position

import warnings as _warnings
import atexit as _atexit
import os as _os
import signal as _signal
import sys as _sys
import appdirs as _appdirs
import numpy as _np
import builtins as _builtins


def _end_with_failed_rows() -> None:
    """Exit hook: if rows failed, list them and make the script fail (see enb.tables.failed_rows)."""
    failures = _sys.modules.get("enb.tables._failures")
    if failures is not None:
        failures.at_exit()


# Registered before any other hook of enb, so that it runs after all of them
_atexit.register(_end_with_failed_rows)


def _end_by_sigint() -> None:
    """End the process as one that Ctrl-C stopped: killed by SIGINT (a shell shows 130, and `make` and scripts that call this
    one stop too), not with an ordinary failure status."""
    try:
        _atexit._run_exitfuncs()  # pylint: disable=protected-access  # the cleanups (temp dirs, workers) of a normal exit
        _sys.stdout.flush()
        _sys.stderr.flush()
    except Exception:  # pylint: disable=broad-except
        pass
    try:
        if _os.name != "nt":  # on Windows, os.kill(SIGINT) would end it with status 2
            _signal.signal(_signal.SIGINT, _signal.SIG_DFL)
            _os.kill(_os.getpid(), _signal.SIGINT)
    except (OSError, ValueError):
        pass
    _os._exit(130)  # pylint: disable=protected-access


def _quiet_interrupt_hook() -> None:
    """Ctrl-C while enb is still being imported (it takes seconds) ends with one line, not with a traceback of the import.
    :func:`enb.parallel._interrupt.install_excepthook` recognizes this hook and keeps it (it says the same)."""
    if _sys.excepthook is not _sys.__excepthook__:
        return  # somebody else's hook: leave it alone

    def excepthook(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            _sys.stderr.write("enb: interrupted (Ctrl-C), stopping.\n")
            _sys.stderr.flush()
            _end_by_sigint()
            return
        _sys.__excepthook__(exc_type, exc_value, exc_traceback)

    excepthook._enb_interrupt_hook = True  # pylint: disable=protected-access
    _sys.excepthook = excepthook


_quiet_interrupt_hook()

# Make all warnings errors
_np.seterr(all="raise")
_warnings.simplefilter('error', UserWarning)

# Current installation dir of enb
enb_installation_dir = _os.path.dirname(_os.path.abspath(__file__))

# User configuration dir (e.g., ~/.config/enb in many linux distributions)
user_config_dir = _os.path.join(
    _os.path.abspath(_os.path.expanduser(_appdirs.user_config_dir())), "enb")
if not _os.path.exists(user_config_dir):
    _os.makedirs(user_config_dir, exist_ok=True)
if not _os.path.isdir(user_config_dir):
    print(
        f"[enb.__init__.py]: user_config_dir={user_config_dir} "
        f"is not a directory or could not be created.")

# Absolute, real path to the calling script's dir.
# Configuration files present here will overwrite
# those in `user_config_dir`.
calling_script_dir = _os.path.realpath(
    _os.path.dirname(_os.path.abspath(_sys.argv[0]))) \
    if _sys.argv[0] else _os.getcwd()

# Are we currently running the main enb CLI or the CLI for a host script?
# True means main enb CLI.
def _is_python_m_enb() -> bool:
    """True for `python -m enb ...`: while the package is imported, Python still gives "-m" as the script name."""
    if _sys.argv[0] != "-m":
        return False
    arguments = list(getattr(_sys, "orig_argv", []))  # Python >= 3.10
    for position, argument in enumerate(arguments[1:], start=1):
        if argument == "-m":
            return position + 1 < len(arguments) and arguments[position + 1] == "enb"
        if argument == "-menb":
            return True
        if not argument.startswith("-"):
            return False
    return False


is_enb_cli = _os.path.basename(_sys.argv[0]) in ["__main__.py", "enb"] or _is_python_m_enb()

# Data dir
default_base_dataset_dir = _os.path.join(calling_script_dir, "datasets")

#: Folders that older projects have at their root, before everything that the stages produce was put in `output/`
_LEGACY_OUTPUT_FOLDERS = ("persistence", "plots", "analysis")


def _project_output_layout(root: str) -> str:
    """"output" for a project that has the folder `output/` or none of the folders of the former layout (`persistence/`, `plots/`
    and `analysis/` at its root); else "legacy": a project that already has results keeps where they are."""
    if _os.path.isdir(_os.path.join(root, "output")):
        return "output"
    if any(_os.path.isdir(_os.path.join(root, folder)) for folder in _LEGACY_OUTPUT_FOLDERS):
        return "legacy"
    return "output"


_layout_root = calling_script_dir if not is_enb_cli else "."
output_layout = _project_output_layout(_layout_root)
#: Folder with everything that the stages produce: the raw results in `persistence/`, and a folder for each stage with its plots and the
#: tables that they show (the same base name, e.g. `output/s1_compress/saving_by_cohort.pdf` and `.csv`)
default_output_dir = _os.path.join(_layout_root, "output")
_script_name = _os.path.basename(_sys.argv[0])[:-len(".py") if _sys.argv[0].endswith(".py") else None]

if output_layout == "output":
    default_persistence_dir = _os.path.join(default_output_dir, "persistence")
    default_output_plots_dir = default_output_dir if _os.path.basename(_sys.argv[0]) == "enb" \
        else _os.path.join(default_output_dir, _script_name)
    default_analysis_dir = default_output_plots_dir
else:
    # Persistence dir (default: persistence/)
    default_persistence_dir = _os.path.join(calling_script_dir, "persistence")
    if _os.path.basename(_sys.argv[0]) == "enb":
        default_output_plots_dir = _os.path.join(calling_script_dir if not is_enb_cli else ".", "plots")
        default_analysis_dir = _os.path.join(calling_script_dir if not is_enb_cli else ".", "analysis")
    else:
        # Plots dir (default: plots/<script_name>)
        default_output_plots_dir = _os.path.join(calling_script_dir if not is_enb_cli else ".", "plots", _script_name)
        # Analysis dir (default: analysis/<script_name>)
        default_analysis_dir = _os.path.join(calling_script_dir if not is_enb_cli else ".", "analysis", _script_name)

# Fix getcwd for the specific case enb is imported from the sphinx documentation tool
if _os.path.basename(_sys.argv[0]) == "sphinx-build":
    default_persistence_dir = _os.path.join(_os.getcwd(), "build",
                                            f"persistence_{_os.path.basename(_sys.argv[0])}")
    default_base_dataset_dir = _os.path.join(_os.getcwd(), "build", "datasets")
    default_output_plots_dir = _os.path.join(_os.getcwd(), "build", "plots")
    default_analysis_dir = _os.path.join(_os.getcwd(), "build", "analysis")

# pylint: disable=wrong-import-position
# Basic tools among core modules
from . import _misc
# Global configuration modules
from . import config
# Logging tools
from ._console import log as _log
from ._console.log import logger
# Paralellization modules
from . import parallel
from .parallel import _ray as _parallel_ray
# Live progress display
from ._console import reporting as _reporting
from ._console import progress as _progress
from ._console import startup as _startup
from ._console import steps as _steps
from ._console import screen as _screen
from ._console import hosted as _hosted
from ._console import estimate as _estimate
from ._console.steps import step, steps

# Temporary fix until the dill library is fixed
parallel.parallel_fix_dill_crash()

# Setup logging so that it is used from here on. Done here to avoid circular dependencies.
logger.selected_log_level = _log.get_level(
    name=config.options.selected_log_level,
    lower_priority=config.options.verbose)
logger.show_prefixes = config.options.log_level_prefix
logger.show_prefix_level = logger.get_level(
    name=config.options.show_prefix_level)

# Redirect print calls to enb's logger
_builtins.print = logger.print_to_log

# Remaining core modules
from . import tables
from . import datasets
from . import experiments
## Data analysis (e.g., plotting) modules
from . import analysis
## Compression modules
from . import compression
from . import tools
# Plugin and template support
from . import plugins

from . import _stages
from ._console import settings as _settings
from ._console.settings import Settings, settings
from ._console.boxes import report_table
from .datasets import Dataset
from .tables import Table
from .experiments import Experiment
from .analysis import Analysis
from ._stages import run_stage
from . import reports
from .reports import build_report

# Setup to be run only when enb is imported in the main process
if not _parallel_ray.is_parallel_process():
    if config.ini.all_ini_paths:
        _log.info(f"Additional .ini files employed: {', '.join(repr(p) for p in config.ini.all_ini_paths)}.")

    __file__ = _os.path.abspath(__file__)
    if not is_enb_cli:
        # The project root is the working dir (by default, the folder of the script)
        _project_root = config.aoptions.resolve_project_root(config.options.project_root)
        _os.chdir(_project_root if _os.path.isdir(_project_root) else calling_script_dir)

    # A script may select (or deselect) a cluster after importing enb, so these two are needed in any case:
    # ray is stopped at exit if it was started, and the list of modules loaded so far is passed to any possible
    # ray remote nodes so that they don't attempt to load them again.
    _atexit.register(_parallel_ray.stop_ray)
    # pylint: disable=protected-access
    config.options._initial_module_names = list(
        m.__name__ for m in _sys.modules.values() if
        hasattr(m, "__name__"))
    if _parallel_ray.is_ray_enabled():
        logger.info(f"Using ray for parallelization (CPU limit: {config.options.cpu_limit})\n")
    else:
        logger.info(f"Using pathos for parallelization (CPU limit: {config.options.cpu_limit})\n")

    _misc.capture_usr1()
    parallel._interrupt.install_excepthook()
    _stages.install()
    _hosted.begin_stage()

# Run the setter functions on the default values too, allowing validation and normalization
config.options.run_setters()

# Remote process invoked with ray need to have some imports added
_parallel_ray.fix_imports()
