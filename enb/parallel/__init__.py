#!/usr/bin/env python3
"""Abstraction layer to provide parallel processing both locally and on ray clusters.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2022/01/02"

from typing import TYPE_CHECKING
import atexit
import os
import shutil
import sys
import tempfile
import time
import datetime
import multiprocess
import pathos
import dill

# pylint: disable=relative-beyond-top-level
from ..config import options
from . import _ray
from . import _interrupt
from . import _limits
from enb import _platform

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from types import ModuleType
    from typing import Any, TypeVar
    import pandas as pd
    from ._shared_frame import SharedFrame
    F = TypeVar("F", bound=Callable)


def share(df: pd.DataFrame, **kwargs) -> SharedFrame:
    """Share a DataFrame with the workers without sending it with every task (see :class:`enb.parallel._shared_frame.SharedFrame`).
    Use as a context manager, pass `.handle()` to the tasks and call `handle.read(columns)` in them."""
    # pylint: disable=import-outside-toplevel
    from ._shared_frame import SharedFrame
    return SharedFrame(df, **kwargs)


def init() -> None:
    """If ray is present, this method initializes it.
    If the fallback engine is used, it is ensured that all globals
    are correctly shared with the pool.
    """
    if _ray.is_ray_enabled():
        _ray.init_ray()
    else:
        fallback_init()


def fallback_init() -> None:
    """Initialization of the fallback engine. This needs to be called before
    each parallelization, or globals used in the pool might be updated.
    """
    if FallbackFuture.pathos_pool is not None:
        if _LostTasks.found:
            shutdown_pool()  # the orderly end would wait forever for the results of the tasks that were lost
        else:
            FallbackFuture.pathos_pool.clear()
            FallbackFuture.pathos_pool = None


def shutdown_pool() -> None:
    """Stop the local pool right away, discarding pending tasks (used when interrupted with Ctrl-C).
    It does nothing if there is no local pool. The pool is created again when needed.
    """
    if FallbackFuture.pathos_pool is not None:
        pool, FallbackFuture.pathos_pool = FallbackFuture.pathos_pool, None
        _LostTasks.found = False
        _interrupt.shutdown_pool(pool)


def _remove_worker_records() -> None:
    """Remove the folder where the workers note their tasks (see _LostTasks)."""
    _LostTasks.remove_folder()


# Registered here, when enb is imported, and not when the folder is made: that may happen while the exit hooks run (the
# tables of the plots of a script are computed then), when registering another one does nothing
atexit.register(_remove_worker_records)
# Registered when enb is imported: it runs before the multiprocess hooks, which cannot stop a pool that is busy, and
# after the hook of enb._stages (which draws the plots of a script when it ends, and needs the pool).
atexit.register(shutdown_pool)


def parallel(*args, **kwargs) -> Callable[[Callable], Any]:
    """Decorator for methods intended to run in parallel.

    When a ray cluster is selected, the .remote() call is performed on the ray
    decorated function. When it is not, a fallback parallelization method is
    used. This is decided in each call to `start`, so that it follows
    enb.config.options.ssh_cluster_csv_path also if it changes after the
    function is decorated, and each id is collected by the engine that made it.

    To run a parallel method `f`, call `f.start` with the arguments you want
    to pass to f. An id object is returned immediately. The result can then
    be retrieved by calling `enb.parallel.get` with the id object.

    Important: parallel calls should not generally read or modify global
    variables. The main exception is enb.config.options, which can be read
    from parallel calls.
    """
    def wrapper(fun: F) -> F:
        fun.start = _Starter(fun, args, kwargs)
        return fun

    return wrapper


class _Starter:
    """The `start` attribute of a function decorated with :func:`parallel`: it starts a call with ray or in the local
    pool, whichever is selected at that moment."""

    def __init__(self, fun: Callable, decorator_args: tuple, decorator_kwargs: dict[str, Any]) -> None:
        self.fun, self.decorator_args, self.decorator_kwargs = fun, decorator_args, decorator_kwargs
        self._ray_start = None  # made on first use

    def __call__(self, *args, **kwargs):
        if _ray.is_ray_enabled():
            if self._ray_start is None:
                self._ray_start = _ray.parallel_decorator(*self.decorator_args, **self.decorator_kwargs)(self.fun).start
            return self._ray_start(*args, **kwargs)
        # Where and how to run the task, only meaningful with ray
        kwargs.pop("_ray_resources", None)
        kwargs.pop("_ray_node", None)
        kwargs.pop("_ray_shared", None)
        return FallbackFuture(fun=self.fun, args=args, kwargs=kwargs)

    def __getstate__(self) -> dict[str, Any]:
        # A function defined in a script is sent to the workers with its attributes
        return dict(self.__dict__, _ray_start=None)


def get(ids: Sequence, **kwargs) -> list:
    """Get results for the started ids passed as arguments.

    If timeout is part of kwargs, at most those many seconds are waited.
    Otherwise, this is a blocking call.
    """
    if _ray.is_ray_id(ids):  # ray also takes a single one
        return _ray.get(ids, **kwargs)
    ids = list(ids)
    if _are_ray_ids(ids):
        return _ray.get(ids, **kwargs)
    return fallback_get(ids, **kwargs)


def get_completed_pending_ids(ids: Sequence, timeout: float = 0) -> tuple[list, list]:
    """Given a list of ids returned by start calls, return two lists: the
    first one with the input ids that are ready, and the second one with the
    input ids that are not.
    """
    ids = list(ids)
    if _are_ray_ids(ids):
        return _ray.get_completed_pending_ids(ids, timeout=timeout)
    return fallback_get_completed_pending_ids(ids, timeout=timeout)


def _are_ray_ids(ids: Sequence) -> bool:
    """True if the ids returned by `start` calls are those of ray."""
    return bool(ids) and _ray.is_ray_id(ids[0])


class WorkerLostError(Exception):
    """The worker process of the pool that was running a task died (e.g., it was killed for using too much memory):
    there will be no result. The task itself did not fail."""


def is_lost_error(error: BaseException) -> bool:
    """True if the exception raised when getting the result of a task tells that the process or machine running it was
    lost (the task can be run again), not that the task failed."""
    return isinstance(error, WorkerLostError) or _ray.is_lost_task_error(error)


class _LostTasks:
    """Which tasks of the pool were running in workers that died, which the pool itself does not tell (their results
    never arrive). Each worker writes, in a file named after its process id, the number of the task that it starts.

    All the state is in class attributes: when enb is not installed, what the workers send back may carry their copy
    of the globals of this module, which replaces those of this process. Classes are taken by name."""
    #: Seconds between two looks for dead workers
    CHECK_PERIOD = 0.5
    #: Seconds given to the result of a task of a dead worker to arrive (it may have been sent before dying)
    GRACE = 2

    folder = None
    owner = None  # the process that made the folder
    last_check = 0.0
    #: task number -> time since when its worker is known to be dead
    tasks = {}
    #: True if the pool has tasks whose results will never arrive
    found = False

    @classmethod
    def record_folder(cls) -> str:
        """The folder where the workers write which task they run (made on the first use)."""
        if cls.folder is None or cls.owner != os.getpid() or not os.path.isdir(cls.folder):
            folder = options.base_tmp_dir if options.base_tmp_dir and os.path.isdir(options.base_tmp_dir) else None
            cls.folder, cls.owner = tempfile.mkdtemp(prefix="enb_workers_", dir=folder), os.getpid()
        return cls.folder

    @classmethod
    def remove_folder(cls) -> None:
        """Remove the folder of this process, if it made one."""
        if cls.folder is not None and cls.owner == os.getpid():
            shutil.rmtree(cls.folder, ignore_errors=True)
            cls.folder = None

    @classmethod
    def check(cls) -> None:
        """Look (at most every CHECK_PERIOD seconds) for workers that died."""
        now = time.monotonic()
        if cls.folder is None or now - cls.last_check < cls.CHECK_PERIOD:
            return
        cls.last_check = now
        try:
            names = os.listdir(cls.folder)
        except OSError:
            return
        for name in names:
            try:
                if _platform.pid_alive(int(name)):
                    continue
            except ValueError:
                continue
            path = os.path.join(cls.folder, name)
            try:
                with open(path, encoding="utf-8") as record:
                    cls.tasks.setdefault(int(record.read()), now)
                os.remove(path)
            except (OSError, ValueError):
                continue

    @classmethod
    def lost(cls, task: int) -> bool:
        """True if the worker of the task died and its result did not arrive in time."""
        cls.check()
        since = cls.tasks.get(task)
        return since is not None and time.monotonic() - since >= cls.GRACE


def _run_recorded(folder: str, task: int, run_options: dict[str, Any] | None, fun: Callable, args: tuple,
                  kwargs: dict[str, Any]) -> Any:
    """In a worker of the pool: note which task starts (see _LostTasks), and run it. `run_options` are the options of
    the main process, for the workers that did not inherit them (see :func:`_options_for_workers`)."""
    if run_options is not None:
        options.update(run_options, trigger_events=False)
    try:
        with open(os.path.join(folder, str(os.getpid())), "w", encoding="utf-8") as record:
            record.write(str(task))
    except OSError:
        pass
    return fun(*args, **kwargs)


def _options_for_workers() -> dict[str, Any] | None:
    """What the workers of the pool need to have the options of this process. Forked workers have them already (None);
    on Windows they import the script again, and would miss what it changed while running."""
    return dict(options.items()) if _platform.WINDOWS else None


def grow_local_pool(workers: int) -> None:
    """Make the local pool have at least `workers` processes (the user raised the CPU limit over the `cpu_limit` that it
    was started with). The rows that are running are not touched: processes are only added."""
    pool = FallbackFuture.pathos_pool
    if pool is None:
        return
    try:
        inner = pool._serve()  # pylint: disable=protected-access  # the multiprocess.Pool of the pathos pool
        if workers > inner._processes:  # pylint: disable=protected-access
            inner._processes = workers  # pylint: disable=protected-access
            inner._repopulate_pool()  # pylint: disable=protected-access
    except Exception as ex:  # pylint: disable=broad-except
        enb.logger.warn(f"The pool could not get {workers} processes: {ex!r}")


#: The script being run, noted while it runs: Python removes `__main__.__file__` when it ends, and what is computed then
#: (at exit) still needs it to start the processes of the pool
_MAIN_SCRIPT = getattr(sys.modules.get("__main__"), "__file__", None)


def _restore_main_script() -> None:
    """Where the processes of the pool import the script again (Windows), say which it is also after it ended. Without
    this they would not have its globals (e.g., its imports)."""
    main = sys.modules.get("__main__")
    if _platform.WINDOWS and _MAIN_SCRIPT and main is not None and getattr(main, "__spec__", None) is None \
            and getattr(main, "__file__", None) is None:
        main.__file__ = _MAIN_SCRIPT


def _check_main_guard() -> None:
    """Where the processes of the pool import the script again (Windows), a script that runs its experiment outside
    `if __name__ == "__main__":` would start it again in each of them, and the pool would replace them for ever. Raise an
    error that says so instead."""
    if not _platform.WINDOWS:
        return
    main = sys.modules.get("__main__")
    path = getattr(main, "__file__", None)
    if path is None or getattr(main, "__spec__", None) is not None:  # not a script (e.g., `python -m ...`)
        return
    try:
        with open(path, encoding="utf-8", errors="replace") as script:
            guarded = "__main__" in script.read()
    except OSError:
        return
    if not guarded:
        raise RuntimeError(f'On Windows, what runs the experiment in {path} has to be under `if __name__ == "__main__":`, '
                           'because the processes that compute the rows import the script again.')


class FallbackFuture:
    """The fallback future is invoked when get is called.
    """
    current_id = 0
    pathos_pool = None
    atexit_registered = False

    def __init__(self, fun: Callable, args: tuple, kwargs: dict[str, Any]) -> None:
        if self.__class__.pathos_pool is None:
            _restore_main_script()
            _check_main_guard()
            self.__class__.pathos_pool = pathos.pools.ProcessPool(
                nodes=options.cpu_limit
                if options.cpu_limit and options.cpu_limit > 0 else None,
                initializer=_interrupt.worker_init)
        self.fun = fun
        self.args = args
        self.kwargs = kwargs
        self.current_id = self.__class__.current_id
        self.__class__.current_id += 1
        self.pathos_result = self.pathos_pool.apipe(_run_recorded, _LostTasks.record_folder(), self.current_id,
                                                    _options_for_workers(), fun, args, kwargs)

    def get(self, timeout: float | None = None):
        """Blocking get of the return of the parallelized function. Raise WorkerLostError if the worker running it
        died, and multiprocess.TimeoutError if there is no result after `timeout` seconds.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.ready():
            if deadline is not None and time.monotonic() >= deadline:
                raise multiprocess.TimeoutError()
            self.wait(0.5 if deadline is None else max(0.0, min(0.5, deadline - time.monotonic())))
        if not self.pathos_result.ready():
            raise WorkerLostError("the process computing it died (e.g., it was killed for using too much memory)")
        return self.pathos_result.get()

    def wait(self, timeout: float) -> None:
        """Wait up to `timeout` seconds for the result."""
        self.pathos_result.wait(timeout=timeout)

    def ready(self) -> bool:
        """Return True if the result has been received from the parallelized
        function, or if it will never be because its worker died (then get raises WorkerLostError).
        """
        if self.pathos_result.ready():
            return True
        if _LostTasks.lost(self.current_id):
            _LostTasks.found = True
            return True
        return False

    def __hash__(self) -> int:
        return hash(self.current_id)


