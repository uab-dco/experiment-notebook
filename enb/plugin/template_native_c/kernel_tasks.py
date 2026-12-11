"""Tasks and experiment that call the native kernels of ``fastkernels`` (and their numpy and pure Python versions).

Every sample of the dataset (see s0_make_data.py) is a raw file named ``<dtype>_<number of elements>.raw``. Every task
is one implementation of the kernels: "native" (C or Rust), "numpy" or "python". For each (file, task) row the
experiment runs the four kernels, and stores their results and the best of a few timings.

This module is imported by the main process and by every enb worker process. That is all the native code needs: the
task only stores the *name* of the backend (a string, so it is cheap to send to the workers), and ``fastkernels``
loads the shared library the first time a worker uses it. Do not store ctypes objects in tasks or in columns.
"""
import os
import time

import numpy as np

import enb
import fastkernels

#: Number of timed repetitions per kernel for each backend (the best one is kept); pure Python is too slow to repeat.
REPETITIONS = {"native": 7, "numpy": 7, "python": 1}

KERNELS = ("sum_squares", "dot", "hamming", "entropy")


class KernelTask(enb.experiment.ExperimentTask):
    """One implementation of the kernels. ``backend`` is "native", "numpy" or "python"."""

    def __init__(self, backend) -> None:
        fastkernels.get_backend(backend)  # fails early for a mistyped name
        super().__init__(param_dict=dict(backend=backend))

    @property
    def label(self):
        backend = self.param_dict["backend"]
        # "native (c)" or "native (rust)", the language of the library that was built
        return f"native ({fastkernels.backend()})" if backend == "native" else backend

    @property
    def kernels(self):
        return fastkernels.get_backend(self.param_dict["backend"])

    @property
    def repetitions(self):
        return REPETITIONS[self.param_dict["backend"]]


def default_tasks():
    """The tasks of the example: native (only if the library is built), numpy and pure Python."""
    backends = (["native"] if fastkernels.native_available() else []) + ["numpy", "python"]
    return [KernelTask(backend) for backend in backends]


def read_samples(path):
    """The samples of a file named ``<dtype>_<count>.raw`` as a 1-D numpy array."""
    dtype_name = os.path.basename(path).split("_")[0]
    return np.fromfile(path, dtype=np.dtype(dtype_name))


def best_of(function, repetitions):
    """Return (result, best time in seconds) of calling ``function()`` ``repetitions`` times."""
    best = float("inf")
    for _ in range(repetitions):
        start = time.perf_counter()
        result = function()
        best = min(best, time.perf_counter() - start)
    return result, max(best, 1e-9)  # a log axis cannot show 0


def _timing_columns(kernel):
    """The columns that report the time of a kernel: seconds, and throughput over the size of the file."""
    pretty = kernel.replace("_", " ").capitalize()
    return [enb.atable.ColumnProperties(name=f"{kernel}_seconds", label=f"{pretty} time (s)"),
            enb.atable.ColumnProperties(name=f"{kernel}_mib_per_s", label=f"{pretty} throughput (MiB/s)")]


class KernelExperiment(enb.experiment.Experiment):
    """Runs every kernel with the backend of each task on every file."""

    @enb.atable.column_function(
        enb.atable.ColumnProperties(name="elements", label="Elements in the file"),
        enb.atable.ColumnProperties(name="log10_size_bytes", label="log10 of the size of the file (bytes)"),
        "dtype_name", "worker_pid")
    def set_file_info(self, sample, row) -> None:
        path, _ = self.index_to_path_task(sample)
        row["log10_size_bytes"] = float(np.log10(os.path.getsize(path)))
        row["dtype_name"] = os.path.basename(path).split("_")[0]
        row["elements"] = int(os.path.basename(path).split("_")[1].split(".")[0])
        # Which process computed the row: with the default parallel execution it is a worker, not the main process.
        row["worker_pid"] = os.getpid()

    @enb.atable.column_function(
        "sum_squares", "dot", "hamming", "entropy",
        *(column for kernel in KERNELS for column in _timing_columns(kernel)))
    def set_kernel_results(self, sample, row) -> None:
        path, task = self.index_to_path_task(sample)
        kernels, repetitions = task.kernels, task.repetitions

        x = read_samples(path)
        y = x[::-1].copy()  # another array of the same dtype and size, made outside of the timed code
        x_bytes, y_bytes = x.view(np.uint8), y.view(np.uint8)

        calls = dict(
            sum_squares=lambda: kernels.sum_squares(x),
            dot=lambda: kernels.dot(x, y),
            hamming=lambda: kernels.hamming_distance(x_bytes, y_bytes),
            entropy=lambda: kernels.byte_entropy(x_bytes))
        mib = x.nbytes / 2 ** 20
        for kernel, call in calls.items():
            row[kernel], row[f"{kernel}_seconds"] = best_of(call, repetitions)
            row[f"{kernel}_mib_per_s"] = mib / row[f"{kernel}_seconds"]
