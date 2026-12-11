#!/usr/bin/env python3
"""Self-check of the bindings: every native function against the numpy and pure Python references, including the
corner cases (empty arrays, non-contiguous, unaligned or byte-swapped input, wrong types) and the error path.

Usage: python3 test_fastkernels.py      (or `make check`; the library must have been built with `make`)
"""
import concurrent.futures
import os
import subprocess
import sys
import unittest

import numpy as np

import fastkernels
from fastkernels import reference

HERE = os.path.dirname(os.path.abspath(__file__))
DTYPES = [np.uint8, np.int8, np.uint16, np.int16, np.uint32, np.int32, np.float32, np.float64]
LENGTHS = [0, 1, 3, 4, 5, 8, 17, 1000, 100_003]


def random_array(dtype, length, seed=0):
    rng = np.random.default_rng(seed)
    dtype = np.dtype(dtype)
    if dtype.kind == "f":
        return rng.normal(0, 50, length).astype(dtype)
    info = np.iinfo(dtype)
    return rng.integers(info.min // 4 if info.min else 0, info.max // 4, length).astype(dtype)


@unittest.skipUnless(fastkernels.native_available(), "the native library is not built: run `make`")
class TestNative(unittest.TestCase):
    def assert_close(self, expected, obtained) -> None:
        self.assertTrue(np.isclose(expected, obtained, rtol=1e-9, atol=0), (expected, obtained))

    def test_backend(self) -> None:
        self.assertIn(fastkernels.backend(), ("c", "rust"))

    def test_sum_squares_and_dot_all_dtypes_and_lengths(self) -> None:
        for dtype in DTYPES:
            for length in LENGTHS:
                x, y = random_array(dtype, length, 1), random_array(dtype, length, 2)
                with self.subTest(dtype=np.dtype(dtype).name, length=length):
                    self.assert_close(reference.numpy_sum_squares(x), fastkernels.native_sum_squares(x))
                    self.assert_close(reference.numpy_dot(x, y), fastkernels.native_dot(x, y))
                    self.assertIsInstance(fastkernels.native_sum_squares(x), float)

    def test_empty_inputs(self) -> None:
        self.assertEqual(0.0, fastkernels.sum_squares(np.array([], dtype=np.float32)))
        self.assertEqual(0.0, fastkernels.dot(np.array([], dtype=np.int16), np.array([], dtype=np.int16)))
        self.assertEqual(0, fastkernels.hamming_distance(b"", b""))
        self.assertEqual(0.0, fastkernels.byte_entropy(b""))
        self.assertEqual(0, fastkernels.byte_histogram(b"").sum())

    def test_non_contiguous_and_unusual_layouts_are_safe(self) -> None:
        base = random_array(np.float64, 10_000, 3)
        matrix = base.reshape(100, 100)
        layouts = {
            "strided": base[::3], "reversed": base[::-1], "transposed": matrix.T, "fortran": np.asfortranarray(matrix),
            "column": matrix[:, 5], "sub-block": matrix[10:20, 10:20], "2-D contiguous": matrix,
            "read-only": np.frombuffer(base.tobytes(), dtype=np.float64),
            "unaligned": np.frombuffer(b"\0" + base[:1000].tobytes(), dtype=np.float64, offset=1),
            "big-endian": base.astype(">f8"), "zero-d": np.array(3.5)}
        for name, array in layouts.items():
            with self.subTest(layout=name):
                self.assert_close(reference.numpy_sum_squares(array), fastkernels.native_sum_squares(array))
                self.assert_close(reference.numpy_dot(array, array), fastkernels.native_dot(array, array))
                self.assertEqual(reference.numpy_hamming_distance(array, array[::-1] if array.ndim == 1 else array),
                                 fastkernels.native_hamming_distance(array, array[::-1] if array.ndim == 1 else array))
                np.testing.assert_array_equal(reference.numpy_byte_histogram(array), fastkernels.native_byte_histogram(array))

    def test_contiguous_input_is_not_copied(self) -> None:
        x = random_array(np.float64, 1000)
        self.assertTrue(np.shares_memory(x, fastkernels._numeric(x)))  # pylint: disable=protected-access
        self.assertFalse(np.shares_memory(x, fastkernels._numeric(x[::2])))  # pylint: disable=protected-access

    def test_wrong_input_is_an_exception_not_a_crash(self) -> None:
        with self.assertRaises(TypeError):
            fastkernels.native_sum_squares(np.arange(3, dtype=np.int64))
        with self.assertRaises(TypeError):
            fastkernels.native_sum_squares(np.array(["a", "b"]))
        with self.assertRaises(TypeError):
            fastkernels.native_dot(np.ones(3, np.float32), np.ones(3, np.float64))
        with self.assertRaises(ValueError):
            fastkernels.native_dot(np.ones(3), np.ones(4))
        with self.assertRaises(ValueError):
            fastkernels.native_hamming_distance(b"abc", b"ab")
        with self.assertRaises(TypeError):
            fastkernels.native_hamming_distance("abc", "abd")
        with self.assertRaises(TypeError):
            fastkernels.native_byte_entropy(np.array([object()]))

    def test_hamming_distance(self) -> None:
        rng = np.random.default_rng(5)
        for length in list(range(0, 20)) + [1000, 4097]:
            a = rng.integers(0, 256, length, dtype=np.uint8)
            b = rng.integers(0, 256, length, dtype=np.uint8)
            with self.subTest(length=length):
                expected = reference.python_hamming_distance(a, b)
                self.assertEqual(expected, fastkernels.native_hamming_distance(a, b))
                self.assertEqual(expected, fastkernels.native_hamming_distance(a.tobytes(), bytearray(b)))
                self.assertEqual(expected, fastkernels.native_hamming_distance(memoryview(a), b))
        self.assertEqual(8, fastkernels.native_hamming_distance(b"\x00", b"\xff"))
        # arrays of other dtypes are compared by their bytes
        x = random_array(np.int32, 100)
        self.assertEqual(0, fastkernels.native_hamming_distance(x, x.copy()))

    def test_histogram_and_entropy(self) -> None:
        data = random_array(np.uint8, 5000, 7)
        np.testing.assert_array_equal(np.bincount(data, minlength=256), fastkernels.native_byte_histogram(data))
        self.assertEqual(np.uint64, fastkernels.native_byte_histogram(data).dtype)
        self.assert_close(reference.numpy_byte_entropy(data), fastkernels.native_byte_entropy(data))
        self.assertEqual(0.0, fastkernels.native_byte_entropy(bytes(100)))
        self.assert_close(8.0, fastkernels.native_byte_entropy(bytes(range(256)) * 3))
        self.assert_close(1.0, fastkernels.native_byte_entropy(b"ab" * 50))

    def test_error_codes_become_exceptions(self) -> None:
        fastkernels.debug_fail(0)
        for mode in (1, 2, 99):
            with self.assertRaises(fastkernels.NativeError) as context:
                fastkernels.debug_fail(mode)
            self.assertEqual(2 if mode == 1 else 3, context.exception.code)
        # and the interpreter is still alive and well after an internal failure
        self.assertEqual(14.0, fastkernels.native_sum_squares(np.array([1.0, 2.0, 3.0])))

    def test_threads_give_the_same_results(self) -> None:
        """ctypes releases the GIL during the call, and the functions have no global state."""
        arrays = [random_array(np.float32, 200_000, seed) for seed in range(8)]
        expected = [fastkernels.native_sum_squares(a) for a in arrays]
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            for _ in range(5):
                self.assertEqual(expected, list(pool.map(fastkernels.native_sum_squares, arrays)))

    def test_implementations_agree_on_small_inputs(self) -> None:
        x, y = random_array(np.int16, 500, 11), random_array(np.int16, 500, 12)
        for name in ("numpy", "python"):
            other = fastkernels.get_backend(name)
            self.assert_close(other.sum_squares(x), fastkernels.native_sum_squares(x))
            self.assert_close(other.dot(x, y), fastkernels.native_dot(x, y))
            self.assertEqual(other.hamming_distance(x, y), fastkernels.native_hamming_distance(x, y))
            self.assert_close(other.byte_entropy(x), fastkernels.native_byte_entropy(x))
        with self.assertRaises(ValueError):
            fastkernels.get_backend("fortran")


class TestFallback(unittest.TestCase):
    """Without the library the module falls back to numpy, or refuses if ENBN_REQUIRE_NATIVE is set."""

    def run_python(self, code, **env):
        return subprocess.run([sys.executable, "-W", "always", "-c", code], cwd=HERE, capture_output=True, text=True,
                              env=dict(os.environ, ENBN_DISABLE_NATIVE="1", **env), timeout=120, check=False)

    def test_fallback_to_numpy_with_one_warning(self) -> None:
        result = self.run_python("import numpy as np, fastkernels as f; "
                                 "print(f.backend(), f.sum_squares(np.arange(4.0)), f.sum_squares(np.ones(2)))")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("numpy 14.0 2.0", result.stdout.strip())
        self.assertEqual(1, result.stderr.count("native library is not built"))

    def test_native_can_be_required(self) -> None:
        result = self.run_python("import fastkernels as f; f.sum_squares([1.0])", ENBN_REQUIRE_NATIVE="1")
        self.assertNotEqual(0, result.returncode)
        self.assertIn("NativeUnavailableError", result.stderr)


if __name__ == "__main__":
    unittest.main()
