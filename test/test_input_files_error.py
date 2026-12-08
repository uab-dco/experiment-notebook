#!/usr/bin/env python3
"""A missing dataset folder is an error, not a silent fallback to the running script."""
import os
import tempfile
import unittest

import enb


class TestInputFilesError(unittest.TestCase):
    def test_missing_dataset_folder_raises_dataset_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "nothing_here")
            with self.assertRaisesRegex(enb.declarative.DatasetError, "does not exist"):
                enb.atable.get_all_input_files(base_dataset_dir=missing)

    def test_existing_folder_lists_its_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("b.txt", "a.txt"):
                open(os.path.join(tmp, name), "w").close()
            found = enb.atable.get_all_input_files(base_dataset_dir=tmp)
            self.assertEqual(["a.txt", "b.txt"], [os.path.basename(f) for f in found])


if __name__ == '__main__':
    unittest.main()
