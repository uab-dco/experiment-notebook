#!/usr/bin/env python3
"""Tools to run compression experiments
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2019/09/19"

from typing import TYPE_CHECKING
import os
import collections
import contextlib
import itertools
import pandas as pd
import random
import inspect
import time
import datetime

import enb.atable
import enb.sets
from enb.config import options

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from typing import Any
    from enb.declarative import Cohort, Dataset


def _new_file_properties_table(table_class: type[enb.sets.FilePropertiesTable], csv_support_path: str,
                               dataset: Dataset | Cohort | None = None) -> enb.sets.FilePropertiesTable:
    """Instantiate a file properties table class with the given persistence path. The dataset (an enb.Dataset or
    a cohort, or None) is passed on as `dataset=` only when there is one and the class accepts it, so that classes
    written before `dataset=` existed keep working."""
    if dataset is not None:
        try:
            accepts_dataset = "dataset" in inspect.signature(table_class).parameters
        except (TypeError, ValueError):
            accepts_dataset = False
        if accepts_dataset:
            return table_class(csv_support_path=csv_support_path, dataset=dataset)
    return table_class(csv_support_path=csv_support_path)


class ExperimentTask:
    """Identify an :py:class:`Experiment`'s task and its configuration.
    """

    def __init__(self, param_dict: Mapping[str, Any] | None = None) -> None:
        """
        :param param_dict: dictionary of configuration parameters used
          for this task. By default, they are part of the task's name.
        """
        self.param_dict = dict(param_dict) if param_dict is not None else {}

    def apply(self, experiment: Experiment, index: tuple[str, str], row: pd.Series) -> None:
        """This method is called for all combinations of input indices and tasks
        before computing any additional column.

        :param experiment: experiment invoking this method
        :param index: index being processed by the experiment. Consider
          experiment.index_to_path_task(index).
        :param row: row being currently processed by the experiment
        """

    @property
    def name(self) -> str:
        """Unique name that uniquely identifies a task and its configuration.
        It is not intended to be displayed as much as to be used as an index.
        """
        name = f"{self.__class__.__name__}"
        if self.param_dict:
            name += "__" + "_".join(
                f"{k}={v}" for k, v in sorted(self.param_dict.items()))
        return name

    @property
    def label(self) -> str:
        """Label to be displayed for the task in output reports.
        May not be strictly unique nor fully informative.
        By default, the task's name is returned.
        """
        return self.name

    def __eq__(self, other: object) -> bool:
        try:
            # pylint: disable=unidiomatic-typecheck
            return all(v == other.param_dict[k]
                       for k, v in self.param_dict.items()) \
                and all(self.param_dict[k] == v
                        for k, v in other.param_dict.items()) \
                and type(self) == type(other)
        except (KeyError, AttributeError):
            return False

    def __hash__(self) -> int:
        return tuple(sorted(self.param_dict.items())).__hash__()

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} (" \
            + ', '.join(repr(param) + '=' + repr(value)
                        for param, value in self.param_dict.items()) \
            + ")>"


class Experiment(enb.atable.ATable):
    """An Experiment allows seamless execution of one or more tasks upon a
    corpus of test files. Tasks are identified by a file index and a
    :py:class:`ExperimentTask`'s (unique) name.

    For each task, any number of table columns can be defined to gather
    results of interest. This allows easy extension to highly complex and/or
    specific experiments. See :func:`set_task_name` for an example.

    Automatic persistence of the obtained results is provided, to allow faster
    experiment development and result replication.

    Internally, an Experiment consists of an ATable containing the properties
    of the test corpus, and is itself another ATable that contains the
    results of an experiment with as many user-defined columns as needed.
    When the :meth:`~Experiment.get_df` method is called, a joint DataFrame
    instance is returned that contains both the experiment results, and the
    associated metainformation columns for each corpus element.
    """
    task_name_column = "task_name"
    task_label_column = "task_label"
    task_apply_time_column = "task_apply_time"
    default_file_properties_table_class = enb.sets.FilePropertiesTable
    no_family_label = "No family"

    #: Order in which the (file, task) rows are dispatched to the workers (and grouped in chunks):
    #: "path" (default) keeps all the rows of the same file together (file-major, tasks vary fastest),
    #: so that the rows that run concurrently tend to read the same, hopefully cached, file;
    #: "task" is task-major (all files for the first task, then the second one, ...);
    #: "random" is a fixed-seed shuffle (mostly useful as a benchmarking baseline).
    dispatch_order = "path"

    def __init__(self, tasks: Iterable[ExperimentTask], dataset_paths: Iterable[str] | Dataset | Cohort | None = None,
                 csv_experiment_path: str | None = None, csv_dataset_path: str | None = None,
                 dataset_info_table: enb.sets.FilePropertiesTable | type[enb.sets.FilePropertiesTable] | None = None,
                 overwrite_file_properties: bool | None = False, task_families: Sequence[TaskFamily] | None = None,
                 ram_fraction: float | None = None, input_ram_scale: float | None = None,
                 min_ram_scale: float | None = None, dataset: Dataset | Cohort | None = None) -> None:
        """
        :param dataset: the input files, as an :class:`enb.Dataset` or one of its cohorts (the same object that
          `dataset=` takes in any other table). It is the preferred name of `dataset_paths`; give only one of them.
        :param tasks: an iterable of :py:class:`ExperimentTask` instances.
          Each test file is processed by all defined tasks. For each (file,
          task) combination, a row is included in the table returned by
          :py:meth:`~get_df()`.
        :param dataset_paths: list of paths to the files to be used as input.
          If it is None, this list is obtained automatically calling
          `enb.sets.get_all_test_file()`
        :param csv_experiment_path: if not None, path to the CSV file giving
          persistence support to this experiment. If None, it is automatically
          determined within options.persistence_dir.
        :param csv_dataset_path: if not None, path to the CSV file given
          persistence support to the dataset file properties. If None,
          it is automatically determined within options.persistence_dir.
        :param dataset_info_table: if not None, it must be a
          enb.sets.FilePropertiesTable instance or subclass instance that can
          be used to obtain dataset file metainformation, and/or gather it from
          csv_dataset_path. If None, a new enb.sets.FilePropertiesTable
          instance is created and used for this purpose. This parameter can
          also be a class (instead of an instance). In this case, it the
          initializer is asumed to accept a csv_support_path argument and be
          compatible with the enb.sets.FilePropertiesTable interface.
        :param overwrite_file_properties: if True, file properties are
          necessarily computed before starting the experiment. This can be
          useful for temporary and/or random datasets. If False,
          file properties are loaded from the persistent storage when
          available. Note that this parameter does not affect whether
          experiment results are retrieved from persistent storage if
          available. This is controlled via the parameters passed to get_df()
        :param task_families: if not None, it must be a list of TaskFamily
          instances. It is used to set the "family_label" column for each row.
          If the codec is not found within the families, a default label is set
          indicating so.
        :param ram_fraction: fraction of the RAM that may be in use while rows are computed (default 0.9; 0 disables
          the limit). See :meth:`enb.atable.ATable.__init__`.
        :param min_ram_scale: lower bound of the RAM that a row is expected to need, as a factor of the size of its
          input file (1 by default).
        :param input_ram_scale: deprecated name of `min_ram_scale`.
        """
        # pylint: disable=too-many-arguments
        overwrite_file_properties = overwrite_file_properties \
            if overwrite_file_properties is not None else options.force

        self.tasks = list(tasks)
        self.tasks_by_name = collections.OrderedDict()
        for task in self.tasks:
            task_name = str(task.name)
            if task_name in self.tasks_by_name and self.tasks_by_name[task_name] != task:
                raise ValueError(
                    f"Different tasks share the name {repr(task_name)}: "
                    f"{self.tasks_by_name[task_name]!r} and {task!r}. "
                    "Their rows would have the same index. "
                    "Make the name of each task unique, e.g., by overriding its name property.")
            # Equal tasks are merged silently
            self.tasks_by_name[task_name] = task
        self.task_families = task_families
        self.task_name_to_family_label = {}
        if task_families:
            for task_family in task_families:
                for task_name in task_family.task_names:
                    if task_name in self.task_name_to_family_label:
                        raise ValueError(
                            f"Found task_name {repr(task_name)} "
                            f"in family {task_family.label} "
                            "that was already present in family "
                            f"{self.task_name_to_family_label[task_name]}. "
                            "No duplicates are allowed.")
                    assert task_name not in self.task_name_to_family_label, \
                        self.task_name_to_family_label[task_name]
                    self.task_name_to_family_label[
                        task_name] = task_family.label

        if dataset is not None:
            if dataset_paths is not None:
                raise ValueError("Give the input files as dataset or as dataset_paths, not both.")
            dataset_paths = dataset
        self._dataset_given = dataset_paths if hasattr(dataset_paths, "files") else None
        if dataset_paths is not None:
            if hasattr(dataset_paths, "files"):  # an enb.Dataset or one of its cohorts
                dataset_paths = dataset_paths.files()
            dataset_paths = [enb.atable.get_canonical_path(p) for p in
                             dataset_paths]
        else:
            dataset_paths = enb.atable.get_all_input_files(
                ext=self.dataset_files_extension)

        if csv_dataset_path is None:
            csv_dataset_path = os.path.join(
                options.persistence_dir,
                f"{self.__class__.__name__}_dataset_persistence.csv")
        os.makedirs(os.path.dirname(csv_dataset_path), exist_ok=True)

        # The file properties table also receives the dataset (if any), as it would with `FilePropertiesTable(dataset=)`
        if dataset_info_table is None:
            dataset_info_table = _new_file_properties_table(
                self.default_file_properties_table_class, csv_dataset_path, self._dataset_given)
        else:
            if inspect.isclass(dataset_info_table):
                dataset_info_table = _new_file_properties_table(
                    dataset_info_table, csv_dataset_path, self._dataset_given)
        self.dataset_info_table = dataset_info_table

        self.dataset_info_table.ignored_columns = sorted(
            set(self.dataset_info_table.ignored_columns) | set(self.ignored_columns))

        assert len(self.dataset_info_table.indices) == 1, \
            "dataset_info_table is expected to have a single index"

        enb.logger.debug(f"[{self.__class__.__name__}] ", end="")
        enb.logger.info(f"Obtaining dataset properties table for {self.__class__.__name__}...")
        if enb.declarative.is_check_mode():
            # `enb check` computes nothing: the file properties are not needed to see what the script declares
            self.dataset_table_df = pd.DataFrame(columns=list(self.dataset_info_table.column_to_properties))
        else:
            self.dataset_table_df = self.dataset_info_table.get_df(
                target_indices=dataset_paths,
                overwrite=overwrite_file_properties,
                fill=None)

        self.target_file_paths = dataset_paths

        if csv_experiment_path is None:
            csv_experiment_path = os.path.join(
                options.persistence_dir,
                f"persistence_{self.__class__.__name__}.csv")

        os.makedirs(os.path.dirname(csv_experiment_path), exist_ok=True)

        super().__init__(csv_support_path=csv_experiment_path,
                         index=self.dataset_info_table.indices + [
                             self.task_name_column],
                         ram_fraction=ram_fraction, input_ram_scale=input_ram_scale,
                         min_ram_scale=min_ram_scale, dataset=self._dataset_given)

    def _wants_cohort_column(self) -> bool:
        """The `cohort` column comes with the file properties table (one value per file), unless that table does not
        have it (e.g., it was given without the dataset): then the experiment table has it itself."""
        return super()._wants_cohort_column() \
            and not getattr(self.dataset_info_table, "_auto_cohort_column", False) \
            and enb.atable.COHORT_COLUMN not in self.dataset_info_table.column_to_properties

    def expected_indices(self) -> list[tuple[str, str]]:
        """The (file, task name) pairs that `get_df()` computes by default."""
        return list(itertools.product(sorted(set(self.target_file_paths)),
                                      sorted(set(str(t.name) for t in self.tasks))))

    @enb.atable.with_persistence_scope
    def get_df(self, target_indices: Iterable[str] | None = None, fill: bool | None = None,
               overwrite: bool | int | None = None, chunk_size: int | None = None) -> pd.DataFrame | None:
        """Get a DataFrame with the results of the experiment. The produced
        DataFrame contains the columns from the dataset info table (but they
        are not stored in the experiment's persistence file).

        :param target_indices: list of file paths to be processed. If None,
          self.target_file_paths is used instead.
        :param chunk_size: deprecated, see `enb.config.options.save_period` and
          :meth:`enb.atable.ATable.get_df`. If not None, a positive integer that determines
          the number of table rows (the size of a chunk, the unit of task computation and checkpointing)
          that are processed before made persistent. If None, chunks are adaptive.
        :param fill: if True, the missing values are computed; if False, only the stored ones are returned. If None,
          the missing values are computed unless `no_new_results` is set (`--render_only`).
        :param overwrite: if not None, a flag determining whether existing
          values should be calculated again. If none, options
        """
        # pylint: disable=too-many-arguments,too-many-locals
        target_indices = self.target_file_paths \
            if target_indices is None else target_indices
        overwrite = overwrite if overwrite is not None else options.force

        if not self.tasks:
            raise ValueError(
                f"No tasks were defined for {self.__class__.__name__}.")

        # Indices are canonical paths. Only absolute paths are converted: canonical
        # paths are relative and get_canonical_path is not idempotent on them.
        target_indices = [enb.atable.get_canonical_path(p) if os.path.isabs(p) else p
                          for p in target_indices]

        target_task_names = [str(t.name) for t in self.tasks]
        target_indices = self.order_for_dispatch(itertools.product(
            sorted(set(target_indices)), sorted(set(target_task_names))))

        enb.logger.info(f"Computing {self.__class__.__name__} ({len(self.column_to_properties)} columns)...")
        enb.logger.debug(f"({len(self.tasks)} tasks, {len(target_indices)} indices)")

        # A chunk is the unit of task computation and checkpointing
        fixed_size, adaptive = enb.atable.resolve_chunking(chunk_size)
        chunks = enb.atable.iter_chunks(target_indices, fixed_size, adaptive)

        progress_tracker = enb.reporting.create_progress(
            self, len(target_indices),
            None if adaptive else (fixed_size if fixed_size is not None else len(target_indices)))
        if progress_tracker is not None:
            progress_tracker.__enter__()
        else:
            progress_tracker = False
        try:
            rows_before = 0
            for chunk_index, chunk in enumerate(chunks):
                chunk_start = rows_before
                rows_before += len(chunk)
                with enb.logger.debug_context(
                        f"Computing experiment chunk #{chunk_index} "
                        f"({len(chunk)} rows, "
                        f"{100 * chunk_start / len(target_indices):.2f}%-"
                        f"{100 * rows_before / len(target_indices):.2f}%) "
                        f"@ {datetime.datetime.now()}",
                        sep="...\n",
                        msg_after=f"Completed {self.__class__.__name__} "
                                  f"chunk #{chunk_index}"):
                    try:
                        old_tasks = list(self.tasks)
                        old_tasks_by_name = dict(self.tasks_by_name)
                        task_names = list(set(task_name for _, task_name in chunk))
                        self.tasks = [old_tasks_by_name[name] for name in task_names]
                        self.tasks_by_name = {name: old_tasks_by_name[name]
                                              for name in task_names}
                        _ = super().get_df(target_indices=chunk,
                                           fill=fill,
                                           overwrite=overwrite,
                                           chunk_size=-1,
                                           progress_tracker=progress_tracker)
                    finally:
                        self.tasks = old_tasks
                        self.tasks_by_name = old_tasks_by_name

                if progress_tracker:
                    progress_tracker.complete_chunk(rows=len(chunk))

            if not self._fill_only:
                # Get all dfs (single chunk). Rows were already overwritten chunk by chunk. This is done before the
                # progress box is closed, so that it tells what is going on
                with progress_tracker.activity(enb.reporting.Status.LOADING,
                                               f"{len(target_indices)} rows from persistence") \
                        if progress_tracker else contextlib.nullcontext():
                    df = super().get_df(target_indices=target_indices, fill=fill,
                                        overwrite=False,
                                        chunk_size=len(target_indices),
                                        progress_tracker=False)
        finally:
            if progress_tracker:
                progress_tracker.__exit__(None, None, None)

        if self._fill_only:
            return None

        # Add dataset columns
        with enb.logger.debug_context(
                "Merging dataset and experiment results"):
            rsuffix = "__redundant__index"
            df = df.join(
                self.dataset_table_df.set_index(self.dataset_info_table.index),
                on=self.dataset_info_table.index, rsuffix=rsuffix)
            redundant_columns = [c.replace(rsuffix, "")
                                 for c in df.columns
                                 if c.endswith(rsuffix)
                                 and not c.startswith("row_created")
                                 and not c.startswith("row_updated")
                                 and not (c == enb.atable.COHORT_COLUMN
                                          and getattr(self.dataset_info_table, "_auto_cohort_column", False))]
            if redundant_columns:
                enb.logger.warn(
                    f"Found redundant dataset/experiment column(s): "
                    f"{', '.join(redundant_columns)}.")

        enb.logger.info("")

        return df[(c for c in df.columns if not c.endswith(rsuffix))]

    def order_for_dispatch(self, path_task_indices: Iterable[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
        """Return a tuple with the (path, task_name) indices given as input (which are file-major),
        in the order given by :attr:`dispatch_order`.
        """
        indices = tuple(path_task_indices)
        if self.dispatch_order == "path":
            return indices
        if self.dispatch_order == "task":
            return tuple(sorted(indices, key=lambda pt: (pt[1], pt[0])))
        if self.dispatch_order == "random":
            return tuple(random.Random(0).sample(indices, len(indices)))
        raise ValueError(f"Invalid dispatch_order {self.dispatch_order!r}")

    def row_ram_key(self, index) -> str:
        """The kind of row for the estimation of the RAM: the class of its task (e.g., the codec) in this experiment."""
        try:
            task_class = self.tasks_by_name[index[1]].__class__.__name__
        except (KeyError, IndexError, TypeError):
            task_class = None
        return f"{self.__class__.__name__}:{task_class}"

    def index_to_path_task(self, index: tuple[str, str]) -> tuple[str, ExperimentTask]:
        """Given an Experiment's row index, return `(path, task)`, where
        `path` is the canonical path of the row's dataset element,
        and `task` is the task instance corresponding to that row.
        """
        return index[0], self.tasks_by_name[index[1]]

    def get_dataset_info_row(self, file_path: str) -> pd.Series:
        """Get the dataset info table row for the file path given as argument.
        """
        return self.get_dataset_df().loc[
            enb.atable.indices_to_internal_loc(file_path)]

    def get_dataset_df(self) -> pd.DataFrame:
        """Get the DataFrame of the employed dataset.
        """
        return self.dataset_table_df

    @property
    def joined_column_to_properties(self) -> dict[str, enb.atable.ColumnProperties]:
        """Get the combined dictionary of :class:`enb.atable.ColumnProperties`
        indexed by column name. This dictionary contains the dataset
        properties columns and the experiment columns.

        Note that :py:attr:`~enb.Experiment.column_to_properties` returns
        only the experiment columns.
        """
        property_dict = dict(self.dataset_info_table.column_to_properties)
        property_dict.update(self.column_to_properties)
        return property_dict

    @enb.atable.column_function(task_apply_time_column)
    def set_task_apply_time(self, index: tuple[str, str], row: pd.Series) -> None:
        """Run the `task.apply()` method and store its process time.
        """
        _, task = self.index_to_path_task(index)
        time_before = time.process_time()
        task.apply(self, index, row)
        row[_column_name] = max(0.0, time.process_time() - time_before)

    @enb.atable.column_function(task_name_column)
    def set_task_name(self, index: tuple[str, str], row: pd.Series) -> None:
        """Set the name of the task for this row.
        """
        _, task = self.index_to_path_task(index)
        row[_column_name] = task.name

    @enb.atable.column_function(task_label_column)
    def set_task_label(self, index: tuple[str, str], row: pd.Series) -> None:
        """Set the label of the task for this row.
        """
        _, task = self.index_to_path_task(index)
        row[_column_name] = task.label

    @enb.atable.column_function(
        enb.atable.ColumnProperties("param_dict", has_dict_values=True))
    def set_param_dict(self, index: tuple[str, str], row: pd.Series) -> None:
        """Store the task's param dict for easy reference and access to the
        param values.
        """
        _, task = self.index_to_path_task(index)
        row[_column_name] = task.param_dict

    @enb.atable.column_function("family_label")
    def set_family_label(self, index: tuple[str, str], row: pd.Series) -> None:
        """Set the label of the family to which this row's task belong,
        or set it to self.no_family_label
        """
        _, task = self.index_to_path_task(index)
        try:
            row[_column_name] = self.task_name_to_family_label[task.name]
        except KeyError:
            row[_column_name] = self.no_family_label


class TaskFamily:
    """Describe a sorted list of task names that identify a family of related
    results within a DataFrame. Typically, this family will be constructed
    using task workers (e.g., :class:`enb.icompression.AbstractCodec`
    instances) that share all configuration values except for a parameter.
    """

    # pylint: disable=too-few-public-methods

    def __init__(self, label: str, task_names: list[str] | None = None,
                 name_to_label: dict[str, str] | None = None) -> None:
        """
        :param label: Printable name that identifies the family
        :param task_names: if not None, it must be a list of task names (
          strings) that are expected to be found in an ATable's DataFrame when
          analyzing it.
        :param name_to_label: if not None, it must be a dictionary indexed by
          task name that contains a displayable version of it.
        """
        self.label = label
        self.task_names = task_names if task_names is not None else []
        self.name_to_label = name_to_label if name_to_label is not None else {}

    def add_task(self, task_name: str | ExperimentTask, task_label: str | None = None) -> None:
        """
        Add a new task name to the family (it becomes the last element in
        self.task_names)

        :param task_name: A new not previously included in the Family
        """
        # Any ExperimentTask-like object can also be passed, and its name is
        # automatically extracted
        try:
            task_name = task_name.name
        except (TypeError, AttributeError):
            pass

        assert task_name not in self.task_names
        self.task_names.append(task_name)
        if task_label:
            self.name_to_label[task_name] = task_label
