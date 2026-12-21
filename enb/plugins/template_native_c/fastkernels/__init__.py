"""fastkernels: numeric kernels implemented in native code (C or Rust), called from Python without copying numpy data.

Public API (all functions accept numpy arrays; the byte functions also accept ``bytes``, ``bytearray`` and ``memoryview``):

- ``sum_squares(x)``: sum of the squares of an array, as a float (accumulated in double precision).
- ``dot(x, y)``: dot product of two arrays with the same dtype and size, as a float.
- ``hamming_distance(a, b)``: number of differing bits between two buffers of the same size, as an int.
- ``byte_histogram(buf)``: ``uint64`` array of 256 counts, one per byte value.
- ``byte_entropy(buf)``: Shannon entropy of the byte values, in bits per byte.
- ``backend()``: "c", "rust", or "numpy" if the native library is not built (the fallback).
- ``get_backend(name)``: ``"native"``, ``"numpy"`` or ``"python"`` implementation of the same functions, for comparisons.

Supported dtypes of ``sum_squares`` and ``dot``: uint8, int8, uint16, int16, uint32, int32, float32, float64. Other dtypes
raise ``TypeError`` (convert with ``astype`` yourself: a hidden conversion would copy the data and could lose
precision). Arrays that are not C-contiguous, not aligned or not in native byte order are copied once before the call
(and the copy is released afterwards): pass contiguous arrays to avoid it. A C-contiguous array of the supported
dtypes is passed to the library as a pointer, with no copy.

If the library is not built the functions fall back to the numpy implementations (with one ``RuntimeWarning``), unless
the environment variable ``ENBN_REQUIRE_NATIVE=1`` is set, in which case ``NativeUnavailableError`` is raised.
``ENBN_DISABLE_NATIVE=1`` makes the library count as unavailable even if it is built (to test the fallback), and
``ENBN_LIBRARY=/path/to/lib`` loads that file instead of the one in ``build/``.

The module is safe to use in enb's worker processes: it holds no state that must be pickled (each process loads the
library on first use) and the native functions do not use global state.
"""
import ctypes
import os
import types
import warnings

import numpy as np

from . import _library
from . import reference
from ._library import NativeUnavailableError, DTYPE_SUFFIXES

__all__ = ["sum_squares", "dot", "hamming_distance", "byte_histogram", "byte_entropy", "backend", "native_available",
           "get_backend", "NativeError", "NativeUnavailableError", "NATIVE", "NUMPY", "PYTHON", "native_error_message",
           "debug_fail"]


class NativeError(RuntimeError):
    """A native function returned an error code. ``code`` is the ENBN_* value and the message the library's text."""

    def __init__(self, code, message) -> None:
        super().__init__(f"{message} (code {code})")
        self.code = code


_warned_fallback = False


def native_available():
    """True if the native library can be loaded."""
    return _library.is_available()


def backend():
    """The language of the library in use ("c" or "rust"), or "numpy" if the library is not available."""
    try:
        return _library.load().enbn_backend().decode()
    except NativeUnavailableError:
        return "numpy"


def native_error_message(code):
    """The text the library gives for a return code."""
    return _library.load().enbn_error_message(code).decode()


def _check(code) -> None:
    """Turn a non-zero return code of the library into an exception."""
    if code != 0:
        raise NativeError(code, native_error_message(code))


def _numeric(x, name="x"):
    """A flat, C-contiguous, aligned, native-endian array of a supported dtype, the same memory as ``x`` whenever possible."""
    x = np.asarray(x)
    dtype = x.dtype.newbyteorder("=")
    if dtype not in DTYPE_SUFFIXES:
        raise TypeError(f"{name} has dtype {x.dtype}, supported dtypes are "
                        f"{', '.join(str(d) for d in DTYPE_SUFFIXES)} (use astype)")
    return np.require(x, dtype=dtype, requirements=["C_CONTIGUOUS", "ALIGNED"]).reshape(-1)


def _bytes(buf, name="buf"):
    """A flat uint8 array over the memory of ``buf`` (no copy for contiguous arrays and bytes-like objects)."""
    if isinstance(buf, np.ndarray):
        if buf.dtype.hasobject:
            raise TypeError(f"{name} has dtype object, which has no byte representation")
        return np.require(buf, requirements=["C_CONTIGUOUS"]).reshape(-1).view(np.uint8)
    try:
        return np.frombuffer(buf, dtype=np.uint8)
    except TypeError as ex:
        raise TypeError(f"{name} must be a numpy array or a bytes-like object, not {type(buf).__name__}") from ex


