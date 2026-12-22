# Native Rust code in an enb experiment

A small Rust crate that exports numeric kernels through the **C ABI**, the Python bindings that pass numpy arrays to it
without copying, and an enb experiment whose column functions call it from the parallel worker processes. The Python
side (`fastkernels/`, `kernel_tasks.py`, the stages, the benchmark and the self-check) is identical to the one of the C
template (`enb install native-c`), which exports exactly the same functions: only the library differs. Replace the kernels
with your own and keep the rest.

```
Cargo.toml               the crate: a cdylib with no dependencies (builds offline)
src/lib.rs               the kernels and the exported C functions
Makefile                 cargo build --release, then copies the library to build/libenbn.so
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
make                      # cargo build --release, then build/libenbn.so (needs Rust and make)
python3 test_fastkernels.py
python3 benchmark.py
python3 s0_make_data.py   # writes data/ (about 16 MB; --small for about 2 MB)
python3 s1_kernels.py     # runs the experiment in parallel and draws output/s1_kernels/
```

If `cargo` is not installed, `enb install native-rust` still copies the files and tells you how to install Rust (with
rustup, no root needed: `curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh`, then open a new terminal);
run `make` afterwards. Until the library is built, everything runs with the numpy fallback (once, with a
`RuntimeWarning`), and `s1_kernels.py` skips the "native" task. Set `ENBN_REQUIRE_NATIVE=1` to make a missing library an
error. (`enb run` executes stages in a container: the library would have to be built inside it too, which this template
does not set up.)

## Why a plain cdylib with ctypes (and when PyO3 and maturin are better)

* A `cdylib` that exports `#[no_mangle] pub extern "C"` functions is a C library written in Rust: no external crates,
  so `cargo build --release` works offline, and it is loaded with `ctypes` exactly like the C one. ctypes is in the
  standard library, releases the GIL during each call, and `np.ctypeslib.ndpointer` checks dtype, contiguity and alignment
  of every array before its pointer reaches Rust. No dependency is installed by `enb install`.
* **PyO3 + maturin** would be the better choice for a real Python extension module: it generates the module, converts
  types, raises Python exceptions from `Result`, accepts numpy arrays safely through the `numpy` crate (typed, borrow
  checked), exposes classes, and builds wheels with one command (`maturin develop` / `maturin build`). Its price is
  two build-time crates (needing network or a vendored registry), a Python-version-specific ABI unless `abi3` is used, and a
  heavier toolchain. This template implements the offline variant on purpose; move to PyO3 when you outgrow plain pointers
  and sizes (strings, structs, callbacks, many functions).

## Adding a function

1. In `src/lib.rs`, write `#[no_mangle] pub unsafe extern "C" fn enbn_my_kernel(x: *const f64, n: usize, out: *mut f64) -> c_int`
   and put its body inside `guard(|| { ... })`. Return `ENBN_OK` (0) or an `ENBN_ERR_*` code, and write the result through
   an output pointer. Build slices only with the helper `input(ptr, n)`: it returns an empty slice for `n == 0` and `None`
   for a NULL pointer (`slice::from_raw_parts` with a NULL pointer is undefined behavior even for length 0).
2. If you changed the meaning of an existing signature, increment `ENBN_ABI_VERSION` in `src/lib.rs` and `ABI_VERSION` in
   `fastkernels/_library.py`: a stale library is refused with a clear message.
3. In `fastkernels/_library.py::_declare` set `argtypes` and `restype` of the new function. **Never skip this**: ctypes
   would assume `int` arguments (32 bits) and truncate pointers and sizes.
4. In `fastkernels/__init__.py` add a wrapper `native_my_kernel(x)` (convert the input with `_numeric` / `_bytes`, allocate the
   output, call, pass the code to `_check`, return a Python value), add it to `NATIVE`, and add its numpy and pure Python
   versions to `reference.py`, which is also what the tests compare against.
5. Add a test in `test_fastkernels.py` (compare with numpy for several dtypes and lengths, including 0) and, if it should
   appear in the experiment, a column in `kernel_tasks.py`. Run `make check`.

## Memory, dtypes and contiguity

