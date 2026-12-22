#!/usr/bin/env python3
"""Locate, analyze, expose and catalogue dataset entries.

The FilePropertiesTable class contains the minimal information about the file
as well as basic statistical measurements.

Subclasses of this table can be created adding extra columns.

The `experiment.CompressionExperiment` class takes an instance of
`FilePropertiesTable` to know what files the experiment should be run on.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2019/09/18"

from typing import TYPE_CHECKING
import collections
import os
import hashlib
import time

import enb
from enb import _platform, tables
from enb.tables import get_canonical_path

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Literal
    import pandas as pd
    from enb.datasets.dataset import Cohort, Dataset
    from enb._console.reporting import TableProgress

options = enb.config.options

# Hash algorithm used to verify file integrity
HASH_ALGORITHM = "sha256"


# pylint: disable=no-self-use

def _is_inside_dir(path: str, base: str) -> bool:
    """True if path is base itself or is inside it (the prefix must end at a directory boundary,
    e.g., /x/orig2/f is not inside /x/orig)."""
    path, base = _platform.native(path), _platform.native(base).rstrip(os.sep)
    return path == base or path.startswith(base + os.sep)


def _file_stamp(path: str) -> tuple[int, int] | None:
    """What changes when a file is written: its size and modification time, or None if it does not exist."""
    try:
        status = os.stat(path)
    except OSError:
        return None
    return status.st_size, status.st_mtime_ns


def _replace_base_dir(path: str, old_base: str, new_base: str) -> str:
    """Replace the leading directory old_base of path with new_base (only if path is inside old_base,
    and only the leading occurrence). Otherwise path is returned unchanged."""
    if not _is_inside_dir(path, old_base):
        return path
    # path keeps the form in which it was written (with '/' or with the separator of the system)
    separators = "/" + os.sep
    return new_base.rstrip(separators) + path[len(old_base.rstrip(separators)):]


class FilePropertiesTable(tables.Table):
    """Table describing basic file properties (see decorated methods below).
    """
    version_name = "original"
    path_fields = True  # the key (file_path) is a path
    hash_field_name = f"{HASH_ALGORITHM}"
    index_name = "file_path"
    base_dir = None
    dataset_file_extension = "raw"

    @property
    def dataset_files_extension(self) -> str:
        """Deprecated typo: will be removed in a future version."""
        return self.dataset_file_extension

    @dataset_files_extension.setter
    def dataset_files_extension(self, value: str) -> None:
        """Deprecated typo: will be removed in a future version."""
        self.dataset_file_extension = value

    def __init__(self, csv_support_path: str | None = None, base_dir: str | None = None,
                 dataset: Dataset | Cohort | None = None) -> None:
        """
        :param dataset: if not None, an :class:`enb.Dataset` or one of its cohorts: `get_df()` then describes
          its files (otherwise, the files with `dataset_file_extension` in `base_dir`).
        """
        super().__init__(index=FilePropertiesTable.index_name,
                         csv_support_path=csv_support_path, dataset=dataset)

        self.base_dir = base_dir if base_dir is not None \
            else options.base_dataset_dir

    def get_df(self, target_indices: Iterable[str] | None = None, fill: bool | None = None,
               overwrite: bool | int | None = None, chunk_size: int | None = None,
               all: bool = False, progress_tracker: TableProgress | Literal[False] | None = None) -> pd.DataFrame:
        """Like :meth:`enb.tables.Table.get_df`, but if `target_indices` is None the files of the table's dataset
        are used or, without a dataset, those with `dataset_file_extension` in `base_dir`."""
        # pylint: disable=too-many-arguments
        if all:
            return super().get_df(target_indices=target_indices, fill=fill, all=True)
        if target_indices is None and self.dataset is not None:
            target_indices = self.dataset.files()
        elif target_indices is None:
            target_indices = enb.tables.get_all_input_files(
                ext=self.dataset_files_extension,
                base_dataset_dir=self.base_dir)

        return super().get_df(target_indices=target_indices,
                              fill=fill, overwrite=overwrite,
                              chunk_size=chunk_size, progress_tracker=progress_tracker)

    def get_relative_path(self, file_path: str) -> str:
        """Get the relative path. Overwritten to handle the versioned path.
        """
        file_path = os.path.abspath(file_path)
        if self.base_dir is not None:
            file_path = _replace_base_dir(file_path, os.path.abspath(self.base_dir), "")
        # Without the drive, and with '/' on every system (it is stored)
        file_path = _platform.slashes(os.path.splitdrive(file_path)[1])
        assert file_path[0] == "/"
        return file_path[1:]

    @tables.column_function("corpus", label="Corpus name")
    def set_corpus(self, file_path: str, row: pd.Series) -> None:
        """Store the corpus name of a data sample.
        By default, it is the name of the folder in which the sample is stored.

        Symbolic links can be used within the base dataset dir (./datasets by default).
        In that case, they are treated as a regular file with the path relative to the project.
        """
        row[_column_name] = os.path.basename(os.path.dirname(file_path)) \
            if os.path.dirname(file_path) \
            else os.path.basename(os.path.dirname(os.path.abspath(file_path)))

    @tables.column_function("size_bytes", label="File size (bytes)")
    def set_file_size(self, file_path: str, row: pd.Series) -> None:
        """Store the original file size in row.
        :param file_path: path to the file to analyze
        :param row: dictionary of previously computed values for this file_path
          (to speed up derived values).
        """
        row[_column_name] = os.path.getsize(file_path)

    @tables.column_function(hash_field_name,
                            label=f"{hash_field_name} hex digest")
    def set_hash_digest(self, file_path: str, row: pd.Series) -> None:
        """Store the hexdigest of file_path's contents, using hash_algorithm as configured.
        :param file_path: path to the file to analyze.
        :param row: dictionary of previously computed values for this file_path (to speed up derived values).
        """
        hasher = hashlib.new(HASH_ALGORITHM)
        with open(file_path, "rb") as file:
            hasher.update(file.read())
        row[_column_name] = hasher.hexdigest()


class FileVersionTable(FilePropertiesTable):
    """Table with the purpose of converting an input dataset into a
    destination folder. This is accomplished by calling the version() method
    for all input files. Subclasses may be defined so that they inherit from
    other classes and can apply more complex versioning.
    """

    def __init__(self, version_base_dir: str, version_name: str = "",
                 original_properties_table: FilePropertiesTable | None = None,
                 original_base_dir: str | None = None,
                 csv_support_path: str | None = None,
                 check_generated_files: bool = True) -> None:
        """
        :param version_base_dir: path to the versioned base directory
          (versioned directories preserve names and structure within
          the base dir)
        :param version_name: arbitrary name of this file version
        :param original_base_dir: path to the original directory
          (it must contain all indices requested later with self.get_df()).
          If None, `enb.config.options.base_dataset_dir` is used
        :param original_properties_table: instance of the file properties
          subclass to be used when reading the original data to be versioned.
          If None, a FilePropertiesTable is instanced automatically.
        :param csv_support_path: path to the file where results (of the
          versioned data) are to be long-term stored. If None, one is assigned
          by default based on options.persistence_dir.
        :param check_generated_files: if True, the table checks that each
          call to version() produces a file to output_path. Set to false to
          create arbitrarily named output files.
        """
        # pylint: disable=too-many-arguments
        # Once all files have been versioned into version_base_dir, this class
        # acts as a file properties table and gathers information about those 
        # versioned files.
        FilePropertiesTable.__init__(
            self, csv_support_path=csv_support_path, base_dir=version_base_dir)

        self.original_base_dir = os.path.abspath(
            os.path.realpath(original_base_dir)) \
            if original_base_dir is not None else options.base_dataset_dir
        self.original_properties_table = FilePropertiesTable(
            base_dir=self.original_base_dir) \
            if original_properties_table is None else original_properties_table
        self.version_base_dir = os.path.abspath(
            os.path.realpath(version_base_dir))
        self.version_name = version_name
        self.current_run_version_times = {}
        self.check_generated_files = check_generated_files

        assert self.version_base_dir is not None
        os.makedirs(self.version_base_dir, exist_ok=True)

        # The versioning column is moved to the back so that all other
        # columns are available when versioning
        column_to_properties = collections.OrderedDict()
        for k, v in self.column_to_properties.items():
            if k != "version_time":
                column_to_properties[k] = v
        column_to_properties["version_time"] = self.column_to_properties[
            "version_time"]
        self.column_to_properties = column_to_properties

    def version(self, input_path: str, output_path: str, row: pd.Series) -> float | None:
        """Create a version of input_path and write it into output_path.

        :param input_path: path to the file to be versioned
        :param output_path: path where the version should be saved
        :param row: metainformation available using super().get_df
          for input_path

        :return: if not None, the time in seconds it took to perform the (
          forward) versioning.
        """
        raise NotImplementedError

    def get_default_target_indices(self) -> list[str]:
        """Get the list of samples in self.original_base_dir and its
        subdirs that have extension `self.dataset_files_extension`.
        """
        return enb.tables.get_all_input_files(
            base_dataset_dir=self.original_base_dir,
            ext=self.dataset_files_extension)

    def original_to_versioned_path(self, original_path: str) -> str:
        """Get the path of the versioned file corresponding to original_path.
        This function will replicate the folder structure within
        self.original_base_dir.
        """
        original_abs = os.path.abspath(original_path)
        base_abs = os.path.abspath(self.original_base_dir)
        inside_base = original_abs.startswith(base_abs.rstrip(os.sep) + os.sep)
        versioned_path = os.path.join(
            os.path.abspath(self.version_base_dir),
            os.path.relpath(original_abs, base_abs)) if inside_base else None

        # If the dataset was linking to a dataset somewhere else in the
        # filesystem, its relative path in the output dir is attempted to be
        # discovered by inspecting self.original_base_dir and see if any
        # matches are found.
        if not inside_base:
            parts = os.path.abspath(original_path).split(os.sep)[1:]
            for used_parts in range(1, len(parts) + 1):
                if os.path.exists(os.path.join(self.original_base_dir,
                                               *parts[-used_parts:])):
                    versioned_path = os.path.join(self.version_base_dir,
                                                  *parts[-used_parts:])
                    break
            else:
                raise Exception(
                    f"Original path {original_path} not found "
                    f"in {self.original_base_dir}")

        return versioned_path

    def get_df(self, target_indices: Iterable[str] | None = None, fill: bool | None = None,
               overwrite: bool | int | None = None, chunk_size: int | None = None,
               all: bool = False, progress_tracker: TableProgress | Literal[False] | None = None) -> pd.DataFrame:
        """Create a version of target_indices (which must all be contained in
        self.original_base_dir) into self.version_base_dir. Then return a
        pandas DataFrame containing all given indices and defined columns. If
        fill is True, missing values will be computed. If fill and overwrite
        are True, all values will be computed, regardless of whether they are
        previously present in the table.

        :param fill: if True, the missing files are versioned and described; if False, only what is stored is
          returned. If None (default), True unless `no_new_results` is set (`--render_only`).
        :param overwrite: if True, version files are written even if they exist
        :param target_indices: list of indices that are to be contained in
          the table, or None to use the list of files returned by
          enb.tables.table.get_all_test_files()
        :param chunk_size: see :meth:`enb.tables.Table.get_df`.
        :param all: see :meth:`enb.tables.Table.get_df`.
        """
        # pylint: disable=too-many-arguments,arguments-differ
        if all:
            return FilePropertiesTable.get_df(self, target_indices=target_indices, fill=fill, all=True)

        target_indices = target_indices if target_indices is not None \
            else self.get_default_target_indices()
        # Looked at before the files are turned into a list
        sources = tables._failures.incomplete_sources(target_indices)
        overwrite = overwrite if overwrite is not None else options.force
        fill = fill if fill is not None else not options.no_new_results
        if sources and (fill or overwrite):
            return self._not_computed(sources)
        target_indices = [tables.get_canonical_key_path(path) for path in target_indices]

        # The original properties are computed and stored, but that table does not need to be loaded here
        if fill or overwrite:
            self.original_properties_table.fill(target_indices=target_indices)
            self._note_rows_of_failed_originals(target_indices)

        df = FilePropertiesTable.get_df(
            self,
            target_indices=target_indices, fill=fill, overwrite=overwrite, chunk_size=chunk_size,
            progress_tracker=progress_tracker)
        return tables._failures.mark_incomplete(df, sources) if sources and df is not None else df

    def _note_rows_of_failed_originals(self, target_indices: list[str]) -> None:
        """The versions of the files whose original properties could not be computed fail too: they are not made."""
        if not tables.has_failed_rows():
            return
        original = self.original_properties_table
        original_locs = original._stored_locs(original._canonicalize_indices(target_indices))
        for path, loc, original_loc in zip(target_indices,
                                           self._stored_locs(self._canonicalize_indices(target_indices)),
                                           original_locs):
            if tables._failures.is_failed(original, original_loc):
                tables._failures.note_failure(self, loc, path,
                                              f"the row of {path} in {type(original).__name__} failed")

    @tables.column_function("original_file_path")
    def set_original_file_path(self, file_path: str, row: pd.Series) -> None:
        """Store the path of the original path being versioned.
        """
        row[_column_name] = get_canonical_path(
            _replace_base_dir(file_path, self.version_base_dir, self.original_base_dir))

    @tables.column_function("version_time", label="Versioning time (s)")
    def set_version_time(self, file_path: str, row: pd.Series) -> None:
        """Run `self.version()` and store the wall version time.
        """
        output_path = self.original_to_versioned_path(original_path=file_path)
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        previous = _file_stamp(output_path)
        time_before = time.time_ns()
        try:
            self.version(
                input_path=file_path,
                output_path=output_path,
                row=row)
            if self.check_generated_files and (
                    not os.path.exists(output_path) or os.path.getsize(output_path) == 0):
                raise Exception(f"Function {self.version} did not produce a "
                                f"versioned path {file_path}->{output_path}")
        except BaseException:
            # The script goes on after a failed row: what was half written must not be read as a versioned file
            if os.path.isfile(output_path) and _file_stamp(output_path) != previous:
                os.remove(output_path)
            raise
        row[_column_name] = (time.time_ns() - time_before) / 1e9

    def column_version_name(self, file_path: str, row: pd.Series) -> str:
        """Automatically add the version name as a column
        """
        # pylint: disable=unused-argument
        return self.version_name

    @tables.redefines_column
    def set_corpus(self, file_path: str, row: pd.Series) -> None:
        file_path = os.path.abspath(os.path.realpath(file_path))
        if options.base_dataset_dir is not None:
            file_dir = os.path.dirname(file_path)
            base_dir = os.path.abspath(os.path.realpath(self.version_base_dir))
            file_dir = _replace_base_dir(file_dir, base_dir, "")
            while file_dir and file_dir[0] == os.sep:
                file_dir = file_dir[1:]
        else:
            file_dir = os.path.basename(
                os.path.dirname(os.path.abspath(os.path.realpath(file_path))))
        if not file_dir:
            file_dir = os.path.basename(
                os.path.dirname(os.path.abspath(os.path.realpath(file_path))))
        row[_column_name] = file_dir