def fallback_get(ids: Iterable[FallbackFuture], **kwargs) -> list:
    """Fallback get method when ray is not available.
    """
    return [fallback_future.get(**kwargs) for fallback_future in ids]


def fallback_get_completed_pending_ids(ids: Iterable[FallbackFuture],
                                       timeout: float = 0) -> tuple[list[FallbackFuture], list[FallbackFuture]]:
    """Get two lists, one for completed and one for pending fallback ids.

    If there are pending ids, this call waits until all of them are completed
    or `timeout` seconds have passed, whichever happens first. It returns as soon
    as the last task is completed.
    """
    complete = []
    pending = []
    for fallback_future in ids:
        if fallback_future.ready():
            complete.append(fallback_future)
        else:
            pending.append(fallback_future)

    deadline = time.time() + timeout
    last_full_scan = time.time()
    while pending:
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        # Wake up as soon as the oldest pending task is done (or after at most 0.1s)
        pending[0].wait(min(0.1, remaining))
        # Tasks tend to be completed in submission order: drop the completed ones at the front,
        # and look at the whole pending list only every 0.1s
        first_pending = 0
        while first_pending < len(pending) and pending[first_pending].ready():
            first_pending += 1
        if first_pending:
            complete.extend(pending[:first_pending])
            pending = pending[first_pending:]
        if pending and time.time() - last_full_scan >= 0.1:
            still_pending = []
            for fallback_future in pending:
                if fallback_future.ready():
                    complete.append(fallback_future)
                else:
                    still_pending.append(fallback_future)
            pending = still_pending
            last_full_scan = time.time()

    return complete, pending


