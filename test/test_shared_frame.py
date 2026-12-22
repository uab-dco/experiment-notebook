#!/usr/bin/env python3
"""Tests of enb.parallel: sharing a DataFrame with workers through an Arrow file (pool) or the object store (ray)."""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/21"

import os
import pickle
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

import dill
import numpy as np
import pandas as pd

import enb
import enb.parallel
from enb.parallel import SharedFrame, SharedHandle
from enb.parallel._shared_frame import remove_orphaned_files


def mixed_frame():
    return pd.DataFrame({
        "a": [1, 2, 3], "b": [1.5, np.nan, 2.0], "s": ["x", None, "z"], "l": [[1, 2], [3], [4.5]],
        "f32": np.array([1, 2, 3], dtype=np.float32), "u8": np.array([1, 2, 255], dtype=np.uint8),
        "o": [{"k": 1}, (1, 2), {3}], "d": pd.to_datetime(["2020-01-01", "2021-02-03", None]),
        "c": pd.Categorical(["u", "v", "u"]), "n": pd.array([1, None, 3], dtype="Int64"),
        5: [True, False, True], "big": [2 ** 70, 1, 2]},
        index=pd.Index([10, 20, 30], name="idx"))


@enb.parallel.parallel()
def read_in_worker(handle, columns):
    frame = handle.read(columns)
    return frame, os.getpid()


