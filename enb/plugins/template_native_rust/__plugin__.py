import os
import shutil

import enb

from enb.plugins.template_native_c.__plugin__ import NativeTemplateMixin


class NativeRustTemplate(NativeTemplateMixin, enb.plugins.Template):
    """Small Rust crate (cdylib, no external crates) that exports numeric kernels through the C ABI, the same ctypes
    bindings and enb experiment as the C template. Needs cargo and make; falls back to numpy without them.
    """
    name = "native-rust"
    label = "Rust library (C ABI, no crates) with Python (ctypes) bindings for numpy arrays, used by an enb experiment"
    tags = {"native", "documentation"}
    tested_on = {"linux"}
    # Nothing is downloaded: the bindings use ctypes (standard library) and numpy (already required by enb).
    required_pip_modules = []
    toolchain = "Rust"
    toolchain_help = """
        Install Rust with rustup (no root needed): curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh
        (see https://www.rust-lang.org/tools/install), then open a new terminal so that `cargo` is in your PATH.
        Make is also needed: `sudo apt install make` or your distribution's equivalent."""

    @classmethod
    def missing_tools(cls):
        return [t for t in ("cargo", "make") if not shutil.which(t)]