class ProgressiveGetter:
    """When an instance is created, the computation of the requested list of
    calls is started in parallel the background (unless they are already
    running).

    The returned instance is an iterable object. Each to next() with this
    instance will either return the instance if any tasks are still running,
    or raise StopIteration if all are complete. Therefore, instances of this
    class can be used as the right operand of `in` in for loops.

    A main application of this for-loop approach is to periodically run a
    code snippet (e.g., for logging) while the computation is performed in
    the background. The loop will continue until all tasks are completed. One
    can then call `ray.get(ray_id_list)` and retrieve the obtained results
    without any expected delay.

    Note that the for-loop body will always be executed at least once,
    namely after every potentially blocking call to :meth:`ray.wait`.
    """

    # pylint: disable=too-many-instance-attributes

    def __init__(self, id_list: Iterable, weight_list: Sequence[float] | None = None, iteration_period: float = 1,
                 alive_bar: Callable[[float], object] | None = None) -> None:
        """Start the background computation of ids returned by start calls of
        methods decorated with enb.paralell.parallel. After this call,
        the object is ready to receive next() requests.

        :param id_list: list ids whose values are to be returned.
        :param weight_list: if not None, a list of the same length as ray_id
          list, which contains nonnegative values that describe the weight of
          each task. If provided, they should be highly correlated with the
          computation time of each associated task to provide accurate
          completion time estimations.
        :param iteration_period: a non-negative value that determines the
          wait period allowed for ray to obtain new results when next() is
          used. When using this instance in a for loop, it determines
          approximately the periodicity with which the loop body will be executed.
        :param alive_bar: if not None, it should be bar instance from the
          alive_progress library, while inside its with-context. If it is
          provided, it is called with the fraction of available tasks on each
          call to `update_finished_tasks`.
        """
        self.alive_bar = alive_bar
        iteration_period = float(iteration_period)
        if iteration_period < 0:
            raise ValueError(
                f"Invalid iteration period {iteration_period}: "
                "it cannot be negative (but it can be zero)")
        self.full_id_list = list(id_list)
        self.weight_list = weight_list \
            if weight_list is not None else [1] * len(self.full_id_list)
        self.id_to_weight = dict(zip(self.full_id_list, self.weight_list))
        self.iteration_period = iteration_period
        self.pending_ids = list(self.full_id_list)
        self.completed_ids = []
        self.update_finished_tasks(timeout=0)
        self.start_time = time.time_ns()
        self.end_time = None

    def update_finished_tasks(self, timeout: float | None = None) -> None:
        """Wait for up to timeout seconds or until ray completes computation
        of all pending tasks. Update the list of completed and pending tasks.
        """
        self.completed_ids, self.pending_ids = get_completed_pending_ids(
            self.full_id_list,
            timeout=timeout if timeout is not None else self.iteration_period)

        try:
            if not self.pending_ids and self.end_time is None:
                self.end_time = time.time_ns()
        except AttributeError:
            self.end_time = time.time_ns()

        assert len(self.completed_ids) + len(self.pending_ids) == len(
            self.full_id_list)

        if self.alive_bar is not None:
            self.alive_bar(len(self.completed_ids) / len(self.full_id_list))

    def report(self) -> str:
        """Return a string that represents the current state of this
        progressive run.
        """
        if self.pending_ids:
            running_nanos = time.time_ns() - self.start_time
        else:
            running_nanos = self.end_time - self.start_time
        seconds = max(0, running_nanos / 1e9)
        seconds, minutes = seconds - 60 * (seconds // 60), seconds // 60
        minutes, hours = int(minutes % 60), int(minutes // 60)

        total_weight = sum(self.id_to_weight.values())
        completed_weight = sum(self.id_to_weight[i] for i in self.completed_ids)

        time_str = f"{hours:02d}h {minutes:02d}min {seconds:02.3f}s"
        percentage_str = f"{100 * (completed_weight / total_weight):0.1f}%"
        now_str = f"(current time: {datetime.datetime.now()})"

        if self.pending_ids:
            return f"Progress report ({percentage_str}): " \
                   f"{len(self.completed_ids)} / {len(self.full_id_list)} " \
                   "completed tasks. " \
                   f"Elapsed time: {time_str} {now_str}."
        return "Progress report: completed all " \
               f"{len(self.full_id_list)} tasks in " \
               f"{time_str} {now_str}."

    def __iter__(self) -> ProgressiveGetter:
        """This instance is itself iterable.
        """
        return self

    def __next__(self) -> ProgressiveGetter:
        """When next(self) is invoked (directly or using for x in self),
        the lists of complete and pending elements are updated. If there are
        no pending tasks, StopIteration is raised.
        """
        self.update_finished_tasks()
        if not self.pending_ids:
            raise StopIteration
        return self


def parallel_fix_dill_crash() -> None:
    """Temporary fix of a crash in dill when a module's __file__ attribute is
    defined but is None.
    """
    original_dill_builtin_check = dill._dill._is_builtin_module

    def robust_dill_builtin_check(module: ModuleType) -> bool:
        try:
            return original_dill_builtin_check(module)
        except TypeError as ex:
            if module.__file__ is None:
                return True
            raise ex

    dill._dill._is_builtin_module = robust_dill_builtin_check


from ._ray import is_ray_enabled, is_parallel_process, is_remote_node, remote_project_path, chdir_project_root
from ._shared_frame import SharedFrame, SharedHandle
