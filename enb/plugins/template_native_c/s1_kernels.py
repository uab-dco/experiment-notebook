#!/usr/bin/env python3
"""Stage 1: run the kernels of fastkernels (native, numpy and pure Python) on every file of data/ and plot the times.

Input: data/ (run s0_make_data.py first) and the library built with `make` (without it, only the numpy and pure
Python tasks run). Output: output/persistence/KernelExperiment.parquet and the figures in output/s1_kernels/.
Usage: python3 s1_kernels.py [-q] [-v]      (-q: only the first files; every enb option is accepted, see -h)
"""
import os
import sys

import enb
import fastkernels
import kernel_tasks

# Under this guard because Windows starts the processes that compute the rows by importing the script again
if __name__ == "__main__":
    if not os.path.isdir("data"):
        sys.exit("The data/ folder is missing: run `python3 s0_make_data.py` first.")
    if not fastkernels.native_available():
        print("Note: the native library is not built (run `make`), so the native task is skipped.")

    # Step 1: the samples. Step 2: the table, one row per file and per task, computed in parallel by enb's workers.
    data = enb.Dataset("data")
    experiment = kernel_tasks.KernelExperiment(tasks=kernel_tasks.default_tasks(), dataset_paths=data)

    # Step 3: the plots (drawn when the script ends): the time of each kernel as a function of the size of the file, one
    # series per task. The y axis is logarithmic because the pure Python version is orders of magnitude slower than the
    # native one, and enb has no logarithmic x axis, so the x column is the log10 of the size.
    analysis = enb.Analysis(experiment)
    for kernel in kernel_tasks.KERNELS:
        analysis.plot(enb.analysis.Scatter("log10_size_bytes", f"{kernel}_seconds", group_by="task_label", semilog_y=True,
                                           name=kernel))
