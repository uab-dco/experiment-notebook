"""Finding, loading and declaring the signatures of the native shared library (ctypes).

Why ctypes (and not cffi, pybind11 or Cython)? It is part of the standard library, so the bindings need no
dependency and no compilation step of their own: the only thing that is built is the library. The library is loaded
with ``ctypes.CDLL``, which releases the GIL while a native function runs, and numpy arrays are passed as plain
pointers, without copying. ``np.ctypeslib.ndpointer`` checks the dtype, the contiguity and the alignment of every
array at each call, and raises ``ctypes.ArgumentError`` instead of letting a wrong buffer reach C. cffi would be a fine
alternative (it can also parse the header), at the cost of one more dependency; for a handful of functions with simple
signatures ctypes is the most robust choice.

Nothing here holds state that must be pickled: every process (the main one and each enb worker) loads the library
the first time it needs it, with ``load()``.
"""
import ctypes
import functools
import os
import sys

import numpy as np

#: Must be the ENBN_ABI_VERSION of the library: a stale library with another signature is refused, not called.
ABI_VERSION = 1

#: Name of the numpy dtype -> suffix of the C functions (``enbn_sum_squares_<suffix>``)
DTYPE_SUFFIXES = {
    np.dtype(np.uint8): "u8", np.dtype(np.int8): "i8",
    np.dtype(np.uint16): "u16", np.dtype(np.int16): "i16",
    np.dtype(np.uint32): "u32", np.dtype(np.int32): "i32",
    np.dtype(np.float32): "f32", np.dtype(np.float64): "f64",
}

_FLAGS_IN = ("C_CONTIGUOUS", "ALIGNED")
_FLAGS_OUT = ("C_CONTIGUOUS", "ALIGNED", "WRITEABLE")


class NativeUnavailableError(RuntimeError):
    """The native library could not be found or loaded (it is not built, or it is stale)."""


def project_root():
    """The folder that contains the ``fastkernels`` package (the root of the project)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _library_file_names():
    if sys.platform == "darwin":
        return ["libenbn.dylib"]
    if sys.platform in ("win32", "cygwin", "msys"):
        return ["enbn.dll", "libenbn.dll"]
    return ["libenbn.so"]


def candidate_paths():
    """Where the library is looked for, in order: the ``ENBN_LIBRARY`` environment variable, ``build/`` (made by
    ``make``) and ``target/release/`` (made by a plain ``cargo build --release``)."""
    paths = []
    if os.environ.get("ENBN_LIBRARY"):
        paths.append(os.environ["ENBN_LIBRARY"])
    for folder in ("build", os.path.join("target", "release")):
        for name in _library_file_names():
            paths.append(os.path.join(project_root(), folder, name))
    return paths


def _declare(lib) -> None:
    """Set argtypes and restype of every function. Without this ctypes would pass Python ints as C ints (32 bits) and
    truncate pointers, so every function that is called must be declared."""
    lib.enbn_abi_version.restype = ctypes.c_int
    lib.enbn_abi_version.argtypes = []
    lib.enbn_backend.restype = ctypes.c_char_p
    lib.enbn_backend.argtypes = []
    lib.enbn_error_message.restype = ctypes.c_char_p
    lib.enbn_error_message.argtypes = [ctypes.c_int]
    lib.enbn_debug_fail.restype = ctypes.c_int
    lib.enbn_debug_fail.argtypes = [ctypes.c_int]

    for dtype, suffix in DTYPE_SUFFIXES.items():
        in_pointer = np.ctypeslib.ndpointer(dtype=dtype, flags=_FLAGS_IN)
        function = getattr(lib, f"enbn_sum_squares_{suffix}")
        function.restype = ctypes.c_int
        function.argtypes = [in_pointer, ctypes.c_size_t, ctypes.POINTER(ctypes.c_double)]
        function = getattr(lib, f"enbn_dot_{suffix}")
        function.restype = ctypes.c_int
        function.argtypes = [in_pointer, in_pointer, ctypes.c_size_t, ctypes.POINTER(ctypes.c_double)]

    bytes_in = np.ctypeslib.ndpointer(dtype=np.uint8, flags=_FLAGS_IN)
    lib.enbn_hamming_distance.restype = ctypes.c_int
    lib.enbn_hamming_distance.argtypes = [bytes_in, bytes_in, ctypes.c_size_t, ctypes.POINTER(ctypes.c_uint64)]
    lib.enbn_byte_histogram.restype = ctypes.c_int
    lib.enbn_byte_histogram.argtypes = [
        bytes_in, ctypes.c_size_t, np.ctypeslib.ndpointer(dtype=np.uint64, shape=(256,), flags=_FLAGS_OUT)]
    lib.enbn_byte_entropy.restype = ctypes.c_int
    lib.enbn_byte_entropy.argtypes = [bytes_in, ctypes.c_size_t, ctypes.POINTER(ctypes.c_double)]


@functools.lru_cache(maxsize=1)
def load():
    """Load the library once per process and return the ``ctypes.CDLL``.

    :raises NativeUnavailableError: if no candidate path exists or loads, or if the library has another ABI version.
    """
    if os.environ.get("ENBN_DISABLE_NATIVE", "") not in ("", "0"):
        raise NativeUnavailableError("The native library is disabled by the ENBN_DISABLE_NATIVE environment variable.")
    errors = []
    for path in candidate_paths():
        if not os.path.isfile(path):
            continue
        try:
            lib = ctypes.CDLL(path)
            version = lib.enbn_abi_version()
            if version != ABI_VERSION:
                errors.append(f"{path}: ABI version {version}, expected {ABI_VERSION} (rebuild it with `make clean all`)")
                continue
            _declare(lib)
            lib.path = path
            return lib
        except (OSError, AttributeError) as ex:
            errors.append(f"{path}: {ex}")
    searched = "\n  ".join(candidate_paths())
    raise NativeUnavailableError(
        "The native library is not available. Build it with `make` in the project folder "
        "(see README.md), or set ENBN_LIBRARY to its path. Searched:\n  " + searched
        + ("\nProblems found:\n  " + "\n  ".join(errors) if errors else ""))


def is_available():
    """True if the native library can be loaded in this process."""
    try:
        load()
        return True
    except NativeUnavailableError:
        return False