# ---- strictly native functions: they raise NativeUnavailableError if the library is not there ----

def native_sum_squares(x):
    x = _numeric(x)
    lib = _library.load()
    out = ctypes.c_double()
    _check(getattr(lib, f"enbn_sum_squares_{DTYPE_SUFFIXES[x.dtype]}")(x, x.size, ctypes.byref(out)))
    return out.value


def native_dot(x, y):
    x, y = _numeric(x, "x"), _numeric(y, "y")
    if x.dtype != y.dtype:
        raise TypeError(f"x and y must have the same dtype, got {x.dtype} and {y.dtype}")
    if x.size != y.size:
        raise ValueError(f"x and y must have the same size, got {x.size} and {y.size}")
    lib = _library.load()
    out = ctypes.c_double()
    _check(getattr(lib, f"enbn_dot_{DTYPE_SUFFIXES[x.dtype]}")(x, y, x.size, ctypes.byref(out)))
    return out.value


def native_hamming_distance(a, b):
    a, b = _bytes(a, "a"), _bytes(b, "b")
    if a.size != b.size:
        raise ValueError(f"a and b must have the same number of bytes, got {a.size} and {b.size}")
    lib = _library.load()
    out = ctypes.c_uint64()
    _check(lib.enbn_hamming_distance(a, b, a.size, ctypes.byref(out)))
    return out.value


def native_byte_histogram(buf):
    buf = _bytes(buf)
    lib = _library.load()
    counts = np.zeros(256, dtype=np.uint64)  # allocated here, filled by the library
    _check(lib.enbn_byte_histogram(buf, buf.size, counts))
    return counts


def native_byte_entropy(buf):
    buf = _bytes(buf)
    lib = _library.load()
    out = ctypes.c_double()
    _check(lib.enbn_byte_entropy(buf, buf.size, ctypes.byref(out)))
    return out.value


def debug_fail(mode) -> None:
    """Call the library's error-path test function (0: success, 1: invalid argument, 2: internal failure)."""
    _check(_library.load().enbn_debug_fail(mode))


NATIVE = types.SimpleNamespace(
    name="native", sum_squares=native_sum_squares, dot=native_dot, hamming_distance=native_hamming_distance,
    byte_histogram=native_byte_histogram, byte_entropy=native_byte_entropy)
NUMPY = reference.NUMPY
PYTHON = reference.PYTHON


def get_backend(name):
    """The implementation namespace called "native", "numpy" or "python" (same function names in all of them)."""
    try:
        return {"native": NATIVE, "numpy": NUMPY, "python": PYTHON}[name]
    except KeyError:
        raise ValueError(f"Unknown backend {name!r}: use 'native', 'numpy' or 'python'") from None


# ---- the functions most code calls: native if available, numpy otherwise ----

def _best():
    """The native implementation, or the numpy one (warning once) if the library is not available."""
    global _warned_fallback  # pylint: disable=global-statement
    try:
        _library.load()
        return NATIVE
    except NativeUnavailableError:
        if os.environ.get("ENBN_REQUIRE_NATIVE", "") not in ("", "0"):
            raise
        if not _warned_fallback:
            _warned_fallback = True
            warnings.warn("fastkernels: the native library is not built, using the (slower) numpy implementations. "
                          "Run `make` in the project folder to build it.", RuntimeWarning, stacklevel=3)
        return NUMPY


def sum_squares(x):
    """Sum of the squares of the elements of ``x`` (any shape), in double precision."""
    return _best().sum_squares(x)


def dot(x, y):
    """Dot product of two arrays of the same dtype and size, in double precision."""
    return _best().dot(x, y)


def hamming_distance(a, b):
    """Number of different bits between two buffers with the same number of bytes."""
    return _best().hamming_distance(a, b)


def byte_histogram(buf):
    """Array of 256 ``uint64`` counts of each byte value of ``buf``."""
    return _best().byte_histogram(buf)


def byte_entropy(buf):
    """Shannon entropy, in bits per byte, of the byte values of ``buf`` (0.0 if it is empty)."""
    return _best().byte_entropy(buf)
