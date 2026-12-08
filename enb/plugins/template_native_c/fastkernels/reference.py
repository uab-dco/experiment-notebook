"""Reference implementations of the kernels in pure Python and in numpy.

They are the oracle of the tests, the baseline of the benchmark and the fallback when the native library is not
built. The pure Python versions are deliberately naive (they are what the native code replaces).
"""
import types

import numpy as np

_POPCOUNT_TABLE = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


def _bytes_of(buf):
    """A flat, read-only uint8 numpy view of bytes-like objects and of any numpy array (copies only if the array
    is not C-contiguous)."""
    if isinstance(buf, np.ndarray):
        return np.ascontiguousarray(buf).reshape(-1).view(np.uint8)
    return np.frombuffer(buf, dtype=np.uint8)


# ---- numpy ----

def numpy_sum_squares(x):
    x = np.asarray(x).astype(np.float64, copy=False)
    return float(np.dot(x.reshape(-1), x.reshape(-1)))


def numpy_dot(x, y):
    x = np.asarray(x).astype(np.float64, copy=False).reshape(-1)
    y = np.asarray(y).astype(np.float64, copy=False).reshape(-1)
    return float(np.dot(x, y))


def numpy_hamming_distance(a, b):
    return int(_POPCOUNT_TABLE[np.bitwise_xor(_bytes_of(a), _bytes_of(b))].sum(dtype=np.uint64))


def numpy_byte_histogram(buf):
    return np.bincount(_bytes_of(buf), minlength=256).astype(np.uint64)


def numpy_byte_entropy(buf):
    counts = numpy_byte_histogram(buf).astype(np.float64)
    total = counts.sum()
    if total == 0:
        return 0.0
    probabilities = counts[counts > 0] / total
    return float(max(0.0, -np.sum(probabilities * np.log2(probabilities))))


# ---- pure Python (loops over Python objects) ----

def python_sum_squares(x):
    return float(sum(v * v for v in np.asarray(x).reshape(-1).tolist()))


def python_dot(x, y):
    return float(sum(u * v for u, v in zip(np.asarray(x).reshape(-1).tolist(), np.asarray(y).reshape(-1).tolist())))


def python_hamming_distance(a, b):
    return sum(bin(u ^ v).count("1") for u, v in zip(_bytes_of(a).tolist(), _bytes_of(b).tolist()))


def python_byte_histogram(buf):
    counts = [0] * 256
    for value in _bytes_of(buf).tolist():
        counts[value] += 1
    return np.array(counts, dtype=np.uint64)


def python_byte_entropy(buf):
    import math
    counts = python_byte_histogram(buf).tolist()
    total = sum(counts)
    if total == 0:
        return 0.0
    return max(0.0, -sum(c / total * math.log2(c / total) for c in counts if c))


NUMPY = types.SimpleNamespace(
    name="numpy", sum_squares=numpy_sum_squares, dot=numpy_dot, hamming_distance=numpy_hamming_distance,
    byte_histogram=numpy_byte_histogram, byte_entropy=numpy_byte_entropy)

PYTHON = types.SimpleNamespace(
    name="python", sum_squares=python_sum_squares, dot=python_dot, hamming_distance=python_hamming_distance,
    byte_histogram=python_byte_histogram, byte_entropy=python_byte_entropy)
