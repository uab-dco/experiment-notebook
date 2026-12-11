.. include:: ./tag_definition.rst

.. _native_code:

Native code (C, C++, Rust) in your experiments
==============================================

When a column function spends its time in a loop that numpy cannot express as a few vectorized operations (bit
tricks, a custom entropy coder, a sequential scan, a codec kernel...), the cheapest speed-up is to write that loop in
C, C++ or Rust and call it from Python. |enb| ships two templates that give a project a small native library, Python
bindings that pass numpy arrays **without copying them**, and an |Experiment| that calls the library from its
parallel worker processes::

    enb install native-c project_c          # C library, built with make
    enb install native-rust project_rust    # Rust crate (cdylib, no external crates), built with cargo

Both templates are listed by ``enb install --list`` under the tag ``native``. They are the same project in two languages:
the Python side (``fastkernels/``, the example stages, the benchmark and the tests) is identical and loads either
library, which export the same C functions. Each one has a ``README.md`` with the layout, how to build, how to add a
function and the rules below in detail.

What is in the template
-----------------------

.. code-block:: text

    Makefile                 builds build/libenbn.so
    src/enbn.h, src/enbn.c   the C library   (Rust: Cargo.toml and src/lib.rs)
    fastkernels/             the Python bindings, with numpy and pure Python reference versions
    kernel_tasks.py          the ExperimentTask and Experiment that call the kernels
    s0_make_data.py          writes the synthetic input files
    s1_kernels.py            declarative script: dataset, experiment, plots
    benchmark.py             micro-benchmark: native vs numpy vs pure Python
    test_fastkernels.py      self-check of the bindings against numpy

The kernels are a sum of squares and a dot product (eight integer and floating point dtypes), the Hamming distance
between two buffers, and the histogram and entropy of the bytes of a buffer. They are only examples: replace them.

Using the library from enb
--------------------------

The experiment is the usual declarative script. The task only stores the *name* of the implementation, and every
worker process imports ``fastkernels``, which loads the shared library the first time it is used:

.. code-block:: python

    # kernel_tasks.py (excerpt)
    class KernelTask(enb.experiment.ExperimentTask):
        def __init__(self, backend):                 # "native", "numpy" or "python"
            super().__init__(param_dict=dict(backend=backend))

    class KernelExperiment(enb.experiment.Experiment):
        @enb.atable.column_function("hamming", "hamming_seconds")
        def set_hamming(self, sample, row):
            path, task = self.index_to_path_task(sample)
            x = np.fromfile(path, dtype=...)
            row["hamming"], row["hamming_seconds"] = best_of(
                lambda: task.kernels.hamming_distance(x, x[::-1].copy()), repetitions=5)

    # s1_kernels.py
    data = enb.Dataset("data")
    experiment = KernelExperiment(tasks=default_tasks(), dataset_paths=data)
    analysis = enb.Analysis(experiment)
    analysis.plot(enb.Scatter("log10_size_bytes", "hamming_seconds", group_by="task_label", semilog_y=True))

The result has one row per file and implementation, so the plot compares native code, numpy and pure Python on the same
inputs, and the ``worker_pid`` column shows that the native code ran in the worker processes. Run it with
``python3 s0_make_data.py && python3 s1_kernels.py`` in the installed folder.

Binding technique: ctypes
-------------------------

The bindings use :mod:`ctypes`, from the standard library:

- No dependency and no compilation of the bindings: only the library is built, so ``enb install`` downloads nothing.
- ``ctypes.CDLL`` **releases the GIL** during each call, so native code in several threads runs in parallel.
- A numpy array is passed as a pointer with no copy, and ``np.ctypeslib.ndpointer`` checks its dtype, contiguity and
  alignment on every call (a wrong buffer is an exception, not a crash).
- Its costs: signatures are declared twice (header and ``_declare``) and each call adds a few microseconds, so it pays
  off from some thousands of elements. cffi is a fine alternative (a dependency and a compile step); pybind11, Cython
  or PyO3 are better when you pass richer objects (classes, strings, callbacks) or need the lowest call overhead.

Rules that keep it safe
-----------------------

