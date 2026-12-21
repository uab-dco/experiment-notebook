#!/usr/bin/env python3
"""Micro-benchmark of the kernels: native (C or Rust) vs numpy vs pure Python.

It does not use enb (so nothing else runs while it measures): it times each kernel on random arrays of several sizes,
keeps the best of --repeat runs, and prints the time of every implementation and the speed-up of the native one
(values above 1x mean that the native code is faster). Everything runs in one thread. Expect numpy to win or tie on
float sums of squares and dot products (its BLAS is hand-tuned SIMD code) and the native code to win by a wide margin
where numpy needs temporary arrays or a table lookup (Hamming distance, entropy, integer arrays), and to lose on tiny
arrays, where the fixed cost of one call through ctypes (several microseconds) dominates.
The pure Python version is skipped for arrays larger than --python-limit elements, where it takes seconds.

Usage: python3 benchmark.py [--dtype float64] [--sizes 1000 100000 10000000] [--repeat 5] [--python-limit 200000]
"""
import argparse
import os
import time

# The native kernels use one thread, so numpy's BLAS (used by np.dot) is limited to one as well: with its default
# thread pool it is both unfair to compare and, on a busy machine, erratic. Must be set before numpy is imported.
for variable in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(variable, "1")

import numpy as np  # pylint: disable=wrong-import-position

import fastkernels  # pylint: disable=wrong-import-position


def best_time(function, repeat):
    best = float("inf")
    for _ in range(repeat):
        start = time.perf_counter()
        function()
        best = min(best, time.perf_counter() - start)
    return best


def fmt(seconds):
    if seconds is None:
        return "-"
    for unit, factor in (("s", 1), ("ms", 1e3), ("us", 1e6)):
        if seconds * factor >= 1 or unit == "us":
            return f"{seconds * factor:.3g} {unit}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dtype", default="float64", help="element type of the arrays (default: float64)")
    parser.add_argument("--sizes", type=int, nargs="+", default=[1_000, 100_000, 10_000_000],
                        help="number of elements of the arrays")
    parser.add_argument("--repeat", type=int, default=5, help="runs per measurement; the best is kept")
    parser.add_argument("--python-limit", type=int, default=200_000,
                        help="largest number of elements for which pure Python is timed")
    options = parser.parse_args()

    if not fastkernels.native_available():
        raise SystemExit("The native library is not built: run `make` first (see README.md).")
    implementations = [fastkernels.NATIVE, fastkernels.NUMPY, fastkernels.PYTHON]
    dtype = np.dtype(options.dtype)
    rng = np.random.default_rng(1)
    print(f"Backend: {fastkernels.backend()}   dtype: {dtype}   best of {options.repeat} runs\n")
    print(f"{'kernel':<14}{'elements':>11}{'native':>11}{'numpy':>11}{'python':>11}"
          f"{'vs numpy':>11}{'vs python':>11}")

    for size in options.sizes:
        x = (rng.normal(0, 100, size) if dtype.kind == "f" else rng.integers(0, 100, size)).astype(dtype)
        y = x[::-1].copy()
        x_bytes, y_bytes = x.view(np.uint8), y.view(np.uint8)
        kernels = {
            "sum_squares": lambda impl: impl.sum_squares(x),
            "dot": lambda impl: impl.dot(x, y),
            "hamming": lambda impl: impl.hamming_distance(x_bytes, y_bytes),
            "entropy": lambda impl: impl.byte_entropy(x_bytes),
        }
        for kernel, call in kernels.items():
            times = []
            for impl in implementations:
                if impl is fastkernels.PYTHON and size > options.python_limit:
                    times.append(None)
                else:
                    times.append(best_time(lambda impl=impl: call(impl), options.repeat if impl is not fastkernels.PYTHON else 1))
            native, numpy_time, python_time = times
            versus_numpy = f"{numpy_time / native:.1f}x"
            versus_python = f"{python_time / native:.0f}x" if python_time else "-"
            print(f"{kernel:<14}{size:>11}{fmt(native):>11}{fmt(numpy_time):>11}{fmt(python_time):>11}"
                  f"{versus_numpy:>11}{versus_python:>11}")
        print()


if __name__ == "__main__":
    main()
