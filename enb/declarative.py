#!/usr/bin/env python3
"""Declarative interface of enb: datasets with named cohorts, analyses with plot specifications, and the automatic run
of what a script declared.

A script only declares what it needs; enb runs it, at the end of the script or when ``enb.run_stage()`` is called::

    data = enb.Dataset("datasets", cohorts={"scenes": "raw/**/*.raw", "masks": "mask*/**/*.raw"})
    experiment = MyExperiment(codecs=codecs, dataset_paths=data["scenes"])
    analysis = enb.Analysis(experiment, style="ieee")
    analysis.transform("only8bit", lambda df: df[df.type_name == "u8be"])
    analysis.plot(enb.Scatter("bpppc", "compression_time_seconds", group_by="task_label"), transform="only8bit")
    analysis.plot(enb.Boxplot("bpppc", group_by="task_label", baseline="LZMA level 5"))

The table of an experiment can also be obtained at any point with ``experiment.get_df()``, which computes it right
there: what was computed that way is not computed again by the analyses or at exit.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/09"

import functools
import glob
import os
import sys
import threading

import enb
from enb.config import options

#: Environment variable that `enb check` sets in the scripts it runs: they stop at the first table computation
CHECK_ENV = "ENB_CHECK"


class DatasetError(Exception):
    """A dataset or cohort is missing, empty or misdeclared."""


class CheckStop(SystemExit):
    """Raised when a script that is being checked (see :func:`is_check_mode`) tries to compute a table: the script
    ends there with exit code 0 (the declared datasets are then reported)."""

    def __init__(self):
        super().__init__(0)


def is_check_mode():
    """True if the script runs under `enb check`: it must not compute anything."""
    return os.environ.get(CHECK_ENV) == "1"


def stop_if_checking(table=None):
    """Stop the script (see :class:`CheckStop`) if it is being checked."""
    if is_check_mode():
        if table is not None:
            table._was_get_df_called = True  # pylint: disable=protected-access
        raise CheckStop()


_registry = {"datasets": [], "analyses": []}
_failed = [False]  # True once the script ended with an uncaught exception
_lock = threading.Lock()


def _is_hidden(path, root):
    return any(part.startswith(".") or part == "__pycache__" for part in os.path.relpath(path, root).split(os.sep))


class Cohort:
    """A named group of the files of a :class:`Dataset`: iterate it, or take its :meth:`files`.

    What defines it (`patterns`) can be a glob relative to the root of the dataset (a `str`), or any iterable of
    globs or paths (a list, a set, a generator, a pandas Series, ...; paths are relative to the root or absolute), or
    a function without arguments that returns such an iterable and is called every time the files are needed
    (e.g., to read them from a catalog file). An iterator or generator is read once, when the cohort is created.
    """

    def __init__(self, dataset, name, patterns):
        self.dataset = dataset
        self.name = name
        if callable(patterns):
            self._source = patterns
        elif isinstance(patterns, (str, os.PathLike)):
            self._source = [os.fspath(patterns)]
        else:
            self._source = [os.fspath(p) for p in patterns]  # also reads iterators and generators, once

    @property
    def patterns(self):
        """The globs or paths that define the cohort (the result of the function, if it was given one)."""
        source = self._source() if callable(self._source) else self._source
        if isinstance(source, (str, os.PathLike)):
            return [os.fspath(source)]
        return [os.fspath(p) for p in source]

    def files(self):
        """Sorted list of the files of the cohort (at most `options.quick` if `-q` was given), as the paths that
        tables use as indices (the same as when `get_df()` takes the dataset files by default)."""
        return [enb.atable.get_canonical_path(p) for p in self.abspaths()]

    def abspaths(self):
        """Like :meth:`files`, with absolute paths."""
        root = self.dataset.root
        found = set()
        for pattern in self.patterns:
            full = os.path.join(root, pattern)  # an absolute pattern stays as it is
            if os.path.isfile(full):  # a path that is named explicitly is always included
                found.add(os.path.abspath(full))
                continue
            for path in glob.glob(full, recursive=True):
                if os.path.isfile(path) and not _is_hidden(path, root):
                    found.add(os.path.abspath(path))
        paths = sorted(found, key=lambda p: (p.lower(), p))
        return paths[:options.quick] if options.quick else paths

    def __iter__(self):
        return iter(self.files())

    def __len__(self):
        return len(self.files())

    def __repr__(self):
        return f"Cohort({self.name!r}, {self.patterns!r}, root={self.dataset.root!r})"


class Dataset:
    """The input files of an experiment: a root folder and, optionally, named cohorts (globs relative to the root).
    Without cohorts, all the files below the root are one cohort named `all`.

    Pass it, or one of its cohorts (``data["scenes"]``), as `dataset_paths` of an experiment. `-q` (quick) is applied
    here, and a missing root or an empty cohort is an error with a clear message (see :meth:`check`). The option
    `--cohort name[,name]` (e.g. `enb run 1 --cohort scenes`) restricts the dataset as a whole to those cohorts; a
    cohort chosen in the code, ``data["scenes"]``, is not affected by it.
    """

    def __init__(self, root=None, cohorts=None):
        """
        :param root: folder of the dataset. By default, `enb.config.options.base_dataset_dir`.
        :param cohorts: dict name -> what defines the cohort: a glob relative to `root` (e.g. "raw/**/*.raw"), an
          iterable of globs or paths (a list, a generator, ...), or a function without arguments that returns one.
          None: a single cohort `all` with everything.
        """
        self.root = os.path.abspath(root if root is not None else options.base_dataset_dir)
        self.has_cohorts = cohorts is not None
        cohorts = {"all": "**/*"} if cohorts is None else cohorts
        if not cohorts:
            raise DatasetError("A dataset needs at least one cohort (or none, to use all the files).")
        self.cohorts = {name: Cohort(self, name, patterns) for name, patterns in cohorts.items()}
        with _lock:
            _registry["datasets"].append(self)

    def active_cohorts(self):
        """The cohorts that the dataset provides: all of them, or those named by the `--cohort` option (a name that
        this dataset does not have is an error)."""
        selected = options.cohort
        if not selected:
            return list(self.cohorts.values())
        missing = [name for name in selected if name not in self.cohorts]
        if missing:
            raise DatasetError(
                f"--cohort {','.join(selected)}: the dataset in {self.root!r} has no cohort "
                f"{', '.join(repr(m) for m in missing)}; its cohorts are {', '.join(repr(c) for c in self.cohorts)}.")
        return [self.cohorts[name] for name in selected]

    def cohort(self, name):
        """The :class:`Cohort` with that name."""
        try:
            return self.cohorts[name]
        except KeyError:
            raise DatasetError(f"The dataset in {self.root!r} has no cohort {name!r}; its cohorts are "
                               f"{', '.join(repr(c) for c in self.cohorts)}.") from None

    __getitem__ = cohort

    def select(self, *patterns):
        """An ad hoc :class:`Cohort` with the files that match any of the globs (relative to the root)."""
        return Cohort(self, "+".join(patterns), patterns)

    def files(self):
        """Sorted list of the files of all cohorts (without repetitions), as the paths that tables use as indices."""
        return [enb.atable.get_canonical_path(p) for p in self.abspaths()]

    def abspaths(self):
        """Like :meth:`files`, with absolute paths."""
        found = set()
        for cohort in self.active_cohorts():
            found.update(cohort.abspaths())
        paths = sorted(found, key=lambda p: (p.lower(), p))
        return paths[:options.quick] if options.quick else paths

    def cohort_of(self, path):
        """Name of the first cohort that contains `path`, or None."""
        path = os.path.abspath(path)
        for name, cohort in self.cohorts.items():
            if path in cohort.abspaths():
                return name
        return None

    def __iter__(self):
        return iter(self.files())

    def __len__(self):
        return len(self.files())

    def check(self):
        """Verify the dataset without computing anything.

        :return: a dict with the `root` and the number of files of each cohort (`counts`).
        :raises DatasetError: if the root does not exist, or any cohort has no files.
        """
        if not os.path.isdir(self.root):
            raise DatasetError(f"The dataset folder {self.root!r} does not exist.")
        active = self.active_cohorts()
        counts = {cohort.name: len(cohort.abspaths()) for cohort in active}
        empty = [name for name, count in counts.items() if count == 0]
        if empty:
            raise DatasetError(
                f"No files found in {self.root!r} for the cohort{'s' if len(empty) > 1 else ''} "
                f"{', '.join(repr(n) + ' (' + ', '.join(self.cohorts[n].patterns) + ')' for n in empty)}.")
        return dict(root=self.root, counts=counts)

    def __repr__(self):
        return f"Dataset({self.root!r}, cohorts={list(self.cohorts)!r})"


# ---------------------------------------------------------------------------------------------------------------
# Plot specifications

class PlotSpec:
    """What to plot: the columns, how to group them and the options of the plot. Subclasses are the kinds of plot
    (:class:`Scatter`, :class:`Line`, :class:`Boxplot`, :class:`Histogram`, :class:`CDF`, :class:`Bars`, :class:`Colormap`,
    :class:`Table`, :class:`DictLine`). Any other keyword is an option of the analyzer or of the figure (e.g.
    `legend_column_count=3`). Two keywords add things to the figure: `extra=` is one or a list of the elements of
    :mod:`enb.plotdata` (e.g. `enb.plotdata.HorizontalLine(1.0)`, `enb.plotdata.ScatterData(x_values=[1], y_values=[2])`)
    that are drawn in every subplot, and `modify=` is a function that is called with every matplotlib axes of the
    figure when it is done, to do anything else (`lambda ax: ax.annotate(...)`)."""

    #: Name of the analyzer class (in enb.aanalysis) and render mode that draw this kind of plot
    analyzer_name = "ScalarNumericAnalyzer"
    render_mode = None
    #: Number of columns that the spec takes: 1 (each is plotted on its own), 2 (x, y) or 3 (x, y, color)
    column_count = 1

    def __init__(self, *columns, group_by=None, baseline=None, where=None, facet_by=None, **options):
        """
        :param columns: names of the column(s) to plot.
        :param group_by: name of the column that defines the groups (e.g. "task_label").
        :param baseline: name of the group that the others are compared to.
        :param where: a pandas query string or a function DataFrame -> DataFrame that selects the rows of this plot.
        :param facet_by: name of a column: the figure is then a grid of panels, one for each of its values, each
          with the groups (series) of `group_by`, e.g. ``enb.Line("bpp", "psnr", group_by="codec", facet_by="corpus")``.
          The groups have the same color and marker in all panels, the axes are shared and there is one legend
          above the panels. Its options (keywords, with the other options): `facet_columns` (panels per row;
          default, the smaller of the number of panels and 3), `share_x` and `share_y` (default True),
          `panel_labels` (True for "(a) corpus = X", a format string with the fields `letter`, `index`, `value` and
          `column`, a function value -> title, or False), `facet_order` (list with the order of the panel values;
          default, natural order) and `facet_legend` ("shared", "each" or None). At most 12 panels.
        :param options: other options of the analyzer or of the figure.
        """
        if not columns:
            raise ValueError(f"{type(self).__name__} needs at least one column.")
        if self.column_count > 1 and len(columns) != self.column_count:
            raise ValueError(f"{type(self).__name__} takes exactly {self.column_count} columns, got {len(columns)}.")
        self.columns = list(columns)
        # Plain names for the two ways of adding things to a plot (see the class docstring)
        if "extra" in options:
            extra = options.pop("extra")
            options["extra_plds"] = [extra] if hasattr(extra, "render") else list(extra)
        if "modify" in options:
            options["modify_axes"] = options.pop("modify")
        self.group_by, self.baseline, self.where, self.options = group_by, baseline, where, options
        self.facet_by = facet_by

    @property
    def target_columns(self):
        return [tuple(self.columns)] if self.column_count > 1 else list(self.columns)

    def __repr__(self):
        return f"{type(self).__name__}({', '.join(repr(c) for c in self.columns)})"


class Scatter(PlotSpec):
    """Two columns against each other, with a color per group."""
    analyzer_name, render_mode, column_count = "TwoNumericAnalyzer", "scatter", 2


class Line(PlotSpec):
    """Two columns, joined by lines, one line per group."""
    analyzer_name, render_mode, column_count = "TwoNumericAnalyzer", "line", 2


class DictLine(PlotSpec):
    """A column whose cells are dictionaries (declare it with `enb.atable.ColumnProperties(name, has_dict_values=True)`)
    of numbers: the value of each key, one line per group (the average of the dictionaries of the group)."""
    analyzer_name, render_mode = "DictNumericAnalyzer", "line"


class Boxplot(PlotSpec):
    """The distribution of a column per group, as boxplots."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "boxplot"


