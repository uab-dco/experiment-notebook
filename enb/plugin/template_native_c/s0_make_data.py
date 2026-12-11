#!/usr/bin/env python3
"""Stage 0: write the input files of the example (synthetic numeric arrays) into data/.

Each file is named <dtype>_<number of elements>.raw and holds that many little-endian samples. The contents are
random but reproducible (a fixed seed). Files that already exist are kept, so the stage can be rerun at no cost.
The total size is about 16 MB; with --small only the smaller files are written.

Usage: python3 s0_make_data.py [--small]
"""
import argparse
import os

import numpy as np

DATA_DIR = "data"
DTYPES = ("uint8", "int16", "float32", "float64")
COUNTS = (1_000, 10_000, 100_000, 1_000_000)


def make_samples(dtype_name, count, rng):
    dtype = np.dtype(dtype_name)
    if dtype.kind == "f":
        return rng.normal(0, 100, count).astype(dtype)
    info = np.iinfo(dtype)
    # smooth-ish integers (a random walk), so that the byte entropy is not the same in every file
    steps = rng.integers(-3, 4, count).cumsum()
    return np.clip(steps + (info.min + info.max) // 2, info.min, info.max).astype(dtype)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--small", action="store_true", help="only write the files with at most 100000 elements")
    options = parser.parse_args()

    os.makedirs(DATA_DIR, exist_ok=True)
    rng = np.random.default_rng(20261019)
    for dtype_name in DTYPES:
        for count in COUNTS:
            path = os.path.join(DATA_DIR, f"{dtype_name}_{count}.raw")
            samples = make_samples(dtype_name, count, rng)  # always drawn, so the files do not depend on --small
            if (options.small and count > 100_000) or os.path.exists(path):
                continue
            samples.astype(np.dtype(dtype_name).newbyteorder("<")).tofile(path)
            print(f"Wrote {path}")


if __name__ == "__main__":
    main()
