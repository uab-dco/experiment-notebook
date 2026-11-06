#!/usr/bin/env python3
"""A broken or section-less enb.ini next to the calling script must never crash `import enb`."""
import os
import subprocess
import sys
import tempfile
import unittest

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = ('import enb\nfrom enb.config import ini\n'
          'print("RESULT", ini.get_key("enb.config.options", "verbose"))\n')


def verbose_with_ini(text):
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "t.py"), "w") as f:
            f.write(SCRIPT)
        with open(os.path.join(d, "enb.ini"), "wb") as f:
            f.write(text)
        env = dict(os.environ, PYTHONPATH=ENB_ROOT)
        result = subprocess.run([sys.executable, "t.py"], cwd=d, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        out = result.stdout + result.stderr
        return result.returncode, [l for l in out.splitlines() if l.startswith("RESULT")][-1:], out


class TestIniRobustness(unittest.TestCase):
    def test_sectionless_ini_is_read_as_options(self):
        code, result, _ = verbose_with_ini(b"verbose=1\n")
        self.assertEqual((code, result), (0, ["RESULT 1"]))

    def test_invalid_inis_are_ignored_atomically(self):
        for text in (b"[enb.config.options]\nverbose=1\nverbose=2\n", b"verbose=1\n[[[\n", bytes(range(128, 256))):
            code, result, out = verbose_with_ini(text)
            self.assertEqual((code, result), (0, ["RESULT 0"]), out)

    def test_valid_ini(self):
        self.assertEqual(verbose_with_ini(b"[enb.config.options]\nverbose = 1\n")[:2], (0, ["RESULT 1"]))


if __name__ == '__main__':
    unittest.main()