- **Python allocates, native code borrows.** Inputs are ``const`` pointers valid during the call; outputs are
  allocated by the Python wrapper and filled by the library, which never allocates memory that Python must free and never
  keeps a pointer after returning.
- **Arrays.** Wrappers convert with ``np.require(x, dtype, ["C_CONTIGUOUS", "ALIGNED"])``: contiguous input is passed
  as it is, and strided views, transposes, unaligned or big-endian arrays get one temporary contiguous copy. Unsupported
  dtypes raise ``TypeError``. The length always comes from the numpy array.
- **Errors.** Native functions return a code and never call ``exit``, never abort and never print; the wrapper raises
  ``NativeError``. In Rust every exported function catches panics (``catch_unwind``), because a panic that crosses the
  boundary is undefined behavior.
- **Threads and processes.** The functions are reentrant (no global state). enb computes rows in worker *processes*:
  never store ctypes objects or pointers in a task or in a column (they cannot be pickled); load the library inside
  the worker, as the template does.
- **Missing toolchain.** Without a compiler (C) or ``cargo`` (Rust), ``enb install`` copies the files, says what to
  install (``build-essential``; rustup) and the example runs with the numpy fallback until you run ``make``. With
  ``ENBN_REQUIRE_NATIVE=1`` a missing library is an error instead.
- **Portability.** The default flags avoid ``-march=native`` (``target-cpu=native`` in Rust): a library built for one
  CPU can crash with "illegal instruction" on another node of a cluster. Only Linux is tested.

What to expect from the speed
-----------------------------

``benchmark.py`` (one thread; numpy's BLAS limited to one thread too) on a 12-core Linux machine, best of 21 runs,
float64 arrays, speed-up of the native code (C | Rust) over numpy; values below 1 mean numpy is faster:

.. list-table::
   :header-rows: 1

   * - Kernel
     - 1 000 elements
     - 100 000 elements
     - 10 000 000 elements
   * - sum of squares
     - 0.3x | 0.3x
     - 0.5x | 0.5x
     - 0.9x | 0.9x
   * - dot product
     - 0.2x | 0.2x
     - 0.6x | 0.6x
     - 1.0x | 1.0x
   * - Hamming distance
     - 2.1x | 2.1x
     - 21x | 32x
     - 17x | 22x
   * - byte entropy
     - 2.5x | 2.4x
     - 2.9x | 3.7x
     - 6.1x | 7.6x

Over pure Python the native code is 80 to 1600 times faster at 100 000 elements (230-308x on the float sums, 81-101x
on the entropy, 1033-1621x on the Hamming distance). With int16 arrays, where numpy has to convert to float64, the native
code is 3.5-4x faster on the sum of squares and 4-8x on the dot product at 10 million elements. So: numpy is already
excellent for one vectorized expression on floats (its dot product is hand-tuned SIMD code); native code wins where
numpy needs lookups or temporary arrays, for sequential algorithms, and always against Python loops. Measure before
rewriting, and remember the fixed cost of a call on small arrays.

Timings stored by an experiment are measured while all the workers compete for the CPU: use ``--cpu_limit 1`` for clean
numbers.

C++ instead of C
----------------

Keep the C ABI at the boundary and nothing changes in Python: rename ``src/enbn.c`` to ``src/enbn.cpp`` and compile it with
``$(CXX) -O3 -fPIC -std=c++17 -fvisibility=hidden -shared``; ``enbn.h`` already has the ``extern "C"`` guard; use any C++ inside
(templates instead of the macros, ``std::vector``) but wrap each exported body in ``try { ... } catch (...) { return
ENBN_ERR_INTERNAL; }``, since an exception must not cross the boundary; and export only pointers, sizes and plain numbers,
never C++ types. The README of the C template has these steps in detail; there is no separate C++ template.

Rust, PyO3 and maturin
----------------------

The Rust template exports ``#[no_mangle] pub extern "C"`` functions from a ``cdylib`` with no external crates, so that
``cargo build --release`` works offline and the same ctypes bindings load it. For a bigger interface, PyO3 with maturin
is the better tool: it converts types, raises Python exceptions from ``Result``, accepts numpy arrays safely through the
``numpy`` crate and builds wheels (``maturin develop``), at the price of build-time crates and a heavier toolchain. The
template README explains when to switch.
