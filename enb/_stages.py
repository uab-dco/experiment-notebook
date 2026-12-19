#!/usr/bin/env python3
"""Private: running a stage script: check mode (`enb check`), what is done when the script ends
(the declared analyses are drawn), :func:`run_stage` and the report manifest.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import functools
import inspect
import os
import sys
import threading
import enb
from enb.config import options

if TYPE_CHECKING:
    from typing import Any, NoReturn
    from types import TracebackType
    from enb.tables import Table


#: Environment variable that `enb check` sets in the scripts it runs: they stop at the first table computation
CHECK_ENV = "ENB_CHECK"
#: Environment variable that `enb report` sets (with CHECK_ENV) in the scripts it runs: the path of the JSON file where
#: they write what they declared (see :func:`report_manifest`) when they end
REPORT_MANIFEST_ENV = "ENB_REPORT_MANIFEST"


class CheckStop(SystemExit):
    """Raised when a script that is being checked (see :func:`is_check_mode`) tries to compute a table: the script
    ends there with exit code 0 (the declared datasets are then reported)."""

    def __init__(self) -> None:
        super().__init__(0)


def is_check_mode() -> bool:
    """True if the script runs under `enb check`: it must not compute anything."""
    return os.environ.get(CHECK_ENV) == "1"


def stop_if_checking(table: Table | None = None) -> None:
    """Stop the script (see :class:`CheckStop`) if it is being checked."""
    if is_check_mode():
        if table is not None:
            table._was_get_df_called = True  # pylint: disable=protected-access
        _check_stopped[0] = True
        raise CheckStop()


_registry = {"datasets": [], "analyses": []}
_failed = [False]  # True once the script ended with an uncaught exception or called sys.exit with an error code
_check_stopped = [False]  # True if a script under `enb check` was stopped at the first computation of a table
_lock = threading.Lock()


# ---------------------------------------------------------------------------------------------------------------
# Running what was declared

def run_stage() -> None:
    """Run what the script declared and has not run yet: the analyses (computing their experiments if needed).
    Calling it is optional: it is called automatically when the script ends normally."""
    from enb.analysis.plots import Analysis  # pylint: disable=import-outside-toplevel
    analyses = [a for a in _registry["analyses"] if isinstance(a, Analysis)]
    steps = enb._console.steps
    for analysis in analyses:  # what is going to be done is known: the checklist of the stage shows it
        plan_analysis(analysis)
    for analysis in analyses:
        # All the tables first: if some row fails, no plot is drawn (see enb.tables.failed_rows)
        analysis.compute_table()
    for analysis in analyses:
        with steps.STEPS.step(_plots_label(analysis), _plots_detail(analysis), kind=steps.PLOTS):
            analysis.run()


def plan_analysis(analysis: Any) -> None:
    """List what an analysis is going to do (its table and its plots) in the steps of the stage, as soon as it is
    declared and again when it has more plots."""
    steps = enb._console.steps
    if analysis.experiment is not None:
        steps.STEPS.plan(steps.TABLE, type(analysis.experiment).__name__, steps.describe_table(analysis.experiment))
    if analysis.plots:
        steps.STEPS.plan(steps.PLOTS, _plots_label(analysis), _plots_detail(analysis))


def _plots_label(analysis: Any) -> str:
    """The name of the step of the plots of an analysis."""
    return f"plots of {type(analysis.experiment).__name__}" if analysis.experiment is not None else "plots"


def _plots_detail(analysis: Any) -> str:
    return f"{len(analysis.plots)} plot{'s' if len(analysis.plots) != 1 else ''}"


def _short_path(path: str) -> str:
    """`path` relative to the working folder if it is inside it, to keep reports short and free of user names."""
    relative = os.path.relpath(path)
    return path if relative.startswith("..") else relative


def _format_bytes(count: float) -> str:
    for unit in ("B", "kB", "MB", "GB"):
        if count < 1000 or unit == "GB":
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1000


def table_report_lines(table: Table) -> list[str]:
    """The lines that tell what a table has already stored (nothing is computed: only the manifest and the keys
    of the stored rows are read), or an empty list if the table is not stored."""
    status = table.persistence_status()
    if not status["persistent"]:
        return []
    name = status["table"]
    folder = os.path.relpath(status["folder"])
    if not status["exists"]:
        text = f"nothing stored yet in {folder}"
        if status.get("expected_rows") is not None:
            text += f"; {status['expected_rows']} rows to compute"
        return [f"Table {name}: {text}."]
    parts = [f"{status['stored_rows']} rows stored in {folder} ({_format_bytes(status['size_bytes'])})"]
    if status.get("expected_rows") is not None:
        done = status["expected_stored"]
        parts.append(f"{done} of {status['expected_rows']} expected rows are stored"
                     + (f", {status['expected_rows'] - done} to compute" if done < status["expected_rows"] else ""))
    if status["new_columns"]:
        parts.append(f"new columns to compute: {', '.join(status['new_columns'])}")
    if status["removed_columns"]:
        parts.append(f"stored columns that are no longer defined ("
                     + ("kept: keep_removed_columns" if options.keep_removed_columns else "they will be removed")
                     + f"): {', '.join(status['removed_columns'])}")
    if status["empty_cells"]:
        parts.append("columns with empty cells (computed again): " + ", ".join(
            f"{c} ({n})" for c, n in status["empty_cells"].items()))
    if len(parts) == 1:
        parts.append("all the columns are stored")
    return [f"Table {name}: " + "; ".join(parts) + "."]


#: Names of the folders of a project where LaTeX documents (reports, slides) are looked for
DOCUMENT_FOLDERS = ("report", "slides")


def _project_folder() -> str:
    return getattr(options, "project_root", None) or os.getcwd()


def _documents() -> list[tuple[str, str | None]]:
    """The main LaTeX files of the project (those with a \\documentclass) in its report and slides folders, as
    (path of the .tex, path of its PDF or None): the files directly in those folders (`report/main.tex`) and those in
    a folder of their own (`report/<name>/main.tex`, as `enb report` builds them). The PDF is looked for next to the
    source and in its `build` folder."""
    found = []
    for name in DOCUMENT_FOLDERS:
        base = os.path.join(_project_folder(), name)
        if not os.path.isdir(base):
            continue
        folders = [base] + [os.path.join(base, entry) for entry in sorted(os.listdir(base))
                            if entry != "build" and os.path.isdir(os.path.join(base, entry))]
        for folder in folders:
            for entry in sorted(os.listdir(folder)):
                path = os.path.join(folder, entry)
                if not entry.endswith(".tex") or not os.path.isfile(path):
                    continue
                try:
                    with open(path, encoding="utf-8", errors="replace") as file:
                        if "\\documentclass" not in file.read(20000):
                            continue
                except OSError:
                    continue
                stem = entry[:-len(".tex")]
                pdfs = [p for p in (os.path.join(folder, stem + ".pdf"), os.path.join(folder, "build", stem + ".pdf"))
                        if os.path.isfile(p)]
                found.append((path, max(pdfs, key=os.path.getmtime) if pdfs else None))
    return found


#: The reports that `enb report` builds by default, each in `report/<name>/`: name and main file
DEFAULT_DOCUMENTS = (("default_report", "report.tex"), ("default_slides", "slides.tex"))


def checklist() -> list[tuple[str, str]]:
    """What is done and what is left in the project, from what the script declared and what is on disk, without
    computing anything: a list of `(mark, text)` where mark is "x" (done), " " (to do) or "?" (cannot be known)."""
    from enb.analysis.plots import Analysis  # pylint: disable=import-outside-toplevel
    from enb.datasets.dataset import DatasetError  # pylint: disable=import-outside-toplevel
    items = []
    for dataset in _registry["datasets"]:
        try:
            dataset.check()
            items.append(("x", f"dataset {_short_path(dataset.root)} found, no empty cohort"))
        except DatasetError as error:
            items.append((" ", f"dataset {_short_path(dataset.root)}: {error}"))
    if not _registry["datasets"]:
        items.append((" ", "no dataset declared (enb.Dataset)"))
    newest_data = 0.0
    for table in enb.tables.declared_tables():
        try:
            status = table.persistence_status()
        except Exception:  # pylint: disable=broad-except
            continue
        if not status["persistent"]:
            continue
        name = status["table"]
        newest_data = max(newest_data, status.get("modified", 0.0))
        pending = bool(status["new_columns"] or status["empty_cells"])
        if not status["exists"]:
            items.append((" ", f"table {name} computed (nothing stored yet)"))
        elif status["expected_rows"] is not None:
            left = status["expected_rows"] - status["expected_stored"]
            items.append(("x" if not left and not pending else " ",
                          f"table {name} computed ({status['expected_stored']} of {status['expected_rows']} rows"
                          + ("; columns to compute" if pending else "") + ")"))
        else:
            items.append(("?" if not pending else " ", f"table {name} has {status['stored_rows']} rows stored"
                          + ("; columns to compute" if pending else " (how many it needs is not known until it runs)")))
    figures = []
    for analysis in [a for a in _registry["analyses"] if isinstance(a, Analysis)]:
        for (spec, _), paths in zip(analysis.plots, analysis.figure_paths()):
            drawn = [p for p in paths if os.path.isfile(p)]
            figures.extend(drawn)
            if len(drawn) == len(paths):
                stale = [p for p in drawn if os.path.getmtime(p) < newest_data]
                items.append((" " if stale else "x", f"plot {spec!r} drawn" +
                              (" (older than the stored data: draw it again)" if stale else "")))
            else:
                items.append((" ", f"plot {spec!r} drawn ({len(paths) - len(drawn)} of {len(paths)} figure files missing)"))
    newest_figure = max((os.path.getmtime(p) for p in figures), default=0.0)
    documents = _documents()
    for path, pdf in documents:
        label = os.path.relpath(path, _project_folder())
        hint = "; run `enb report`" if os.path.basename(os.path.dirname(path)) in dict(DEFAULT_DOCUMENTS) else ""
        if pdf is None:
            items.append((" ", f"{label} built (no PDF yet{hint})"))
        elif os.path.getmtime(pdf) < max(os.path.getmtime(path), newest_figure):
            items.append((" ", f"{label} built (its PDF is older than the source or the figures{hint})"))
        else:
            items.append(("x", f"{label} built (up to date)"))
    if not documents:
        items.append(("?", "no report or slides (no LaTeX document in report/ or slides/): "
                           "`enb report` builds report/default_report and report/default_slides"))
    return items


def check_report() -> tuple[list[str], bool]:
    """Check what the script declared, without computing anything: the datasets, the plots (unknown options and
    columns) and what the tables have already stored. Return the lines of the report and whether all of them are fine."""
    from enb.analysis.plots import Analysis  # pylint: disable=import-outside-toplevel
    from enb.datasets.dataset import DatasetError  # pylint: disable=import-outside-toplevel
    lines, ok = [], True
    for dataset in _registry["datasets"]:
        try:
            report = dataset.check()
            lines.append(f"Dataset {_short_path(report['root'])}: " + ", ".join(
                f"{name}: {count} file{'s' if count != 1 else ''}" for name, count in report["counts"].items()))
        except DatasetError as error:
            ok = False
            lines.append(f"Dataset {_short_path(dataset.root)}: ERROR {error}")
    if not _registry["datasets"]:
        lines.append("No dataset declared (enb.Dataset).")
    for table in enb.tables.declared_tables():
        try:
            lines.extend(table_report_lines(table))
        except Exception as error:  # pylint: disable=broad-except
            lines.append(f"Table {type(table).__name__}: its persistence could not be read ({error}).")
    for analysis in [a for a in _registry["analyses"] if isinstance(a, Analysis)]:
        for (spec, _), paths in zip(analysis.plots, analysis.figure_paths()):
            lines.append(f"Plot {spec!r}" + (f" group_by={spec.group_by!r}" if spec.group_by else "") +
                         " -> " + ", ".join(map(_short_path, paths)))
        for spec, transform in analysis.plots:
            for problem in analysis.problems(spec, transform):
                ok = False
                lines.append(f"ERROR {problem}")
    lines.append("Checklist:")
    lines.extend(f"  [{mark}] {text}" for mark, text in checklist())
    if _check_stopped[0]:
        lines.append("The script stopped at the first computation of a table: what it declares after that point "
                     "was not checked.")
    return lines, ok


def report_manifest() -> dict[str, Any]:
    """What the script declared, as plain data (JSON-able) for the documents built by `enb report`: the project, its
    settings, the persisted tables (name, rows, columns) and the plots with the figure and table files that they write
    (absolute paths, whether they exist yet or not). Nothing is computed."""
    from enb.analysis.plots import Analysis  # pylint: disable=import-outside-toplevel
    import datetime  # pylint: disable=import-outside-toplevel
    tables = []
    for table in enb.tables.declared_tables():
        try:
            status = table.persistence_status()
            if not status["persistent"]:
                continue
            columns = [c for c in table._persistent_columns()  # pylint: disable=protected-access
                       if not c.startswith("__") and c not in ("row_created", "row_updated")]
        except Exception:  # pylint: disable=broad-except
            continue
        tables.append(dict(name=status["table"], rows=status["stored_rows"], columns=columns,
                           folder=status["folder"], expected_rows=status["expected_rows"]))
    plots = []
    for analysis in [a for a in _registry["analyses"] if isinstance(a, Analysis)]:
        plots.extend(analysis.report_plots())
    from enb import _report_keys  # pylint: disable=import-outside-toplevel
    script = os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    number, stage = _report_keys.stage_of_script(script) if script else ("", "")
    for plot in plots:  # the stage that declares them is part of the key that chooses them (see enb._report_keys)
        plot["stage"], plot["stage_number"] = stage or None, number
    _report_keys.assign_keys(plots)
    root = os.path.abspath(_project_folder())
    return dict(project=os.path.basename(root), project_root=root, date=datetime.date.today().isoformat(),
                settings=enb.settings().as_dict(), tables=tables, plots=plots)


def _write_report_manifest() -> None:
    """If `enb report` asked for it (see REPORT_MANIFEST_ENV), write the manifest of what the script declared."""
    path = os.environ.get(REPORT_MANIFEST_ENV)
    if not path:
        return
    import json  # pylint: disable=import-outside-toplevel
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as file:
            json.dump(report_manifest(), file, indent=1, default=str)
    except Exception as error:  # pylint: disable=broad-except
        sys.stderr.write(f"Could not write the report manifest {path}: {error}\n")


def _is_test_runner() -> bool:
    """True if this process is `python -m unittest` or `python -m pytest` (or the pytest executable): the analyses
    declared by tests are fixtures, and are not drawn when the test runner ends."""
    main = sys.modules.get("__main__")
    name = getattr(getattr(main, "__spec__", None), "name", None) or ""
    script = os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    return name in ("unittest.__main__", "pytest.__main__") or script in ("pytest", "py.test")


def _exit_now() -> None:
    """End with a failing status from an exit handler, which cannot change it otherwise: the handlers that are still to
    run are skipped, so their temporary files are removed here."""
    enb._console.screen.stop_screen()
    enb.parallel._remove_worker_records()  # pylint: disable=protected-access
    os._exit(1)


def _at_exit() -> None:
    """Called when the main process ends: report the check, or run what is pending, unless the script failed.

    The order of the exit hooks matters (they run last registered first): this one is registered when enb is imported,
    after the hooks of the pool of workers (enb.parallel) and of the stores of the persistence, which are registered
    when enb is imported too, and of Ray, so that the plots (and the tables that they need) are computed with all of
    them still working."""
    if _failed[0]:
        enb._console.screen.stop_screen()
        return
    if is_check_mode():
        _write_report_manifest()
        lines, ok = check_report()
        for line in lines:
            sys.stdout.write(line + "\n")
        sys.stdout.flush()
        if not ok:
            _exit_now()
        return
    if _is_test_runner():
        return
    if any(not getattr(a, "done", True) for a in _registry["analyses"]):
        try:
            run_stage()
        except BaseException:  # pylint: disable=broad-except
            # An exception in an exit handler does not change the exit status: the stage must still be seen as failed
            import traceback
            traceback.print_exc()
            sys.stdout.flush()
            sys.stderr.flush()
            _exit_now()
    _write_report_manifest()  # `enb run` asks for it: it builds the reports from what its stages tell
    enb._console.settings.show_final()


def install() -> None:
    """Install the hooks: the automatic run at exit, the check mode, and the record of the tables that were already
    computed with get_df(). Called once from `enb/__init__.py`, in the main process."""
    import atexit

    def wrap(cls: type[Table]) -> None:
        original = cls.get_df
        if getattr(original, "_enb_declarative", False):
            return

        signature = inspect.signature(original)

        @functools.wraps(original)
        def get_df(self, *args, **kwargs):
            stop_if_checking(self)
            try:
                # Positional and keyword arguments are treated alike (get_df(None, False), get_df(fill=False, all=True))
                bound = signature.bind(self, *args, **kwargs)
            except TypeError:
                return original(self, *args, **kwargs)  # the original reports the mistake
            arguments = bound.arguments
            if arguments.get("all"):
                return original(self, *args, **kwargs)  # the stored table as is: no dataset, nothing to remember
            # Experiments call it `files` (and still accept `target_indices`)
            name = "files" if "files" in signature.parameters else "target_indices"
            explicit = arguments.get(name)
            if explicit is None:
                explicit = arguments.get("target_indices")
            dataset = getattr(self, "dataset", None)
            if explicit is None and dataset is not None and hasattr(dataset, "files"):
                arguments[name] = dataset.files()
            df = original(*bound.args, **bound.kwargs)
            # A plain table without inputs of its own only knows them from the call: its Analysis plots that result
            if (explicit is None or (dataset is None and name == "target_indices")) \
                    and arguments.get("tasks") is None and arguments.get("fill") is not False:
                # What a later enb.Analysis(table) plots: the whole table, as the last (also overwriting) call left it
                self._enb_last_df = df
            return df

        get_df._enb_declarative = True
        cls.get_df = get_df

    wrap(enb.tables.Table)
    wrap(enb.experiments.Experiment)

    original_exit = sys.exit

    def exit_recording_errors(status: object = None) -> NoReturn:
        # A script that ends with an error code must not run what it declared when it exits
        if status not in (None, 0):
            _failed[0] = True
        original_exit(status)

    sys.exit = exit_recording_errors

    previous_excepthook = sys.excepthook

    def excepthook(exc_type: type[BaseException], exc_value: BaseException,
                   exc_traceback: TracebackType | None) -> None:
        _failed[0] = True
        previous_excepthook(exc_type, exc_value, exc_traceback)

    sys.excepthook = excepthook
    atexit.register(_at_exit)