* **Python allocates, Rust only borrows.** Inputs are `*const T` pointers valid for the duration of the call, turned into
  slices with `input()`; outputs are allocated by the Python wrapper (a `ctypes.c_double`, or a numpy array such as the
  256 counts of `byte_histogram`) and filled by Rust. The library never hands out memory that Python would have to free,
  and never keeps a pointer after returning. Do not return a `Vec`, `String` or `Box` across the boundary (Python
  cannot free it with Rust's allocator). If a function must return a variable amount of data, make a first call that
  returns the size, allocate in Python, and call a second time to fill it.
* **dtype.** Every typed function exists once per supported dtype (`enbn_sum_squares_f32`, ...), generated by the
  `define_numeric!` macro for u8, i8, u16, i16, u32, i32, f32 and f64. Other dtypes (int64, bool, float16, complex,
  strings) raise `TypeError` from the wrapper; convert with `astype` yourself, a hidden conversion could copy gigabytes or
  lose precision.
* **Contiguity and byte order.** The Rust code assumes C-contiguous, aligned, native-endian memory. A wrapper calls
  `np.require(x, dtype, ["C_CONTIGUOUS", "ALIGNED"])`: it returns the same array (no copy) when it is already like that,
  and a temporary contiguous copy for strided views, transposes, Fortran-ordered, unaligned or big-endian arrays, so
  those inputs are correct but cost a copy. Multi-dimensional arrays are flattened. Read-only arrays are fine
  (the inputs are `*const`).
* The byte functions take any buffer: `bytes`, `bytearray`, `memoryview` or an array of any dtype (compared by its bytes
  in memory).
* Lengths are element counts (`usize` is `ctypes.c_size_t`). Float results are accumulated in double precision, in
  four partial sums, so they can differ from numpy's in the last bits (compare with `rtol`, not `==`).

## Threads, processes and enb workers

* The functions are **reentrant**: no `static mut`, no global state. They can run in several threads, and because the
  GIL is released they really do run in parallel. If you add a global, make it `Sync` (atomics, `Mutex`).
* In enb, rows are computed in worker **processes**. The shared library is loaded by each process the first time it is
  needed (`@functools.lru_cache` in `_library.load`); nothing ctypes-related is pickled. Tasks keep only the name of the
  backend (`KernelTask(backend="native")`), and workers import `fastkernels` and `kernel_tasks` from the project folder,
  which is on the path when the script is run from there. **Never store `ctypes` objects, pointers or numpy views of
  native memory in a task or in a column**: they cannot be pickled or persisted.
* `worker_pid` in the result table shows which process computed each row.
* Timings in the table are measured inside parallel workers that compete for CPU and memory bandwidth: use
  `--cpu_limit 1` (and nothing else running) for clean numbers, or `benchmark.py`, which is single-process.

## Error handling

* **A panic must never unwind into Python** (undefined behavior, usually a crash). Every exported function runs its body
  through `guard`, which uses `std::panic::catch_unwind` and returns `ENBN_ERR_INTERNAL`; the panic message is still
  printed to stderr by Rust's default hook. This needs `panic = "unwind"` (the default) in `Cargo.toml`: with
  `panic = "abort"` a panic kills the worker.
* Functions return a code (`ENBN_ERR_NULL_POINTER`, `ENBN_ERR_INVALID`, `ENBN_ERR_INTERNAL`) that the wrapper turns into
  `fastkernels.NativeError(code)` with the library's message (`enbn_error_message`). Validate in Python first (sizes,
  dtypes: `ValueError`, `TypeError`) and again in Rust (null pointers, ranges). What Rust cannot detect is a pointer that is
  not valid memory or a length larger than the buffer, which is why wrappers always take `n` from the numpy array they pass.
  Inside `unsafe` blocks that is your responsibility: keep them small.
* `enbn_debug_fail(mode)` exists only to test the error path (`fastkernels.debug_fail`); mode 2 really panics.

## Build notes

* `make` runs `cargo build --release` (override with `make CARGO=/path/to/cargo`) and copies
  `target/release/libenbn.so` (`.dylib` on macOS, `enbn.dll` on Windows) to `build/`. `Cargo.toml` enables `lto` and
  `codegen-units = 1`. It does **not** use `target-cpu=native`: a binary built for one CPU can crash with "illegal
  instruction" on another machine of a cluster; add `make RUSTFLAGS="-C target-cpu=native"` only for local use. The Python code
  also finds a library built by a plain `cargo build --release` in `target/release/`.
* Only Linux has been tested. `ENBN_LIBRARY=/path/to/lib` loads another file; `ENBN_DISABLE_NATIVE=1` pretends the
  library is missing.
* `make clean` removes `build/`, `target/` and `Cargo.lock`.

## Benchmark

`python3 benchmark.py` prints, for each kernel and array size, the best time of the native code, of numpy and of pure
Python, and the speed-up. The native code is orders of magnitude faster than pure Python; it wins clearly over numpy where
numpy needs temporaries or a table lookup (Hamming distance, byte entropy, integer arrays); it ties or loses on float sums
of squares and dot products, which numpy runs in hand-tuned BLAS; and it loses on tiny arrays because of the fixed call
overhead (several microseconds). Measure your own kernel before rewriting it.
