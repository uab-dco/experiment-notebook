#!/usr/bin/env python3
"""Declared datasets: :class:`Dataset` and its :class:`Cohort` groups of files.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import glob
import os
import enb
from enb import _stages
from enb.config import options

if TYPE_CHECKING:
    from typing import Any, TypeAlias
    from collections.abc import Callable, Iterable, Iterator, Mapping
    _Paths: TypeAlias = str | os.PathLike | Iterable[str | os.PathLike]


class DatasetError(Exception):
    """A dataset or cohort is missing, empty or misdeclared."""


def _is_hidden(path: str, root: str) -> bool:
    return any(part.startswith(".") or part == "__pycache__" for part in os.path.relpath(path, root).split(os.sep))


class Cohort:
    """A named group of the files of a :class:`Dataset`: iterate it, or take its :meth:`files`.

    What defines it (`patterns`) can be a glob relative to the root of the dataset (a `str`), or any iterable of
    globs or paths (a list, a set, a generator, a pandas Series, ...; paths are relative to the root or absolute), or
    a function without arguments that returns such an iterable and is called every time the files are needed
    (e.g., to read them from a catalog file). An iterator or generator is read once, when the cohort is created.
    """

    def __init__(self, dataset: Dataset, name: str, patterns: _Paths | Callable[[], _Paths]) -> None:
        self.dataset = dataset
        self.name = name
        if callable(patterns):
            self._source = patterns
        elif isinstance(patterns, (str, os.PathLike)):
            self._source = [os.fspath(patterns)]
        else:
            self._source = [os.fspath(p) for p in patterns]  # also reads iterators and generators, once

    @property
    def patterns(self) -> list[str]:
        """The globs or paths that define the cohort (the result of the function, if it was given one)."""
        source = self._source() if callable(self._source) else self._source
        if isinstance(source, (str, os.PathLike)):
            return [os.fspath(source)]
        return [os.fspath(p) for p in source]

    @property
    def has_cohorts(self) -> bool:
        """True if the dataset of this cohort was created with explicit cohorts."""
        return self.dataset.has_cohorts

    def cohort_names(self) -> dict[str, str]:
        """Dict path (as the tables use it as index) -> name of the cohort, for every file: always this cohort's."""
        return {enb.tables.get_canonical_path(p): self.name for p in self.abspaths()}

    def files(self) -> list[str]:
        """Sorted list of the files of the cohort (at most `options.quick` if `-q` was given), as the paths that
        tables use as indices (the same as when `get_df()` takes the dataset files by default)."""
        return [enb.tables.get_canonical_path(p) for p in self.abspaths()]

    def abspaths(self) -> list[str]:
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

    def __iter__(self) -> Iterator[str]:
        return iter(self.files())

    def __len__(self) -> int:
        return len(self.files())

    def __repr__(self) -> str:
        return f"Cohort({self.name!r}, {self.patterns!r}, root={self.dataset.root!r})"


def declared_datasets() -> list[Dataset]:
    """The enb.Dataset instances that the script created, in order."""
    with _stages._lock:
        return list(_stages._registry["datasets"])


class Dataset:
    """The input files of an experiment: a root folder and, optionally, named cohorts (globs relative to the root).
    Without cohorts, all the files below the root are one cohort named `all`.

    Pass it, or one of its cohorts (``data["scenes"]``), as `dataset` of a table or an experiment (also the compression experiments). `-q` (quick) is applied
    here, and a missing root or an empty cohort is an error with a clear message (see :meth:`check`). The option
    `--cohort name[,name]` (e.g. `enb run 1 --cohort scenes`) restricts the dataset as a whole to those cohorts; a
    cohort chosen in the code, ``data["scenes"]``, is not affected by it.
    """

    def __init__(self, root: str | os.PathLike | None = None,
                 cohorts: Mapping[str, _Paths | Callable[[], _Paths]] | None = None) -> None:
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
        with _stages._lock:
            _stages._registry["datasets"].append(self)

    def active_cohorts(self) -> list[Cohort]:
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

    def cohort(self, name: str) -> Cohort:
        """The :class:`Cohort` with that name."""
        try:
            return self.cohorts[name]
        except KeyError:
            raise DatasetError(f"The dataset in {self.root!r} has no cohort {name!r}; its cohorts are "
                               f"{', '.join(repr(c) for c in self.cohorts)}.") from None

    __getitem__ = cohort

    def select(self, *patterns: str) -> Cohort:
        """An ad hoc :class:`Cohort` with the files that match any of the globs (relative to the root)."""
        return Cohort(self, "+".join(patterns), patterns)

    def files(self) -> list[str]:
        """Sorted list of the files of all cohorts (without repetitions), as the paths that tables use as indices."""
        return [enb.tables.get_canonical_path(p) for p in self.abspaths()]

    def abspaths(self) -> list[str]:
        """Like :meth:`files`, with absolute paths."""
        found = set()
        for cohort in self.active_cohorts():
            found.update(cohort.abspaths())
        paths = sorted(found, key=lambda p: (p.lower(), p))
        return paths[:options.quick] if options.quick else paths

    def cohort_names(self) -> dict[str, str]:
        """Dict path (as the tables use it as index) -> name of the cohort, for every file of the dataset (see
        :meth:`files`). A file of several cohorts gets the first one, in the order in which they were declared (among
        those that `--cohort` selects, if it was given). This is what the automatic `cohort` column of the tables holds."""
        names = {}
        for cohort in self.active_cohorts():
            for path in cohort.files():
                names.setdefault(path, cohort.name)
        return names

    def cohort_of(self, path: str | os.PathLike) -> str | None:
        """Name of the first cohort that contains `path`, or None."""
        path = os.path.abspath(path)
        for name, cohort in self.cohorts.items():
            if path in cohort.abspaths():
                return name
        return None

    def __iter__(self) -> Iterator[str]:
        return iter(self.files())

    def __len__(self) -> int:
        return len(self.files())

    def check(self) -> dict[str, Any]:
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

    def __repr__(self) -> str:
        return f"Dataset({self.root!r}, cohorts={list(self.cohorts)!r})"
