#!/usr/bin/env python3
"""Tests of the path of the files produced by enb.datasets.ReindexedVersion."""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import os
import tempfile
import unittest
from unittest import mock

import numpy as np

import enb


def old_reindex_path(input_path, original_base_dir, version_base_dir, width_bytes):
    """The code that ReindexedVersion.version used to run."""
    reindex_path = input_path.replace(original_base_dir, version_base_dir)
    for tag in enb.datasets.dtype_tags:
        reindex_path = os.path.join(
            os.path.dirname(reindex_path),
            os.path.basename(reindex_path).replace(tag, f"u{8 * width_bytes}be"))
    return reindex_path


@unittest.skipIf(os.name == "nt", "the paths of these tests are made up, in the form of POSIX: /data has a drive on Windows")
class TestReindexPath(unittest.TestCase):
    def table(self, original="/data/orig", version="/data/ver", width_bytes=2):
        tmp = tempfile.mkdtemp()
        # Only the paths are looked at: nothing is written, and /data may not be writable
        with mock.patch("os.makedirs"):
            table = enb.datasets.ReindexedVersion(
                version_base_dir=version, original_base_dir=original, width_bytes=width_bytes,
                csv_support_path=os.path.join(tmp, "persistence_ReindexedVersion.csv"))
        self.addCleanup(lambda: None)
        return table

    def test_cases_that_worked_are_unchanged(self):
        cases = [
            "/data/orig/img-u16be-1x2x3.raw",
            "/data/orig/sub/dir/img-s8le-3x10x20.raw",
            "/data/orig/img_1x2x3_u32le.raw",
            "/data/orig/a/b/c-f32-1x1x1.raw",
            "/data/orig/img-u8be-1x2x3.raw",
            "/data/orig/no_tag_here.raw",
            "/data/orig/img.u16le.raw",
        ]
        for width_bytes in (1, 2, 4):
            table = self.table(width_bytes=width_bytes)
            for path in cases:
                self.assertEqual(table.get_reindex_path(path),
                                 old_reindex_path(path, "/data/orig", "/data/ver", width_bytes), (width_bytes, path))

    def test_only_the_leading_base_dir_is_replaced(self):
        table = self.table()
        path = "/data/orig/sub/data/orig/img-u8be-1x2x3.raw"
        self.assertEqual(table.get_reindex_path(path), "/data/ver/sub/data/orig/img-u16be-1x2x3.raw")
        self.assertNotEqual(old_reindex_path(path, "/data/orig", "/data/ver", 2), table.get_reindex_path(path))

    def test_paths_outside_the_base_dir_keep_their_dir(self):
        """A sibling dir that shares the prefix is not inside the base dir (and the dir is not rewritten), as is
        a path that is written differently (e.g., relative while the base dir is absolute)."""
        table = self.table()
        self.assertEqual(table.get_reindex_path("/data/orig2/img-u8be-1x2x3.raw"), "/data/orig2/img-u16be-1x2x3.raw")
        self.assertEqual(table.get_reindex_path("../orig/img-u8be-1x2x3.raw"), "../orig/img-u16be-1x2x3.raw")

    def test_tags_inside_other_names_are_kept(self):
        table = self.table()
        self.assertEqual(table.get_reindex_path("/data/orig/stuff16-u8be-1x2x3.raw"),
                         "/data/ver/stuff16-u16be-1x2x3.raw")
        self.assertEqual(table.get_reindex_path("/data/orig/buf32x-s8le-1x2x3.raw"),
                         "/data/ver/buf32x-u16be-1x2x3.raw")
        self.assertEqual(table.get_reindex_path("/data/orig/mu8bear_1x2x3_s16le.raw"),
                         "/data/ver/mu8bear_1x2x3_u16be.raw")
        # The directory names are never rewritten
        self.assertEqual(table.get_reindex_path("/data/orig/u8be/img-s16le-1x2x3.raw"),
                         "/data/ver/u8be/img-u16be-1x2x3.raw")

    def test_only_the_first_tag_is_replaced(self):
        table = self.table(width_bytes=4)
        self.assertEqual(table.get_reindex_path("/data/orig/a-s8le-1x2x3_u16be.raw"),
                         "/data/ver/a-u32be-1x2x3_u16be.raw")

    def test_sequential_rewrites_do_not_chain(self):
        # The replacement of a tag must not be processed again as another tag
        table = self.table(width_bytes=1)
        self.assertEqual(table.get_reindex_path("/data/orig/a-u16be-1x2x3.raw"), "/data/ver/a-u8be-1x2x3.raw")
        self.assertEqual(table.get_reindex_path("/data/orig/u16be_f32.raw"), "/data/ver/u8be_f32.raw")


class TestReindexEndToEnd(unittest.TestCase):
    def test_files_land_in_the_version_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = os.path.realpath(tmp)
            original = os.path.join(tmp, "orig")
            paths = [os.path.join(original, "img-u16be-1x4x3.raw"),
                     os.path.join(original, "sub", "other_1x4x3_s16le.raw")]
            for path, dtype in zip(paths, (">u2", "<i2")):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                enb.datasets.dump_array_bsq(np.arange(12, dtype=dtype).reshape(3, 4, 1) * 7, path)
            version_dir = os.path.join(tmp, "ver")
            old_persistence_dir = enb.config.options.persistence_dir
            enb.config.options.persistence_dir = os.path.join(tmp, "persistence")
            self.addCleanup(setattr, enb.config.options, "persistence_dir", old_persistence_dir)
            table = enb.datasets.ReindexedVersion(
                version_base_dir=version_dir, original_base_dir=original, width_bytes=1,
                csv_support_path=os.path.join(tmp, "persistence_ReindexedVersion.csv"))
            # Canonical (relative to the project root) indices, as get_df uses them
            table.get_df(target_indices=[enb.tables.get_canonical_path(p) for p in paths])
            expected = [os.path.join(version_dir, "img-u8be-1x4x3.raw"),
                        os.path.join(version_dir, "sub", "other_1x4x3_u8be.raw")]
            for path in expected:
                self.assertTrue(os.path.isfile(path), path)
                self.assertTrue(os.path.isfile(path + ".meta"), path)
                self.assertEqual(os.path.getsize(path), 12)
            # Nothing is written in the original dir
            self.assertEqual(sorted(os.listdir(original)), ["img-u16be-1x4x3.raw", "sub"])
            self.assertEqual(sorted(os.listdir(os.path.join(original, "sub"))), ["other_1x4x3_s16le.raw"])


if __name__ == '__main__':
    unittest.main()
