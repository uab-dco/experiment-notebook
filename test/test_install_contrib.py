#!/usr/bin/env python3
"""Checks of the download of contrib files by plugins: the hash is looked up by the file name of the URL."""
import os
import tempfile
import unittest

import enb.plugins.installable


class TestContribHashes(unittest.TestCase):
    def test_hash_is_found_by_the_name_in_the_url(self):
        installable = enb.plugins.installable.Installable
        url = "https://github.com/miguelinux314/experiment-notebook/blob/dev/contrib/jpegxl_0.12.0.zip?raw=true"
        expected = installable._expected_contrib_sha256(url, "jpegxl_git.zip")
        self.assertIsNotNone(expected)
        self.assertEqual(64, len(expected))
        self.assertIsNone(installable._expected_contrib_sha256("https://example.org/unknown.zip", "unknown.zip"))

    def test_file_hash(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "x")
            with open(path, "wb") as file:
                file.write(b"abc")
            self.assertEqual("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
                             enb.plugins.installable.Installable._file_sha256(path))

    def test_jpegxl_url_points_to_the_dev_branch_of_the_project(self):
        from enb.plugins.plugin_jpeg_xl.__plugin__ import JPEGXLPlugin as Plugin  # pylint: disable=import-outside-toplevel
        for url, _ in Plugin.contrib_download_url_name:
            self.assertIn("miguelinux314/experiment-notebook/blob/dev/", url)


if __name__ == '__main__':
    unittest.main()
