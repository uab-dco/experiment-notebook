#!/usr/bin/env python3
"""Tests of the Parquet persistence store (enb.tables._storage), independent of Table.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd

import enb


def frame(keys, **columns):
    return pd.DataFrame(columns, index=pd.Index(list(keys), name="k"))


def rows(start, stop, **extra):
    """Frame with rows r<start>..r<stop-1> and columns a (int), b (str)."""
    keys = [f"r{i}" for i in range(start, stop)]
    return frame(keys, a=list(range(start, stop)), b=[f"s{i}" for i in range(start, stop)], **extra)



def is_text_dtype(dtype):
    """Text columns are object columns, or str columns with pandas 3."""
    return pd.api.types.is_object_dtype(dtype) or pd.api.types.is_string_dtype(dtype)


class StoreTestCase(unittest.TestCase):
    block_rows = 4

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.folder = os.path.join(self.tmp, "t.parquet")
        self.store = enb.tables._storage.ParquetStore(self.folder, "k", block_rows=self.block_rows)

    def tearDown(self):
        self.store.release_writer()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def block_files(self):
        return sorted(f for f in os.listdir(self.folder) if f.startswith("block_"))

    def block_sizes(self):
        return [b["rows"] for b in self.store.blocks]


class TestAppend(StoreTestCase):
    def test_block_boundaries(self):
        for count in (1, 3, 4, 5, 8, 9, 13):
            with self.subTest(count=count):
                shutil.rmtree(self.folder, ignore_errors=True)
                store = enb.tables._storage.ParquetStore(self.folder, "k", block_rows=4)
                store.commit(["a", "b"], appends=rows(0, count))
                expected = [4] * (count // 4) + ([count % 4] if count % 4 else [])
                self.assertEqual([b["rows"] for b in store.blocks], expected)
                self.assertEqual(len(self.block_files()), len(expected))
                pd.testing.assert_frame_equal(store.read_all(), rows(0, count).astype({"a": "int64"}))
                store.release_writer()

    def test_append_in_chunks_fills_the_last_block(self):
        for start in range(0, 20, 3):
            self.store.commit(["a", "b"], appends=rows(start, min(start + 3, 20)))
        self.assertEqual(self.block_sizes(), [4, 4, 4, 4, 4])
        pd.testing.assert_frame_equal(self.store.read_all(), rows(0, 20))
        self.assertEqual(len(self.block_files()), 5, "superseded blocks are deleted")

    def test_only_last_block_is_rewritten(self):
        self.store.commit(["a", "b"], appends=rows(0, 10))
        before = [b["file"] for b in self.store.blocks]
        self.store.commit(["a", "b"], appends=rows(10, 11))
        after = [b["file"] for b in self.store.blocks]
        self.assertEqual(before[:2], after[:2])
        self.assertNotEqual(before[2], after[2])
        self.assertEqual(self.block_sizes(), [4, 4, 3])

    def test_empty_table(self):
        self.store.commit(["a", "b"])
        self.assertTrue(self.store.exists())
        df = self.store.read_all()
        self.assertEqual(len(df), 0)
        self.assertEqual(list(df.columns), ["a", "b"])
        self.assertEqual(self.store.row_count, 0)
        self.store.commit(["a", "b"], appends=rows(0, 2))
        self.assertEqual(len(self.store.read_all()), 2)


class TestUpdate(StoreTestCase):
    def test_update_rewrites_only_affected_blocks(self):
        self.store.commit(["a", "b"], appends=rows(0, 12))
        before = [b["file"] for b in self.store.blocks]
        self.store.commit(["a", "b"], updates=frame(["r5", "r6"], a=[500, 600], b=["x", "y"]))
        after = [b["file"] for b in self.store.blocks]
        self.assertEqual(before[0], after[0])
        self.assertEqual(before[2], after[2])
        self.assertNotEqual(before[1], after[1])
        df = self.store.read_all()
        self.assertEqual(list(df["a"][4:8]), [4, 500, 600, 7])
        self.assertEqual(list(df.index), [f"r{i}" for i in range(12)], "row order is kept")

    def test_update_and_append_together(self):
        self.store.commit(["a", "b"], appends=rows(0, 6))
        self.store.commit(["a", "b"], updates=frame(["r5", "r0"], a=[55, 11], b=["u", "v"]), appends=rows(6, 9))
        df = self.store.read_all()
        self.assertEqual(list(df["a"]), [11, 1, 2, 3, 4, 55, 6, 7, 8])
        self.assertEqual(self.block_sizes(), [4, 4, 1])

    def test_read_rows_order_and_missing(self):
        self.store.commit(["a", "b"], appends=rows(0, 20))
        df = self.store.read_rows(["r17", "nope", "r2", "r9", "r3"])
        self.assertEqual(list(df.index), ["r17", "r2", "r9", "r3"])
        self.assertEqual(list(df["a"]), [17, 2, 9, 3])
        self.assertEqual(len(self.store.read_rows(["nope"])), 0)
        self.assertEqual(list(self.store.read_rows(["r1"], columns=["b", "zzz"]).columns), ["b"])

    def test_large_types_avoid_the_2_gib_offset_overflow_when_taking_rows(self):
        # Taking rows of a multi-chunk table with string columns of more than 2 GiB fails with 32-bit offsets
        # ("offset overflow while concatenating arrays"); the rows read are taken from large_string columns.
        import pyarrow as pa
        table = pa.table({"k": ["a", "b"], "s": ["x", "y"], "b": pa.array([b"1", b"2"], type=pa.binary()),
                          "i": [1, 2]})
        large = enb.tables._storage.with_large_types(table)
        self.assertEqual([pa.large_string(), pa.large_string(), pa.large_binary(), pa.int64()],
                         [field.type for field in large.schema])
        self.assertEqual(table.to_pylist(), large.to_pylist())
        self.assertIs(large, enb.tables._storage.with_large_types(large))
        self.store.commit(["a", "b"], appends=rows(0, 12))
        df = self.store.read_rows(["r11", "r0", "r5"])
        self.assertEqual(["s11", "s0", "s5"], list(df["b"]))
        self.assertTrue(is_text_dtype(df["b"].dtype))

    def test_keys_after_reopening(self):
        self.store.commit(["a", "b"], appends=rows(0, 10))
        other = enb.tables._storage.ParquetStore(self.folder, "k")
        self.assertEqual(list(other.read_rows(["r9", "r1"])["a"]), [9, 1])
        self.assertEqual(other.keys(), [f"r{i}" for i in range(10)])


class TestSchemaChange(StoreTestCase):
    def test_new_column_for_some_rows(self):
        self.store.commit(["a", "b"], appends=rows(0, 10))
        self.store.commit(["a", "b", "c"], updates=frame(["r2", "r8"], a=[2, 8], b=["s2", "s8"], c=[1.5, 2.5]))
        df = self.store.read_all()
        self.assertEqual(list(df.columns), ["a", "b", "c"])
        self.assertEqual(df["c"].dtype, np.float64)
        self.assertEqual(df["c"].notna().sum(), 2)
        self.assertEqual(self.store.nulls["c"], 8)

    def test_removed_column(self):
        self.store.commit(["a", "b"], appends=rows(0, 10))
        self.store.commit(["b"], appends=frame(["r10"], b=["z"]))
        df = self.store.read_all()
        self.assertEqual(list(df.columns), ["b"])
        self.assertEqual(len(df), 11)
        self.assertEqual(self.store.row_count, 11)

    def test_reordered_columns(self):
        self.store.commit(["a", "b"], appends=rows(0, 6))
        self.store.commit(["b", "a"])
        self.assertEqual(list(self.store.read_all().columns), ["b", "a"])

    def test_int_gains_nan_and_loses_it(self):
        self.store.commit(["a", "b"], appends=rows(0, 6))
        self.assertEqual(self.store.read_all()["a"].dtype, np.int64)
        self.store.commit(["a", "b"], appends=frame(["n"], a=[np.nan], b=["x"]))
        df = self.store.read_all()
        self.assertEqual(df["a"].dtype, np.float64)
        self.assertEqual(self.store.read_rows(["r1"])["a"].dtype, np.float64, "dtype of the whole table")
        self.assertEqual(self.store.kinds["a"], enb.tables._storage.KIND_INT)
        # The empty cell is filled: integers again, as read_csv would infer
        self.store.commit(["a", "b"], updates=frame(["n"], a=[7], b=["x"]))
        self.assertEqual(self.store.read_all()["a"].dtype, np.int64)

    def test_float_with_ints_and_strings_promotion(self):
        self.store.commit(["a"], appends=frame(["x", "y"], a=[1, 2]))
        self.store.commit(["a"], appends=frame(["z"], a=[2.5]))
        self.assertEqual(self.store.kinds["a"], enb.tables._storage.KIND_FLOAT)
        self.assertEqual(list(self.store.read_all()["a"]), [1.0, 2.0, 2.5])
        self.store.commit(["a"], appends=frame(["w"], a=["text"]))
        self.assertEqual(self.store.kinds["a"], enb.tables._storage.KIND_STRING)
        self.assertEqual(list(self.store.read_all()["a"]), ["1.0", "2.0", "2.5", "text"])

    def test_bool_columns(self):
        self.store.commit(["f"], appends=frame(["x", "y"], f=[True, False]))
        self.assertEqual(self.store.read_all()["f"].dtype, np.bool_)
        self.store.commit(["f"], appends=frame(["z"], f=[None]))
        df = self.store.read_all()
        self.assertEqual(df["f"].dtype, object)
        self.assertTrue(df["f"].iloc[0] is True or df["f"].iloc[0] == True)  # pylint: disable=singleton-comparison
        self.assertTrue(pd.isna(df["f"].iloc[2]))

    def test_all_empty_column_is_float(self):
        self.store.commit(["e", "a"], appends=frame(["x", "y"], e=[None, None], a=[1, 2]))
        self.assertEqual(self.store.read_all()["e"].dtype, np.float64)
        self.store.commit(["e", "a"], updates=frame(["x"], e=["text"], a=[1]))
        df = self.store.read_all()
        self.assertTrue(is_text_dtype(df["e"].dtype), df["e"].dtype)
        self.assertEqual(df["e"].iloc[0], "text")
        self.assertTrue(pd.isna(df["e"].iloc[1]))

    def test_empty_strings_are_empty_cells(self):
        """As in a CSV file, "" cannot be told from an empty cell; ints mixed with "" are ints with empty cells."""
        self.store.commit(["s", "m"], appends=frame(["x", "y", "z"], s=["", "a", "b"], m=["", 1, 2]))
        self.assertEqual(self.store.nulls, {"s": 1, "m": 1})
        self.assertEqual(self.store.kinds, {"s": enb.tables._storage.KIND_STRING, "m": enb.tables._storage.KIND_INT})
        df = self.store.read_all()
        self.assertTrue(pd.isna(df["s"].iloc[0]))
        self.assertEqual(df["m"].dtype, np.float64)

    def test_binary_column_round_trip(self):
        data = [b"\x00\x01abc", b"", b"\xff" * 100]
        self.store.commit(["p"], appends=frame(["x", "y", "z"], p=data), forced_kinds={"p": enb.tables._storage.KIND_BINARY})
        self.store.commit(["p"], appends=frame(["w"], p=[np.nan]), forced_kinds={"p": enb.tables._storage.KIND_BINARY})
        df = self.store.read_all()
        self.assertEqual(list(df["p"][:3]), data)
        self.assertTrue(pd.isna(df["p"].iloc[3]))

    def test_wide_table(self):
        columns = [f"c{i}" for i in range(2000)]
        data = {c: list(range(i, i + 6)) for i, c in enumerate(columns)}
        self.store.commit(columns, appends=frame([f"r{i}" for i in range(6)], **data))
        self.store.commit(columns[:1999] + ["new"], updates=frame(["r1"], **{c: [-1] for c in columns[:1999]},
                                                                  new=[3]))
        df = self.store.read_all()
        self.assertEqual(df.shape, (6, 2000))
        self.assertEqual(df.loc["r1", "c5"], -1)
        self.assertEqual(df.loc["r2", "c5"], 7)
        self.assertEqual(self.store.read_rows(["r3"], ["c1999"]).shape, (1, 0), "c1999 was removed")


class TestAtomicity(StoreTestCase):
    def crash_at(self, stage):
        def hook(name):
            if name == stage:
                raise KeyboardInterrupt(f"simulated crash at {stage}")

        self.store.fault_hook = hook

    def test_crash_before_manifest_swap(self):
        self.store.commit(["a", "b"], appends=rows(0, 6))
        self.crash_at("blocks_written")
        with self.assertRaises(KeyboardInterrupt):
            self.store.commit(["a", "b"], appends=rows(6, 9), updates=frame(["r0"], a=[100], b=["u"]))
        # A fresh reader sees the old state
        other = enb.tables._storage.ParquetStore(self.folder, "k")
        self.assertEqual(other.row_count, 6)
        self.assertEqual(other.read_all()["a"].iloc[0], 0)
        self.assertEqual(self.store.row_count, 6)

    def test_crash_after_blocks_written_leaves_files_that_the_next_writer_removes(self):
        self.addCleanup(setattr, enb.tables._storage, "LEFTOVER_AGE_SECONDS", enb.tables._storage.LEFTOVER_AGE_SECONDS)
        enb.tables._storage.LEFTOVER_AGE_SECONDS = 0
        self.store.commit(["a", "b"], appends=rows(0, 6))
        # Simulate a kill: the new block files stay on disk
        shutil.copy(os.path.join(self.folder, self.block_files()[0]),
                    os.path.join(self.folder, "block_orphan.parquet"))
        open(os.path.join(self.folder, "something.tmp"), "w").close()
        open(os.path.join(self.folder, "_manifest.json.abc.tmp"), "w").close()
        self.store.release_writer()
        new_store = enb.tables._storage.ParquetStore(self.folder, "k", block_rows=4)
        self.assertEqual(new_store.read_all().shape, (6, 2))
        self.assertIn("block_orphan.parquet", os.listdir(self.folder), "readers do not delete anything")
        new_store.commit(["a", "b"], appends=rows(6, 7))
        files = os.listdir(self.folder)
        self.assertNotIn("block_orphan.parquet", files)
        self.assertNotIn("something.tmp", files)
        self.assertNotIn("_manifest.json.abc.tmp", files)
        self.assertEqual(len(self.block_files()), 2)
        new_store.release_writer()

    def test_recent_unlisted_files_are_kept(self):
        """A block that sync brought before its manifest must survive a writer."""
        self.store.commit(["a", "b"], appends=rows(0, 6))
        arriving = os.path.join(self.folder, "block_arriving.parquet")
        shutil.copy(os.path.join(self.folder, self.block_files()[0]), arriving)
        os.utime(arriving, (0, 0))  # an old modification time, as kept by a sync tool
        self.store.release_writer()
        new_store = enb.tables._storage.ParquetStore(self.folder, "k", block_rows=4)
        new_store.commit(["a", "b"], appends=rows(6, 7))
        self.assertTrue(os.path.exists(arriving))
        self.assertEqual(new_store.row_count, 7)
        new_store.release_writer()

    def test_crash_between_manifest_swap_and_cleanup(self):
        self.addCleanup(setattr, enb.tables._storage, "LEFTOVER_AGE_SECONDS", enb.tables._storage.LEFTOVER_AGE_SECONDS)
        enb.tables._storage.LEFTOVER_AGE_SECONDS = 0
        self.store.commit(["a", "b"], appends=rows(0, 6))
        self.crash_at("manifest_swapped")
        with self.assertRaises(KeyboardInterrupt):
            self.store.commit(["a", "b"], appends=rows(6, 9))
        self.store.release_writer()
        # The new state is visible; the superseded block is still there until the next writer
        other = enb.tables._storage.ParquetStore(self.folder, "k", block_rows=4)
        self.assertEqual(other.row_count, 9)
        self.assertEqual(list(other.read_all()["a"]), list(range(9)))
        self.assertGreater(len(self.block_files()), len(other.blocks))
        other.commit(["a", "b"], appends=rows(9, 10))
        self.assertEqual(len(self.block_files()), len(other.blocks))
        other.release_writer()

    def test_failed_commit_leaves_no_files(self):
        self.store.commit(["a", "b"], appends=rows(0, 6))
        files = set(os.listdir(self.folder))
        self.crash_at("blocks_written")
        with self.assertRaises(KeyboardInterrupt):
            self.store.commit(["a", "b"], appends=rows(6, 9))
        self.assertEqual(set(os.listdir(self.folder)) - {enb.tables._storage.LOCK_NAME}, files - {enb.tables._storage.LOCK_NAME})

    def test_manifest_lists_live_blocks_only(self):
        self.store.commit(["a", "b"], appends=rows(0, 9))
        with open(os.path.join(self.folder, enb.tables._storage.MANIFEST_NAME)) as manifest_file:
            manifest = json.load(manifest_file)
        self.assertEqual(sorted(b["file"] for b in manifest["blocks"]), self.block_files())
        self.assertEqual(manifest["columns"], ["a", "b"])
        self.assertEqual(manifest["version"], 1)
        self.store.commit(["a", "b"], appends=rows(9, 10))
        self.assertEqual(self.store.version, 2)


class TestSync(StoreTestCase):
    def test_sync_flushes_pending_files_only(self):
        self.store.commit(["a", "b"], appends=rows(0, 6))
        self.assertTrue(self.store._unsynced)  # pylint: disable=protected-access
        self.store.sync()
        self.assertFalse(self.store._unsynced)  # pylint: disable=protected-access
        self.store.sync()   # nothing to do

    def test_strict_mode_syncs_every_checkpoint(self):
        enb.tables._storage.FSYNC = True
        try:
            self.store.commit(["a", "b"], appends=rows(0, 6))
            self.assertFalse(self.store._unsynced)  # pylint: disable=protected-access
        finally:
            enb.tables._storage.FSYNC = False

    def test_superseded_files_are_not_synced(self):
        self.store.commit(["a", "b"], appends=rows(0, 6))
        self.store.commit(["a", "b"], appends=rows(6, 7))
        self.assertLessEqual(len(self.store._unsynced), len(self.block_files()) + 1)  # pylint: disable=protected-access
        self.store.sync()


class TestBlockCache(StoreTestCase):
    def test_blocks_are_decoded_once(self):
        self.store.commit(["a", "b"], appends=rows(0, 12))
        other = enb.tables._storage.ParquetStore(self.folder, "k")
        reads = []
        original = enb.tables._storage.pq.read_table

        def counting(path, *args, **kwargs):
            if kwargs.get("columns") is None:
                reads.append(path)
            return original(path, *args, **kwargs)

        enb.tables._storage.pq.read_table = counting
        try:
            for _ in range(5):
                self.assertEqual(list(other.read_rows(["r5", "r6"])["a"]), [5, 6])
        finally:
            enb.tables._storage.pq.read_table = original
        self.assertEqual(len(reads), 1)


class TestLock(StoreTestCase):
    def test_lock_file_holds_pid_and_host(self):
        self.store.commit(["a"], appends=frame(["x"], a=[1]))
        with open(os.path.join(self.folder, enb.tables._storage.LOCK_NAME)) as lock_file:
            info = json.load(lock_file)
        self.assertEqual(info["pid"], os.getpid())
        self.assertEqual(info["hostname"], socket.gethostname())
        self.store.release_writer()
        self.assertFalse(os.path.exists(os.path.join(self.folder, enb.tables._storage.LOCK_NAME)))

    def test_second_live_writer_is_refused(self):
        self.store.commit(["a"], appends=frame(["x"], a=[1]))
        code = ("import sys, pandas as pd\nimport enb.tables._storage as ps\n"
                f"s = ps.ParquetStore({self.folder!r}, 'k')\n"
                "try:\n"
                "    s.commit(['a'], appends=pd.DataFrame({'a': [2]}, index=pd.Index(['y'], name='k')))\n"
                "except ps.StoreLockedError as ex:\n"
                "    sys.stdout.write(f'LOCKED {ex}')\n"  # not print: enb wraps what it prints
                "    sys.exit(3)\n")
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=False)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("Only one writer", result.stdout)
        self.assertEqual(self.store.row_count, 1)

    def test_stale_lock_of_dead_process_is_ignored(self):
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        os.makedirs(self.folder)
        with open(os.path.join(self.folder, enb.tables._storage.LOCK_NAME), "w") as lock_file:
            json.dump(dict(pid=process.pid, hostname=socket.gethostname()), lock_file)
        self.store.commit(["a"], appends=frame(["x"], a=[1]))
        self.assertEqual(self.store.row_count, 1)

    def test_lock_of_other_host_or_garbage_is_ignored(self):
        os.makedirs(self.folder)
        lock_path = os.path.join(self.folder, enb.tables._storage.LOCK_NAME)
        with open(lock_path, "w") as lock_file:
            json.dump(dict(pid=os.getppid(), hostname="some-other-host"), lock_file)
        self.store.commit(["a"], appends=frame(["x"], a=[1]))
        self.store.release_writer()
        with open(lock_path, "w") as lock_file:
            lock_file.write("garbage")
        self.store.commit(["a"], appends=frame(["y"], a=[1]))
        self.assertEqual(self.store.row_count, 2)


class TestBlockSize(StoreTestCase):
    block_rows = 2 ** 15

    def test_wide_rows_lower_the_block_rows(self):
        rng = np.random.default_rng(0)
        big = ["".join(map(chr, rng.integers(48, 120, size=200_000))) for _ in range(100)]
        for start in range(0, 100, 4):
            self.store.commit(["v"], appends=frame([f"r{i}" for i in range(start, start + 4)],
                                                   v=big[start:start + 4]))
        sizes = [b["bytes"] for b in self.store.blocks]
        self.assertLessEqual(max(sizes), 1.3 * enb.tables._storage.MAX_BLOCK_BYTES)
        self.assertGreater(len(sizes), 3)
        self.assertLess(max(b["rows"] for b in self.store.blocks), self.block_rows)
        self.assertEqual(list(self.store.read_all()["v"]), big)

    @staticmethod
    def text(rng, size):
        return "".join(map(chr, rng.integers(48, 120, size=size)))

    def test_one_large_row_does_not_split_the_rows_after_it(self):
        rng = np.random.default_rng(0)
        values = [self.text(rng, 8_000_000)] + [self.text(rng, 100) for _ in range(2000)]
        self.store.commit(["v"], appends=frame(["big"], v=values[:1]))
        self.store.commit(["v"], appends=frame([f"r{i}" for i in range(2000)], v=values[1:]))
        self.assertEqual([1, 2000], [b["rows"] for b in self.store.blocks])
        self.assertEqual(list(self.store.read_all()["v"]), values)

    def test_small_blocks_are_joined(self):
        rng = np.random.default_rng(0)
        keys = [f"r{i}" for i in range(300)]
        values = [self.text(rng, 2000) for _ in keys]
        numbers = list(range(300))
        # One block per row, as written while the rows of a block were limited to 1
        narrow = enb.tables._storage.ParquetStore(self.folder, "k", block_rows=1)
        narrow.commit(["v", "n"], appends=frame(keys, v=values, n=numbers))
        narrow.release_writer()
        self.assertEqual(300, len(narrow.blocks))
        kinds = narrow.kinds

        store = enb.tables._storage.ParquetStore(self.folder, "k")
        store.compact()
        self.assertEqual(1, len(store.blocks))
        self.assertEqual(kinds, store.kinds)
        self.assertEqual(keys, list(store.keys()))
        self.assertEqual(values, list(store.read_all()["v"]))
        self.assertEqual(numbers, list(store.read_all()["n"]))
        self.assertEqual([values[123]], list(store.read_rows(["r123"])["v"]))
        self.assertEqual(1, len([f for f in os.listdir(self.folder) if f.endswith(".parquet")]))


class TestCsvImportAndExport(StoreTestCase):
    def write_csv(self, text):
        path = os.path.join(self.tmp, "old.csv")
        with open(path, "w") as csv_file:
            csv_file.write(text)
        return path

    def check_import(self, path, chunk_rows=3):
        self.store.import_csv(path, chunk_rows=chunk_rows)
        expected = pd.read_csv(path, low_memory=False).set_index("k")
        got = self.store.read_all()
        pd.testing.assert_frame_equal(got, expected, check_exact=True)
        return got

    def test_dtypes_equal_read_csv(self):
        n = 20
        lines = ["k,i,i32,ibig,nan_late_int,nan_late_float,flt,b,bnan,empty,txt,mixed,numtext,intnan_floatlike"]
        for r in range(n):
            lines.append(",".join([
                f"r{r}", str(r), str(-r), str(2 ** 40 + r),
                "" if r >= 15 else str(r),                         # int that gains NaN late
                "" if r == 17 else f"{r}.5",
                f"{r / 7!r}",
                "True" if r % 2 else "False",
                "" if r == 3 else ("True" if r % 2 else "False"),   # bool with NaN
                "",                                                # empty column
                f"t{r}" if r != 4 else "",
                str(r) if r < 18 else "abc",                       # numbers that turn into text late
                "007" if r == 2 else str(r),                       # numeric text: ints
                "" if r % 5 == 0 else f"{r}.0",                    # floats with NaN, written as x.0
            ]))
        path = self.write_csv("\n".join(lines) + "\n")
        got = self.check_import(path, chunk_rows=3)
        self.assertEqual(got["i"].dtype, np.int64)
        self.assertEqual(got["ibig"].dtype, np.int64)
        self.assertEqual(got["nan_late_int"].dtype, np.float64)
        self.assertTrue(is_text_dtype(got["mixed"].dtype), got["mixed"].dtype)
        self.assertEqual(self.store.kinds["nan_late_int"], enb.tables._storage.KIND_INT)
        self.assertEqual(self.store.kinds["intnan_floatlike"], enb.tables._storage.KIND_FLOAT)
        self.assertEqual(self.store.kinds["empty"], enb.tables._storage.KIND_NULL)
        self.assertEqual(got["mixed"].iloc[0], "0")

    def test_duplicated_keys_keep_the_last(self):
        path = self.write_csv("k,a\nx,1\ny,2\nx,3\nz,4\ny,5\n")
        self.store.import_csv(path, chunk_rows=2)
        got = self.store.read_all()
        self.assertEqual(dict(got["a"]), {"x": 3, "z": 4, "y": 5})
        self.assertEqual(len(got), 3)

    def test_empty_csv_with_header_only(self):
        path = self.write_csv("k,a,b\n")
        self.store.import_csv(path)
        self.assertEqual(self.store.row_count, 0)
        self.assertEqual(list(self.store.read_all().columns), ["a", "b"])

    def test_key_normalizer(self):
        path = self.write_csv("k,a\n\"(np.int64(3),)\",1\n\"(4,)\",2\n")
        self.store.import_csv(path, key_normalizer=lambda keys: keys.map(lambda k: k.replace("np.int64(3)", "3")))
        self.assertEqual(self.store.keys(), ["(3,)", "(4,)"])

    def test_import_does_not_touch_the_csv_and_is_not_exported_again(self):
        path = self.write_csv("k,a\nx,1.0\n")
        mtime = os.stat(path).st_mtime_ns
        self.store.import_csv(path)
        self.assertEqual(self.store.csv_export_version, self.store.version)
        self.assertEqual(os.stat(path).st_mtime_ns, mtime)

    def test_export_format_is_to_csv_of_the_table(self):
        self.store.commit(["i", "f", "s", "b", "n"], appends=frame(
            ["x", "y", "z"], i=[1, 2, 3], f=[0.1, 1 / 3, 1e-9], s=["a,b", 'q"uote', ""],
            b=[True, False, True], n=[1, None, 3]))
        out = os.path.join(self.tmp, "out.csv")
        self.store.export_csv(out)
        reference = pd.DataFrame(
            {"i": [1, 2, 3], "f": [0.1, 1 / 3, 1e-9], "s": ["a,b", 'q"uote', np.nan],
             "b": [True, False, True], "n": [1.0, np.nan, 3.0]}, index=pd.Index(["x", "y", "z"], name="k"))
        reference_path = os.path.join(self.tmp, "ref.csv")
        reference.to_csv(reference_path, index=True)
        with open(out, "rb") as a, open(reference_path, "rb") as b:
            self.assertEqual(a.read(), b.read())
        self.assertEqual(self.store.csv_export_version, self.store.version)

    def test_export_multiple_blocks_and_empty(self):
        self.store.commit(["a", "b"], appends=rows(0, 11))
        out = os.path.join(self.tmp, "out.csv")
        self.store.export_csv(out)
        pd.testing.assert_frame_equal(pd.read_csv(out, index_col="k"), rows(0, 11))
        with open(out) as csv_file:
            self.assertEqual(csv_file.read().count("\n"), 12, "one header only")
        empty = enb.tables._storage.ParquetStore(os.path.join(self.tmp, "e.parquet"), "k")
        empty.commit(["a"])
        empty.export_csv(os.path.join(self.tmp, "e.csv"))
        with open(os.path.join(self.tmp, "e.csv")) as csv_file:
            self.assertEqual(csv_file.read().strip(), "k,a")
        empty.release_writer()


if __name__ == "__main__":
    unittest.main()
