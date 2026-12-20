# Native C code in an enb experiment

A small C library of numeric kernels, Python bindings that pass numpy arrays to it **without copying**, and an enb
experiment whose column functions call it from the parallel worker processes. Replace the kernels with your own and
keep the rest.

```
Makefile                 builds build/libenbn.so (build/libenbn.dylib on macOS)
src/enbn.h, src/enbn.c   the C library: header with the contract, and the kernels
fastkernels/             the Python side (importable package)
    __init__.py            the public functions, argument checks, error handling, fallback
    _library.py            finds and loads the library with ctypes, declares every signature
    reference.py           numpy and pure Python versions of the kernels (oracle, baseline, fallback)
kernel_tasks.py          enb ExperimentTask and Experiment that call the kernels (also in the workers)
s0_make_data.py          stage 0: writes the synthetic input files into data/
s1_kernels.py            stage 1: declarative script: dataset, experiment, plots
benchmark.py             micro-benchmark: native vs numpy vs pure Python
test_fastkernels.py      self-check of the bindings against numpy (dtypes, empty and non-contiguous input, errors)
```

## Quick start

```
make                      # builds build/libenbn.so (needs a C compiler and make)
python3 test_fastkernels.py
python3 benchmark.py
python3 s0_make_data.py   # writes data/ (about 16 MB; --small for about 2 MB)
python3 s1_kernels.py     # runs the experiment in parallel and draws output/s1_kernels/
```

Run the stages directly with `python3` as above. (`enb run` executes stages in a container: the library would have to be
built inside it too, which this template does not set up.) Without the library, everything still runs: the Python code
falls back to the numpy versions (once, with a `RuntimeWarning`) and `s1_kernels.py` skips the "native" task. To make a missing library an error, set `ENBN_REQUIRE_NATIVE=1`.

The kernels (`fastkernels.<name>`): `sum_squares(x)`, `dot(x, y)` (uint8, int8, uint16, int16, uint32, int32, float32 and
float64 arrays, accumulated in double precision), `hamming_distance(a, b)` (differing bits between two buffers),
`byte_histogram(buf)` (256 counts) and `byte_entropy(buf)` (bits per byte).

## Why ctypes (and not cffi, pybind11, Cython or a CPython extension)

* ctypes is in the standard library: the bindings need no dependency and no compilation of their own. Only the C
  library is built, with a two-line Makefile, and `enb install` does not have to download anything.
* The library is loaded with `ctypes.CDLL`, which **releases the GIL during every call**, so native code can run in
  several threads at once and never blocks Python threads. (`ctypes.PyDLL` would keep the GIL; do not use it here.)
* Arrays are passed as plain pointers. `np.ctypeslib.ndpointer(dtype, flags=...)` checks dtype, contiguity and
  alignment at every call and raises `ctypes.ArgumentError` instead of letting a wrong buffer reach C.
* The cost is that signatures are declared twice (header and `_library._declare`), and that each call has a fixed
  overhead of a few microseconds (argument checks and conversion): use it for arrays of thousands of elements or more.
  cffi is an equally good choice (it can read the header, and its API mode has less call overhead) but adds a
  dependency and a compile step; pybind11/Cython pay off when you pass richer objects (classes, strings, callbacks)
  or need the lowest call overhead.

## Adding a function

1. Declare it in `src/enbn.h` and implement it in `src/enbn.c`: `int enbn_my_kernel(const double *x, size_t n, double *out)`.
   Return `ENBN_OK` (0), or an `ENBN_ERR_*` code; write the result through an output pointer. Check pointers
   (`ENBN_ERR_NULL_POINTER`; a NULL data pointer is legal only when `n == 0`) and anything else a caller could get wrong.
2. If you changed the meaning of an existing signature, increment `ENBN_ABI_VERSION` in `enbn.h` and `ABI_VERSION` in
   `fastkernels/_library.py`: a stale library is then refused with a clear message.
3. In `fastkernels/_library.py::_declare` set `argtypes` and `restype` of the new function. **Never skip this**: ctypes
   would assume `int` arguments (32 bits) and truncate pointers and sizes.
4. In `fastkernels/__init__.py` add a wrapper `native_my_kernel(x)`: convert the input (`_numeric` / `_bytes`), allocate the
   output, call, pass the code to `_check`, return a Python value. Add `my_kernel` to `NATIVE`, and its numpy and pure
   Python versions to `reference.py`, which is also what the tests compare against.
5. Add a test in `test_fastkernels.py` (compare with numpy for several dtypes and lengths, including 0) and, if it should
   appear in the experiment, a column in `kernel_tasks.py`. Run `make check`.

## Memory, dtypes and contiguity

* **Python allocates, C only borrows.** Inputs are `const` pointers valid for the duration of the call; outputs are
  allocated by the Python wrapper (a `ctypes.c_double`, or a numpy array such as the 256 counts of
  `byte_histogram`) and filled by C. The library never allocates, never frees and never keeps a pointer after it
  returns, so there is nothing to release and no way to leak or to hold a dangling pointer. Keep it that way: if a
  function must return a variable amount of data, make a first call that returns the size, allocate in Python, and call a
  second time to fill it.
* **dtype.** Every typed function exists once per supported dtype (`enbn_sum_squares_f32`, ...), generated by a macro.
  Other dtypes (int64, bool, float16, complex, strings) raise `TypeError` from the wrapper; convert with `astype`
  yourself, a hidden conversion could copy gigabytes or lose precision (an int64 above 2**53 does not fit a double).
