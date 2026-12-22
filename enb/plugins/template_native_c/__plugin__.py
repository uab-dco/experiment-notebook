import os
import inspect
import platform
import shutil
import subprocess
import textwrap

import enb


class NativeTemplateMixin:
    """Build steps shared by the native-code templates (C here, Rust in `template_native_rust`).

    Installation copies the template and then builds the shared library with `make`. A missing toolchain is not an
    installation error: the files are installed, a message says what to install, and the Python code falls back to
    numpy until the library is built.
    """

    #: Name of the toolchain (for the messages), and the program that must be in the PATH to build.
    toolchain = None
    #: How to install the toolchain, for the message that is shown when it is missing.
    toolchain_help = None
    #: Files and folders (relative to the directory of the C template) of the Python side, shared by all the native
    #: templates; the others copy them from the C template instead of keeping a second copy.
    shared_python_files = ["fastkernels", "kernel_tasks.py", "s0_make_data.py", "s1_kernels.py", "benchmark.py",
                           "test_fastkernels.py"]

    @classmethod
    def missing_tools(cls):
        """Names of the programs needed to build that are not in the PATH."""
        raise NotImplementedError

    @classmethod
    def copy_shared_python_files(cls, installation_dir: str) -> None:
        """Copy `shared_python_files` from the C template into the installation dir (a no-op for the C template)."""
        c_dir = os.path.dirname(os.path.abspath(__file__))
        own_dir = os.path.dirname(os.path.abspath(inspect.getfile(cls)))
        if own_dir == c_dir:
            return
        for name in cls.shared_python_files:
            source, destination = os.path.join(c_dir, name), os.path.join(installation_dir, name)
            if os.path.exists(destination) and not enb.config.options.force:
                raise ValueError(f"Error installing template {cls.name}: {destination!r} already exists and "
                                 f"options.force={enb.config.options.force}. Run with -f to overwrite.")
            if os.path.isdir(source):
                shutil.rmtree(destination, ignore_errors=True)
                shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy(source, destination)

    @classmethod
    def build(cls, installation_dir: str) -> None:
        super().build(installation_dir=installation_dir)
        cls.copy_shared_python_files(installation_dir)
        missing = cls.missing_tools()
        if missing:
            enb.logger.warn(
                f"The {cls.toolchain} toolchain is incomplete ({', '.join(missing)} not found in the PATH), so the "
                f"native library was NOT built. The files are installed and the example works with the (slower) numpy "
                f"fallback.\n" + textwrap.indent(textwrap.dedent(cls.toolchain_help).strip(), "    ") + "\n"
                f"Then run `make` in {os.path.abspath(installation_dir)} to build the library.")
            return
        invocation = [shutil.which("make"), "-C", os.path.abspath(installation_dir)]
        result = subprocess.run(invocation, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"Error building template {cls.name} with `{' '.join(invocation)}` "
                               f"(status {result.returncode}).\n{textwrap.indent(result.stdout + result.stderr, '    ')}")
        enb.logger.verbose(result.stdout)

    @classmethod
    def report_successful_installation(cls, installation_dir: str) -> None:
        super().report_successful_installation(installation_dir=installation_dir)
        print(f"Next steps, in {os.path.abspath(installation_dir)}: read README.md; "
              f"`python3 test_fastkernels.py`; `python3 benchmark.py`; "
              f"`python3 s0_make_data.py && python3 s1_kernels.py`.")


class NativeCTemplate(NativeTemplateMixin, enb.plugins.Template):
    """Small C library of numeric kernels, its ctypes bindings for numpy arrays (no copies), and an enb experiment
    that calls them from the parallel workers. Needs a C compiler and make; falls back to numpy without them.
    """
    name = "native-c"
    label = "C library with Python (ctypes) bindings for numpy arrays, used by an enb experiment, with benchmark"
    tags = {"native", "documentation"}
    tested_on = {"linux"}
    # Nothing is downloaded: the bindings use ctypes (standard library) and numpy (already required by enb).
    required_pip_modules = []
    toolchain = "C"
    toolchain_help = """
        Install a C compiler and make, e.g. `sudo apt install build-essential` (Debian, Ubuntu),
        `xcode-select --install` (macOS) or your distribution's equivalent."""

    @classmethod
    def missing_tools(cls):
        compiler = os.environ.get("CC")
        has_compiler = any(shutil.which(c) for c in ([compiler] if compiler else []) + ["cc", "gcc", "clang"])
        return [t for t, ok in (("a C compiler", has_compiler), ("make", shutil.which("make"))) if not ok]
