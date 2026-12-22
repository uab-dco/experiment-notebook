#!/usr/bin/env python3
"""The core of enb does not need h5py, sortedcontainers or astropy: only the plugins that use them do."""
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

import enb

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS = os.path.join(ENB_ROOT, "enb", "plugins")


class TestCoreDependencies(unittest.TestCase):
    def test_import_enb_does_not_import_the_optional_libraries(self):
        code = ("import sys; sys.argv = ['x']; import enb, enb.datasets.formats.fits; "
                "print(sorted(m for m in ('h5py', 'sortedcontainers', 'astropy') if m in sys.modules))")
        env = dict(os.environ, PYTHONPATH=ENB_ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
        result = subprocess.run([sys.executable, "-c", code], cwd=ENB_ROOT, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, check=False)
        self.assertEqual(0, result.returncode, result.stdout)
        last_line = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout).strip().splitlines()[-1]
        self.assertEqual("[]", last_line, result.stdout)

    def test_import_enb_does_not_import_scipy(self):
        code = ("import sys; sys.argv = ['x']; import enb; "
                "print(sorted(m for m in sys.modules if m.split('.')[0] == 'scipy'))")
        env = dict(os.environ, PYTHONPATH=ENB_ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
        result = subprocess.run([sys.executable, "-c", code], cwd=ENB_ROOT, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, check=False)
        self.assertEqual(0, result.returncode, result.stdout)
        last_line = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout).strip().splitlines()[-1]
        self.assertEqual("[]", last_line, result.stdout)

    def test_setup_does_not_require_them(self):
        with open(os.path.join(ENB_ROOT, "setup.py"), encoding="utf-8") as setup_file:
            text = setup_file.read()
        for name in ("h5py", "sortedcontainers", "astropy"):
            self.assertNotIn(f'"{name}"', text)

    def test_core_modules_do_not_import_them_at_module_level(self):
        pattern = re.compile(r"^(import|from)\s+(h5py|sortedcontainers|astropy)\b", re.M)
        for directory, subdirs, files in os.walk(os.path.join(ENB_ROOT, "enb")):
            if os.path.abspath(directory).startswith(PLUGINS):
                continue
            for name in files:
                if name.endswith(".py"):
                    with open(os.path.join(directory, name), encoding="utf-8") as source:
                        self.assertIsNone(pattern.search(source.read()), os.path.join(directory, name))

    def test_each_plugin_that_imports_them_declares_the_pip_module(self):
        for plugin, module in (("plugin_hdf5", "h5py"), ("plugin_jpeg", "sortedcontainers"),
                               ("plugin_lcnl", "sortedcontainers"), ("plugin_mcalic", "sortedcontainers"),
                               ("plugin_fpack", "astropy"), ("plugin_fits", "astropy"),
                               ("plugin_iraf_photometry", "astropy")):
            with open(os.path.join(PLUGINS, plugin, "__plugin__.py"), encoding="utf-8") as plugin_file:
                self.assertRegex(plugin_file.read(), r"required_pip_modules\s*=\s*\[[^\]]*[\"']" + module,
                                 plugin)

    def test_fits_without_astropy_says_how_to_install_it(self):
        with mock.patch.dict(sys.modules, {"astropy": None, "astropy.io": None}):
            with self.assertRaisesRegex(ImportError, "enb install fits"):
                enb.datasets.astropy_fits()


if __name__ == "__main__":
    unittest.main()