* **Contiguity and byte order.** The C code assumes C-contiguous, aligned, native-endian memory. A wrapper calls
  `np.require(x, dtype, ["C_CONTIGUOUS", "ALIGNED"])`: it returns the same array (no copy) when it is already like that,
  and a temporary contiguous copy for strided views, transposes, Fortran-ordered, unaligned or big-endian arrays, so
  those inputs are correct but cost a copy. Multi-dimensional arrays are flattened (a view for C-contiguous ones).
  Read-only arrays are fine (the inputs are `const`).
* The byte functions take any buffer: `bytes`, `bytearray`, `memoryview` or an array of any dtype (compared by its
  bytes in memory).
* `size_t` is `ctypes.c_size_t`; lengths are element counts. Float results are accumulated in double precision, in
  four partial sums, so they can differ from numpy's in the last bits (compare with `rtol`, not `==`).

## Threads, processes and enb workers

* The functions are **reentrant**: no global variables, no static buffers. They can run in several threads, and
  because the GIL is released, they really do run in parallel. Do not add global state without a lock.
* In enb, rows are computed in worker **processes**. The shared library is loaded by each process the first time it is
  needed (`@functools.lru_cache` in `_library.load`); nothing ctypes-related is pickled. Tasks keep only the name of
  the backend (`KernelTask(backend="native")`), and workers import `fastkernels` and `kernel_tasks` from the project
  folder, which is on the path when the script is run from there (or with `enb run`). **Never store `ctypes` objects,
  pointers or numpy views of native memory in a task or in a column**: they cannot be pickled or persisted.
* `worker_pid` in the result table shows which process computed each row: with the default parallelism it differs
  from the pid of the main script.
* Timings in the table are measured inside parallel workers that compete for the CPU, caches and memory bandwidth:
  use `--cpu_limit 1` (and nothing else running) for clean numbers, or `benchmark.py`, which is single-process.

## Error handling

* C never calls `exit()`, `abort()` or `assert()` on input it does not control, and never prints. It returns a code
  (`ENBN_ERR_NULL_POINTER`, `ENBN_ERR_INVALID`, `ENBN_ERR_INTERNAL`) that the wrapper turns into
  `fastkernels.NativeError(code)` with the library's message (`enbn_error_message`).
* Validate in Python first (sizes, dtypes: `ValueError`, `TypeError`) and again in C (null pointers, ranges): C is the
  last line of defence, not the place for friendly messages. What C cannot detect is a pointer that is not valid memory
  or a length larger than the buffer, which is why wrappers always take `n` from the numpy array they pass.
* A segmentation fault in C kills the whole worker (enb would report a broken pool). While developing, build with
  `make CFLAGS="-O1 -g -fPIC -fsanitize=address,undefined"` and run `python3 test_fastkernels.py` with
  `LD_PRELOAD=$(gcc -print-file-name=libasan.so)`.
* `enbn_debug_fail(mode)` exists only to test the error path (`fastkernels.debug_fail`).

## Build notes

* `make` uses `cc` (override with `make CC=clang`), `-O3 -fPIC`, hidden symbols (only `ENBN_API` functions are exported)
  and warnings as errors. It does **not** use `-march=native`: a binary built for one CPU can crash with "illegal
  instruction" on another machine of a cluster. Add `CFLAGS="... -mavx2"` only if all your nodes have it.
* macOS builds `libenbn.dylib` and Windows (MinGW/MSYS) `enbn.dll`; only Linux has been tested. With MSVC, compile
  `src/enbn.c` to `build/enbn.dll` yourself (the header already uses `__declspec(dllexport)`).
* `ENBN_LIBRARY=/path/to/lib` loads another file; `ENBN_DISABLE_NATIVE=1` pretends the library is missing.

## C++ instead of C

Write the kernels in C++ and keep the C ABI at the boundary, so nothing in Python changes:
1. Rename `src/enbn.c` to `src/enbn.cpp` and change the Makefile to `CXX ?= c++`, `CXXFLAGS ?= -O3 -fPIC -std=c++17 -fvisibility=hidden`
   and `$(CXX) $(CXXFLAGS) $(SHARED) -o $@ src/enbn.cpp`.
2. `enbn.h` already has the `extern "C"` guard, so include it from the `.cpp` file and every exported function keeps its
   unmangled name.
3. Use any C++ inside (templates instead of the macros, `std::vector`, `<numeric>`), but never let an exception cross the
   boundary: wrap each exported body in `try { ... } catch (...) { return ENBN_ERR_INTERNAL; }`.
4. Do not export C++ types (classes, `std::string`, references) from the functions: only pointers, `size_t` and plain numbers.
5. If you need `-lstdc++` explicitly, add it to `LDLIBS`.

## Benchmark

`python3 benchmark.py` prints, for each kernel and array size, the best time of the native code, of numpy and of pure
Python, and the speed-up. Typical (see the manual for the machine and numbers): the native code is orders of
magnitude faster than pure Python; it wins clearly over numpy where numpy needs temporaries or a table lookup (Hamming
distance, byte entropy, integer arrays); it ties or loses on float sums of squares and dot products, which numpy runs in
hand-tuned BLAS; and it loses on tiny arrays because of the fixed call overhead. Measure your own kernel before
rewriting it: numpy is already fast for operations that are one vectorized expression.