class Histogram(PlotSpec):
    """The distribution of a column, per group."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "histogram"


class CDF(PlotSpec):
    """The empirical cumulative distribution of a column (fraction of the samples that are at most each value),
    one curve per group, all in the same subplot."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "cdf"


class Bars(PlotSpec):
    """The mean of a column per group, as horizontal bars."""
    analyzer_name, render_mode = "ScalarNumericAnalyzer", "hbar"


class Colormap(PlotSpec):
    """A column (the third) as a function of two others (x, y), as a colormap."""
    analyzer_name, render_mode, column_count = "ScalarNumeric2DAnalyzer", "colormap", 3


class Table(PlotSpec):
    """Summary tables (csv and LaTeX) of the columns, per group."""
    analyzer_name, render_mode, column_count = "ScalarNumericJointAnalyzer", "table", 3


# ---------------------------------------------------------------------------------------------------------------
# Analysis

def _without_function(column):
    """A copy of the ColumnProperties without the function that computes the column."""
    import copy
    column = copy.copy(column)
    column.fun = None
    return column


class _NotSent:
    """Stands for a declarative object that was found in the globals of a script when a worker process received a
    function of that script (workers only need the functions, never the analyses or datasets)."""


def _not_sent():
    return _NotSent()


class Analysis:
    """The plots of an experiment (or of any DataFrame), declared one by one and drawn together, in one parallel batch.

    The table comes from the `experiment` (its `get_df()` is called the first time it is needed, unless you already
    called it: then that result is used) or from the `df` argument. Named transformations
    (:meth:`transform`) are plain functions DataFrame -> DataFrame that plots select with ``transform="name"``.
    """

    def __init__(self, experiment=None, df=None, style=None):
        """
        :param experiment: the table whose `get_df()` provides the data (an Experiment or any ATable).
        :param df: a DataFrame to use instead (e.g., after your own processing with pandas).
        :param style: name of a matplotlib style for all the plots (e.g. "ieee").
        """
        if experiment is None and df is None:
            raise ValueError("An Analysis needs an experiment or a DataFrame.")
        self.experiment = experiment
        self._df = df
        self.style = style
        self.transforms = {}
        self.plots = []
        self.done = False
        self.requests = []
        with _lock:
            _registry["analyses"].append(self)

    def __reduce__(self):
        # The analysis refers to the experiment, whose columns are functions of the script: serializing the globals
        # of the script (which workers do for those functions) would otherwise recurse through it.
        return _not_sent, ()

    @property
    def df(self):
        """The table to plot, before any transformation."""
        if self._df is None:
            experiment = self.experiment
            self._df = getattr(experiment, "_enb_last_df", None)
            if self._df is None:
                self._df = experiment.get_df()
        return self._df

    @df.setter
    def df(self, value):
        self._df = value

    def transform(self, name, function):
        """Register a function DataFrame -> DataFrame under a name, to be selected by plots with `transform=name`."""
        if not callable(function):
            raise TypeError(f"The transform {name!r} must be a function DataFrame -> DataFrame.")
        self.transforms[name] = function
        return self

    def get_df(self, transform=None):
        """The table after the named transformation(s), in order (`transform` a name or a list of names)."""
        df = self.df
        for name in ([transform] if isinstance(transform, str) else (transform or [])):
            try:
                function = self.transforms[name]
            except KeyError:
                raise KeyError(f"No transform named {name!r}; the registered ones are "
                               f"{', '.join(repr(t) for t in self.transforms) or 'none'}.") from None
            df = function(df)
        return df

    def plot(self, spec, transform=None):
        """Add a plot (a :class:`PlotSpec`) to the analysis. `transform`: the name (or list of names) of the registered
        transformations applied to the table before this plot."""
        if not isinstance(spec, PlotSpec):
            raise TypeError(f"Expected a plot such as enb.Scatter(...), not {spec!r}.")
        for name in ([transform] if isinstance(transform, str) else (transform or [])):
            if name not in self.transforms:
                raise KeyError(f"No transform named {name!r}; register it with analysis.transform({name!r}, function).")
        self.plots.append((spec, transform))
        return self

    def run(self):
        """Draw all the plots (once): compute the table if needed, plan the figures and render them in one batch."""
        if self.done:
            return self.requests
        stop_if_checking()
        self.done = True
        analyzers = []
        properties = getattr(self.experiment, "column_to_properties", None)
        if properties is not None:
            # Plots need labels and limits, not the functions that compute the columns (whose globals may be the
            # whole script, and would be sent to every worker with each figure)
            properties = {name: _without_function(column) for name, column in properties.items()}
        for spec, transform in self.plots:
            df = self.get_df(transform)
            if spec.where is not None:
                df = spec.where(df) if callable(spec.where) else df.query(spec.where)
            analyzer = getattr(enb.aanalysis, spec.analyzer_name)()
            render_kwargs = {}
            for key, value in spec.options.items():
                # The figure size of a grid of panels is always an option of the figure (for the other plots, an
                # existing `fig_width=` keeps being set as an attribute of the analyzer, as it always was)
                if (hasattr(analyzer, key) and not callable(getattr(analyzer, key))
                        and not (spec.facet_by is not None and key in ("fig_width", "fig_height"))):
                    setattr(analyzer, key, value)
                else:
                    render_kwargs[key] = value
            if self.style:
                render_kwargs.setdefault("style_list", [self.style])
            if spec.facet_by is not None:
                render_kwargs["facet_by"] = spec.facet_by
            self.requests.append(analyzer.plan(
                full_df=df, target_columns=spec.target_columns, group_by=spec.group_by,
                reference_group=spec.baseline, selected_render_modes=[spec.render_mode],
                column_to_properties=properties, **render_kwargs))
            analyzers.append(analyzer)
        if analyzers:
            enb.aanalysis.render_all(analyzers)
        return self.requests