class TestSharedFrame(unittest.TestCase):
    def test_round_trip_all_and_subset(self):
        df = mixed_frame()
        with SharedFrame(df, use_ray=False) as shared:
            pd.testing.assert_frame_equal(df, shared.read(), check_exact=True)
            for columns in (["s", "a", "o"], ["o"], ["l"], [5, "c"], ["n", "d", "big"]):
                got = shared.handle().read(columns)
                pd.testing.assert_frame_equal(df[columns], got, check_exact=True)

    def test_dtypes_index_and_labels_are_preserved(self):
        df = mixed_frame()
        with SharedFrame(df, use_ray=False) as shared:
            got = shared.read()
        self.assertEqual(list(df.dtypes), list(got.dtypes))
        self.assertEqual(list(df.columns), list(got.columns))
        self.assertEqual(df.index.name, got.index.name)
        multi = pd.DataFrame({"x": [1.0, 2.0]}, index=pd.MultiIndex.from_tuples([("a", 1), ("b", 2)], names=["p", "q"]))
        with SharedFrame(multi, use_ray=False) as shared:
            pd.testing.assert_frame_equal(multi, shared.read())
        with SharedFrame(pd.DataFrame(index=[1, 2]), use_ray=False) as shared:
            self.assertEqual(shared.read().shape, (2, 0))

    def test_columns_with_python_objects_fall_back_to_pickle(self):
        df = mixed_frame()
        with SharedFrame(df, use_ray=False) as shared:
            handle = shared.handle()
            self.assertIsNotNone(handle.pickled)
            self.assertIsNone(handle.internal_names[list(df.columns).index("o")])
            self.assertEqual(shared.read(["o"])["o"].tolist(), [{"k": 1}, (1, 2), {3}])

    def test_lists_of_numbers_use_arrays_and_come_back_as_python_lists(self):
        df = pd.DataFrame({"l": [[np.float64(1.5), np.float64(2.5)], [3.0], []], "m": [[1, 2], [3], [4]]})
        with SharedFrame(df, use_ray=False) as shared:
            self.assertEqual(shared.handle().list_columns, ["l", "m"])  # empty lists are fine
            got = shared.read()
        self.assertEqual(got["m"].tolist(), [[1, 2], [3], [4]])
        self.assertEqual(got["l"].tolist(), [[1.5, 2.5], [3.0], []])
        self.assertTrue(all(type(v) is int for v in got["m"][0]))

    def test_unknown_column(self):
        with SharedFrame(mixed_frame(), use_ray=False) as shared:
            with self.assertRaises(KeyError):
                shared.read(["nope"])

    def test_handle_is_small_and_picklable_and_file_is_outside_the_project(self):
        df = pd.DataFrame(np.random.rand(20000, 20), columns=[f"c{i}" for i in range(20)])
        with SharedFrame(df, use_ray=False) as shared:
            handle = shared.handle()
            for dumps, loads in ((pickle.dumps, pickle.loads), (dill.dumps, dill.loads)):
                blob = dumps(handle)
                self.assertLess(len(blob), 4000)
                pd.testing.assert_frame_equal(df[["c3", "c7"]], loads(blob).read(["c3", "c7"]))
            self.assertTrue(handle.path.startswith(tempfile.gettempdir()))
            if os.name != "nt":  # Windows has no permission bits
                self.assertEqual(os.stat(handle.path).st_mode & 0o777, 0o600)

    def test_file_is_deleted_on_close_and_context_exit(self):
        shared = SharedFrame(mixed_frame(), use_ray=False)
        path = shared.handle().path
        self.assertTrue(os.path.exists(path))
        shared.close()
        shared.close()
        self.assertFalse(os.path.exists(path))
        with self.assertRaises(ValueError):
            shared.handle()
        with self.assertRaises(RuntimeError):
            with SharedFrame(mixed_frame(), use_ray=False) as other:
                path = other.handle().path
                raise RuntimeError("fail inside")
        self.assertFalse(os.path.exists(path))

    def test_a_file_that_was_not_written_for_the_handle_is_refused(self):
        with SharedFrame(mixed_frame(), use_ray=False) as shared:
            handle = shared.handle()
            with open(handle.path, "ab") as shared_file:
                shared_file.write(b"x")
            with self.assertRaises(RuntimeError):
                handle.read()
        with SharedFrame(mixed_frame(), use_ray=False) as first, SharedFrame(mixed_frame(), use_ray=False) as second:
            # Another valid file of ours, but with a different token
            handle = SharedHandle(**{**first.handle().__dict__, "path": second.handle().path,
                                     "size": second.handle().size})
            with self.assertRaises(RuntimeError):
                handle.read()

    def test_orphaned_files_of_dead_processes_are_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            dead = subprocess.Popen([sys.executable, "-c", "pass"])
            dead.wait()
            orphan = os.path.join(tmp, f"enb_share_{dead.pid}_x.arrow")
            alive = os.path.join(tmp, f"enb_share_{os.getpid()}_y.arrow")
            other = os.path.join(tmp, "unrelated.arrow")
            for path in (orphan, alive, other):
                open(path, "w").close()
            remove_orphaned_files(tmp)
            self.assertFalse(os.path.exists(orphan))
            self.assertTrue(os.path.exists(alive))
            self.assertTrue(os.path.exists(other))

    def test_workers_of_the_pool_read_only_their_columns(self):
        df = pd.DataFrame(np.random.rand(1000, 30), columns=[f"c{i}" for i in range(30)])
        enb.parallel.init()
        with SharedFrame(df, use_ray=False) as shared:
            futures = [read_in_worker.start(shared.handle(), [f"c{i}", f"c{i + 1}"]) for i in range(8)]
            results = enb.parallel.get(futures)
        for i, (frame, pid) in enumerate(results):
            pd.testing.assert_frame_equal(df[[f"c{i}", f"c{i + 1}"]], frame)
            self.assertNotEqual(pid, os.getpid())
        enb.parallel.shutdown_pool()

    def test_cleanup_on_ctrl_c_and_on_normal_exit(self):
        script = textwrap.dedent('''
            import sys, time
            import pandas as pd
            from enb.parallel import SharedFrame
            with SharedFrame(pd.DataFrame({"a": range(100)}), use_ray=False) as shared:
                sys.stdout.write(shared.handle().path + "\\n"); sys.stdout.flush()
                if sys.argv[1] == "wait":
                    time.sleep(60)
        ''')
        root = os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__)))
        env = dict(os.environ, PYTHONPATH=root)
        done = subprocess.run([sys.executable, "-c", script, "exit"], env=env, capture_output=True, text=True)
        self.assertFalse(os.path.exists(done.stdout.split()[0]), done.stderr)
        if os.name != "nt":  # there is no Ctrl-C to send to another process on Windows
            process = subprocess.Popen([sys.executable, "-c", script, "wait"], env=env, stdout=subprocess.PIPE,
                                       text=True, start_new_session=True,  # (SIGINT is ignored in a job in the background)
                                       preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
            path = process.stdout.readline().strip()
            self.assertTrue(os.path.exists(path))
            os.killpg(process.pid, signal.SIGINT)
            process.wait(timeout=30)
            self.assertFalse(os.path.exists(path))
        # SIGKILL leaves the file, the next SharedFrame removes it
        process = subprocess.Popen([sys.executable, "-c", script, "wait"], env=env, stdout=subprocess.PIPE,
                                   text=True, start_new_session=True)
        path = process.stdout.readline().strip()
        process.kill()
        process.wait()
        self.assertTrue(os.path.exists(path))
        with SharedFrame(pd.DataFrame({"a": [1]}), use_ray=False):
            pass
        self.assertFalse(os.path.exists(path))


try:
    import ray
except ImportError:
    ray = None


@unittest.skipIf(ray is None, "ray is not installed")
class TestSharedFrameRay(unittest.TestCase):
    def test_object_store_handle_read_by_ray_tasks(self):
        import logging
        ray.init(num_cpus=2, include_dashboard=False, logging_level=logging.CRITICAL)
        try:
            @ray.remote
            def read(handle, columns):
                return handle.read(columns)

            df = mixed_frame()
            with SharedFrame(df, use_ray=True) as shared:
                handle = shared.handle()
                self.assertIsNone(handle.path)
                got = ray.get([read.remote(handle, ["s", "a"]), read.remote(handle, None)])
            pd.testing.assert_frame_equal(df[["s", "a"]], got[0], check_exact=True)
            pd.testing.assert_frame_equal(df, got[1], check_exact=True)
        finally:
            ray.shutdown()


if __name__ == '__main__':
    unittest.main()
