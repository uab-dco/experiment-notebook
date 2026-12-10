#!/usr/bin/env python3
"""The hashes listed for the archives of contrib/ are those of the files."""
import os
import runpy
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "contrib")), "no contrib folder")
class TestContribHashes(unittest.TestCase):
    def test_csv_is_up_to_date(self):
        tool = runpy.run_path(os.path.join(ROOT, "tools", "contrib_sha256.py"), run_name="tool")
        with open(tool["CSV_PATH"], encoding="utf-8") as file:
            listed = sorted(file.read().split())
        self.assertEqual(sorted(tool["contrib_csv"]().split()), listed, "run tools/contrib_sha256.py")


if __name__ == "__main__":
    unittest.main()