# ---------------------------------------------------------------------------------------------------------------
# Running what was declared

def run_stage():
    """Run what the script declared and has not run yet: the analyses (computing their experiments if needed).
    Calling it is optional: it is called automatically when the script ends normally."""
    for analysis in [a for a in _registry["analyses"] if isinstance(a, Analysis)]:
        analysis.run()


def check_report():
    """Check every dataset declared so far. Return the lines of the report and whether all of them are fine."""
    lines, ok = [], True
    for dataset in _registry["datasets"]:
        try:
            report = dataset.check()
            lines.append(f"Dataset {report['root']}: " + ", ".join(
                f"{name}: {count} file{'s' if count != 1 else ''}" for name, count in report["counts"].items()))
        except DatasetError as error:
            ok = False
            lines.append(f"Dataset {dataset.root}: ERROR {error}")
    if not _registry["datasets"]:
        lines.append("No dataset declared (enb.Dataset).")
    return lines, ok


def _at_exit():
    """Called when the main process ends: report the check, or run what is pending, unless the script failed."""
    if _failed[0]:
        return
    if is_check_mode():
        lines, ok = check_report()
        for line in lines:
            sys.stdout.write(line + "\n")
        sys.stdout.flush()
        if not ok:
            os._exit(1)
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
            os._exit(1)


def install():
    """Install the hooks: the automatic run at exit, the check mode, and the record of the tables that were already
    computed with get_df(). Called once from `enb/__init__.py`, in the main process."""
    import atexit

    def wrap(cls):
        original = cls.get_df
        if getattr(original, "_enb_declarative", False):
            return

        @functools.wraps(original)
        def get_df(self, *args, **kwargs):
            stop_if_checking(self)
            explicit = args[0] if args else kwargs.get("target_indices")
            dataset = getattr(self, "dataset", None)
            if explicit is None and dataset is not None and hasattr(dataset, "files"):
                kwargs = dict(kwargs, target_indices=dataset.files())
                args = args[1:]
            df = original(self, *args, **kwargs)
            if explicit is None and not kwargs.get("overwrite") and not kwargs.get("fill") is False:
                self._enb_last_df = df
            return df

        get_df._enb_declarative = True
        cls.get_df = get_df

    wrap(enb.atable.ATable)
    wrap(enb.experiment.Experiment)

    previous_excepthook = sys.excepthook

    def excepthook(exc_type, exc_value, exc_traceback):
        _failed[0] = True
        previous_excepthook(exc_type, exc_value, exc_traceback)

    sys.excepthook = excepthook
    atexit.register(_at_exit)
