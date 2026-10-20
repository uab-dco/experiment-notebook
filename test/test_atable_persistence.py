#!/usr/bin/env python3
"""Tests for the persistence of ATable: new rows are appended to the CSV file when possible,
and the full file is rewritten otherwise. In all cases the results must not depend on the chunk size.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/03/01"

import os
import pickle
import re
import tempfile
import time
import unittest

import numpy as np
import pandas as pd

import enb
import enb.atable as atable
import enb.experiment
import enb.sets
from enb import isets
from enb.compression import LosslessCompressionExperiment
from codec_implementations import trivial_codecs
from test_atable import CustomType, TypesTable


def volatile_column(column):
    return column in ("row_created", "row_updated", "stamp") or "time" in column


class CountingMixin:
    """Count the calls to the persistence-related methods of an ATable instance."""

    def start_counting(self):
        self.counts = dict(write=0, append=0, load=0)
        for key, method_name in (("write", "write_persistence"), ("append", "append_persistence"),
                                 ("load", "load_saved_df")):
            self._wrap(key, method_name)

    def _wrap(self, key, method_name):
        original = getattr(self, method_name)

        def wrapper(*args, **kwargs):
            self.counts[key] += 1
            return original(*args, **kwargs)

        setattr(self, method_name, wrapper)


class BaseTable(atable.ATable, CountingMixin):
    def column_square(self, index, row):
        return index * index

    def column_name(self, index, row):
        return f"name_{index}"

    def column_ratio(self, index, row):
        return index / 8

    def column_stamp(self, index, row):
        # Different every time the row is computed
        return time.time_ns()


class SquareOnlyTable(atable.ATable, CountingMixin):
    """Subset of the columns of BaseTable: stored rows are incomplete for BaseTable."""

    def column_square(self, index, row):
        return index * index


class DeterministicTable(atable.ATable, CountingMixin):
    def column_square(self, index, row):
        return index * index

    def column_name(self, index, row):
        return f"name_{index}"



class Float32Table(DeterministicTable):
    def column_single(self, index, row):
        return np.float32(0.1)


class HookTable(BaseTable):
    """Table that runs hook(number_of_call) right before computing each chunk,
    e.g., to simulate other processes writing to the same file."""
    hook = None
    calls = 0

    def compute_target_rows(self, *args, **kwargs):
        if self.hook is not None:
            self.hook(self.calls)
        self.calls += 1
        return super().compute_target_rows(*args, **kwargs)


def stable_df(df):
    return df[[c for c in df.columns if not volatile_column(c)]].reset_index(drop=True)


def read_persistence(path):
    return pd.read_csv(path)


class TestAppendPersistence(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.csv_path = os.path.join(self.tmp_dir.name, "persistence.csv")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def new_table(self, cls=BaseTable, **kwargs):
        table = cls(index="i", csv_support_path=self.csv_path, **kwargs)
        table.start_counting()
        return table

    def file_bytes(self):
        with open(self.csv_path, "rb") as f:
            return f.read()

    def test_first_write_and_append(self):
        table = self.new_table()
        assert not os.path.exists(self.csv_path)
        df = table.get_df(target_indices=list(range(5)), chunk_size=5)
        assert len(df) == 5
        assert table.counts["write"] == 1 and table.counts["append"] == 0, table.counts
        first_bytes = self.file_bytes()
        assert first_bytes.startswith(b"__atable_index,i,")
        assert first_bytes.endswith(b"\n")
        assert len(read_persistence(self.csv_path)) == 5

        # New rows only: nothing already in the file is touched
        table = self.new_table()
        df = table.get_df(target_indices=list(range(5, 20)), chunk_size=4)
        assert len(df) == 15
        assert table.counts["write"] == 0, table.counts
        assert table.counts["append"] == 4, table.counts
        # One read for the snapshot, and one for the final result
        assert table.counts["load"] == 2, table.counts
        new_bytes = self.file_bytes()
        assert new_bytes.startswith(first_bytes)
        assert new_bytes.count(b"\n") == 21, new_bytes.count(b"\n")
        persisted = read_persistence(self.csv_path)
        assert list(persisted["i"]) == list(range(20))
        assert (persisted["square"] == persisted["i"] ** 2).all()

    def test_appended_rows_format_matches_full_write(self):
        """Appended rows are written as a single full write of the same data would (timestamps aside)."""
        timestamp = re.compile(rb"\d{4}-\d\d-\d\dT[\d:.]+")
        results = []
        for chunk_size in (3, None):
            if os.path.exists(self.csv_path):
                os.remove(self.csv_path)
            table = self.new_table(DeterministicTable)
            table.get_df(target_indices=list(range(12)), chunk_size=chunk_size)
            assert (table.counts["append"] > 0) == (chunk_size is not None)
            results.append(timestamp.sub(b"TS", self.file_bytes()))
        assert results[0] == results[1]

    def test_appended_float32_has_the_precision_of_a_full_write(self):
        """Rows that are appended are written with the dtype of the stored column, as a rewrite would do."""
        table = self.new_table(Float32Table)
        table.get_df(target_indices=list(range(3)))
        table = self.new_table(Float32Table)
        table.get_df(target_indices=list(range(3, 6)))
        assert table.counts["append"] == 1 and table.counts["write"] == 0
        persisted = read_persistence(self.csv_path)
        assert b"0.10000000149011612" in self.file_bytes()
        assert (abs(persisted["single"].iloc[3:] - float(np.float32(0.1))) < 1e-15).all()

    def test_first_chunk_of_existing_complete_rows_does_not_write(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(10)), chunk_size=3)
        content = self.file_bytes()
        table = self.new_table()
        table.get_df(target_indices=list(range(10)), chunk_size=3)
        assert table.counts["write"] == 0 and table.counts["append"] == 0, table.counts
        assert self.file_bytes() == content

    def test_mixed_new_and_existing_rows(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(10)), chunk_size=3)
        before = read_persistence(self.csv_path)
        table = self.new_table()
        df = table.get_df(target_indices=list(range(5, 25)), chunk_size=6)
        assert len(df) == 20
        assert table.counts["write"] == 0, table.counts
        after = read_persistence(self.csv_path)
        assert list(after["i"]) == list(range(25))
        # Old rows are untouched
        assert after.iloc[:10].equals(before)

    def test_update_of_existing_rows_rewrites(self):
        """Filling columns of existing rows is not an append."""
        table = self.new_table(SquareOnlyTable)
        table.get_df(target_indices=list(range(6)), chunk_size=3)
        assert "name" not in read_persistence(self.csv_path).columns

        table = self.new_table()
        df = table.get_df(target_indices=list(range(9)), chunk_size=3)
        assert table.counts["write"] > 0, table.counts
        persisted = read_persistence(self.csv_path)
        assert list(persisted["i"]) == list(range(9))
        assert not persisted.isnull().any().any()
        assert list(persisted["name"]) == [f"name_{i}" for i in range(9)]
        assert len(df) == 9 and not df.isnull().any().any()

    def test_overwrite(self):
        """With overwrite, the whole table is rewritten and no row is lost or duplicated.
        The target rows are recomputed; the other ones are left untouched.
        """
        table = self.new_table()
        table.get_df(target_indices=list(range(8)), chunk_size=3)
        before = read_persistence(self.csv_path).set_index("i").sort_index()
        table = self.new_table()
        df = table.get_df(target_indices=[2, 3, 4, 8, 9], overwrite=True, chunk_size=2)
        assert len(df) == 5
        assert table.counts["write"] > 0 and table.counts["append"] == 0, table.counts
        after = read_persistence(self.csv_path).set_index("i").sort_index()
        assert list(after.index) == list(range(10))
        untouched = [0, 1, 5, 6, 7]
        assert after.loc[untouched].equals(before.loc[untouched])
        assert (after.loc[2:4, "square"] == before.loc[2:4, "square"]).all()
        assert (after["square"] == after.index ** 2).all()

    def test_new_column_added_later(self):
        for chunk_size in (1, 4, None):
            if os.path.exists(self.csv_path):
                os.remove(self.csv_path)
            T = type("T", (BaseTable,), {})
            table = self.new_table(T)
            table.get_df(target_indices=list(range(6)), chunk_size=chunk_size)
            atable.ATable.add_column_function(
                T, lambda self, index, row: 2 * row["square"], atable.ColumnProperties("double"))
            table = self.new_table(T)
            df = table.get_df(target_indices=list(range(10)), chunk_size=chunk_size)
            assert (df["double"] == 2 * df["square"]).all()
            persisted = read_persistence(self.csv_path)
            assert "double" in persisted.columns
            assert not persisted.isnull().any().any()
            assert sorted(persisted["i"]) == list(range(10))
            # Header and rows are consistent: new rows can be appended afterwards
            table = self.new_table(T)
            table.get_df(target_indices=list(range(15)), chunk_size=chunk_size)
            persisted = read_persistence(self.csv_path)
            assert sorted(persisted["i"]) == list(range(15))
            assert not persisted.isnull().any().any()

    def test_removed_column(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(6)), chunk_size=2)

        class Fewer(atable.ATable, CountingMixin):
            def column_square(self, index, row):
                return index * index

        table = self.new_table(Fewer)
        table.get_df(target_indices=list(range(6, 12)), chunk_size=2)
        persisted = read_persistence(self.csv_path)
        assert "name" not in persisted.columns and "ratio" not in persisted.columns, list(persisted.columns)
        assert sorted(persisted["i"]) == list(range(12))
        assert not persisted.isnull().any().any()
        # The file is consistent, so the next run appends
        table = self.new_table(Fewer)
        table.get_df(target_indices=list(range(12, 18)), chunk_size=2)
        assert table.counts["write"] == 0 and table.counts["append"] == 3, table.counts
        assert sorted(read_persistence(self.csv_path)["i"]) == list(range(18))

    def test_ast_and_object_columns(self):
        indices = list("abcdefghij")
        table = TypesTable(csv_support_path=self.csv_path)
        counts = dict(append=0)
        original_append = table.append_persistence

        def counting_append(*args, **kwargs):
            counts["append"] += 1
            return original_append(*args, **kwargs)

        table.append_persistence = counting_append
        table.get_df(target_indices=indices[:4], chunk_size=2)
        table.get_df(target_indices=indices, chunk_size=3)
        assert counts["append"] > 0

        fresh = TypesTable(csv_support_path=self.csv_path)
        df = fresh.get_df(target_indices=indices, chunk_size=3)
        assert len(df) == len(indices)
        assert all(isinstance(v, CustomType) for v in df["custom_type_column"])
        assert list(df["custom_type_column"].apply(lambda v: v.custom_prop)) == [1] * len(indices)
        assert list(df["first_last_dict"]) == [dict(first=c, last=c) for c in df["index"]]
        assert list(df["uppercase"]) == [c.upper() for c in df["index"]]
        assert df["first_last_iterable"].apply(lambda v: isinstance(v, (list, tuple))).all()

    def test_ignored_columns(self):
        class T(BaseTable):
            ignored_columns = ["ratio"]

        table = self.new_table(T)
        table.get_df(target_indices=list(range(5)), chunk_size=2)
        table = self.new_table(T)
        df = table.get_df(target_indices=list(range(3, 12)), chunk_size=2)
        assert table.counts["write"] == 0, table.counts
        persisted = read_persistence(self.csv_path)
        assert sorted(persisted["i"]) == list(range(12))
        assert (persisted["square"] == persisted["i"] ** 2).all()

    def test_empty_target(self):
        table = self.new_table()
        with self.assertRaises(ValueError):
            table.get_df(target_indices=[])
        assert not os.path.exists(self.csv_path)

    def test_chunked_equals_unchunked(self):
        results = {}
        for chunk_size in (1, 3, 7, None):
            if os.path.exists(self.csv_path):
                os.remove(self.csv_path)
            table = self.new_table()
            table.get_df(target_indices=list(range(5)), chunk_size=chunk_size)
            df = table.get_df(target_indices=list(range(3, 20)), chunk_size=chunk_size)
            persisted = read_persistence(self.csv_path)
            results[chunk_size] = (
                stable_df(df).sort_values("i").reset_index(drop=True),
                stable_df(persisted).sort_values("i").reset_index(drop=True))
        reference = results[None]
        for chunk_size, (df, persisted) in results.items():
            pd.testing.assert_frame_equal(df, reference[0])
            pd.testing.assert_frame_equal(persisted, reference[1])

    def test_resume_after_interruption(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(10)), chunk_size=2)
        content = self.file_bytes()

        # Interrupted at a line boundary: rows are missing, nothing is corrupt
        lines = content.split(b"\n")
        with open(self.csv_path, "wb") as f:
            f.write(b"\n".join(lines[:6]) + b"\n")
        table = self.new_table()
        df = table.get_df(target_indices=list(range(12)), chunk_size=3)
        assert len(df) == 12
        persisted = read_persistence(self.csv_path)
        assert sorted(persisted["i"]) == list(range(12))
        assert not persisted.isnull().any().any()

        # Interrupted in the middle of a value: the truncated row is not trusted, but computed again
        with open(self.csv_path, "rb") as f:
            content = f.read()
        last_row_start = content.rstrip(b"\n").rfind(b"\n") + 1
        last_row = content[last_row_start:].decode()
        assert last_row.startswith('"(11,)",11,121,'), last_row
        with open(self.csv_path, "wb") as f:
            f.write(content[:last_row_start] + b'"(11,)",11,12')  # square(11) would be read as 12
        table = self.new_table()
        df = table.get_df(target_indices=list(range(14)), chunk_size=3)
        assert len(df) == 14
        assert table.counts["write"] > 0, table.counts
        assert self.file_bytes().endswith(b"\n")
        persisted = read_persistence(self.csv_path)
        assert persisted["i"].is_unique and sorted(persisted["i"]) == list(range(14))
        assert (persisted["square"] == persisted["i"] ** 2).all(), persisted[["i", "square"]]
        assert not persisted.isnull().any().any()
        assert (df["square"] == df["i"] ** 2).all()

    def test_external_modification_is_detected(self):
        """A snapshot of the file is not used after someone else modifies it."""

        class T(BaseTable):
            @atable.with_persistence_cache
            def two_lookups(self, tweak):
                first = self.load_for_test([0])
                tweak()
                second = self.load_for_test([0])
                return first, second

            def load_for_test(self, locs):
                cache = self._get_persistence_cache(
                    target_locs=[atable.indices_to_internal_loc(i) for i in locs], run_sanity_checks=False)
                return cache.base_df.copy()

        table = self.new_table(T)
        table.get_df(target_indices=list(range(4)))

        def tweak():
            df = read_persistence(self.csv_path)
            df.loc[df["i"] == 0, "name"] = "modified"
            df.to_csv(self.csv_path, index=False)

        first, second = table.two_lookups(tweak)
        assert first.loc["(0,)", "name"] == "name_0"
        assert second.loc["(0,)", "name"] == "modified"

    def test_modification_between_chunks_is_seen(self):
        """Another writer changes the file between two chunks of one get_df: nothing of it is lost."""
        table = self.new_table(BaseTable)
        table.get_df(target_indices=list(range(4)))

        def other_writer(call):
            if call == 1:
                df = read_persistence(self.csv_path)
                df.loc[df["i"] == 0, "name"] = "modified"
                df.to_csv(self.csv_path, index=False)

        table = self.new_table(HookTable)
        table.hook = other_writer
        table.get_df(target_indices=list(range(4, 16)), chunk_size=4)
        persisted = read_persistence(self.csv_path).set_index("i")
        assert persisted.loc[0, "name"] == "modified"
        assert sorted(persisted.index) == list(range(16))
        assert not persisted.isnull().any().any()

    def test_concurrent_writer_does_not_duplicate_rows(self):
        """A second process computes and stores the same rows between our snapshot and our append."""
        table = self.new_table(BaseTable)
        table.get_df(target_indices=list(range(4)))

        def other_writer(call):
            if call == 1:
                other = BaseTable(index="i", csv_support_path=self.csv_path)
                other.get_df(target_indices=list(range(8, 12)), chunk_size=-1)

        table = self.new_table(HookTable)
        table.hook = other_writer
        df = table.get_df(target_indices=list(range(4, 16)), chunk_size=4)
        assert len(df) == 12
        persisted = read_persistence(self.csv_path)
        assert persisted["i"].is_unique, sorted(persisted["i"])
        assert sorted(persisted["i"]) == list(range(16))
        # The file is healthy for later runs
        BaseTable(index="i", csv_support_path=self.csv_path).get_df(target_indices=list(range(20)), chunk_size=5)
        assert sorted(read_persistence(self.csv_path)["i"]) == list(range(20))

    def test_duplicated_rows_in_file_are_repaired(self):
        table = self.new_table(BaseTable)
        table.get_df(target_indices=list(range(6)))
        with open(self.csv_path, "rb") as f:
            lines = f.read().split(b"\n")
        with open(self.csv_path, "wb") as f:
            f.write(b"\n".join(lines + lines[2:4]))  # rows 1 and 2 duplicated
        table = self.new_table(BaseTable)
        df = table.get_df(target_indices=list(range(9)), chunk_size=3)
        assert len(df) == 9
        persisted = read_persistence(self.csv_path)
        assert persisted["i"].is_unique and sorted(persisted["i"]) == list(range(9))

    def test_append_then_rewrite_in_one_call(self):
        """Chunk 0 appends new rows, chunk 1 needs to complete existing rows (full rewrite on a fresh load)."""
        self.new_table(BaseTable).get_df(target_indices=list(range(4)))
        # Make the stored rows incomplete by emptying a cell (same columns, so new rows can still be appended)
        persisted = read_persistence(self.csv_path)
        persisted["name"] = np.nan
        persisted.to_csv(self.csv_path, index=False)
        table = self.new_table(BaseTable)
        table.get_df(target_indices=list(range(10, 14)) + list(range(4)), chunk_size=4)
        assert table.counts["append"] == 1 and table.counts["write"] == 1, table.counts
        persisted = read_persistence(self.csv_path)
        assert persisted["i"].is_unique
        assert sorted(persisted["i"]) == [0, 1, 2, 3, 10, 11, 12, 13]
        assert not persisted.isnull().any().any()

    def test_snapshot_is_never_serialized(self):
        """Tables and their methods are sent to parallel workers: the snapshot must not travel with them."""

        class T(BaseTable):
            @atable.with_persistence_cache
            def snapshot_pickle_size(self):
                cache = self._get_persistence_cache(target_locs=["(0,)"], run_sanity_checks=False)
                assert len(cache.base_df) > 0
                return len(pickle.dumps(atable._persistence_caches)), len(pickle.dumps(cache))

        table = self.new_table(T)
        table.get_df(target_indices=list(range(300)))
        dict_size, cache_size = table.snapshot_pickle_size()
        assert dict_size < 2000 and cache_size < 2000, (dict_size, cache_size)

    def test_cache_not_kept_after_get_df(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(4)), chunk_size=2)
        assert id(table) not in atable._persistence_caches
        assert id(table) not in atable._persistence_cache_depths


class TestSummaryTablePersistence(unittest.TestCase):
    def test_summary_table_chunks(self):
        class Summary(atable.SummaryTable):
            def column_mean_square(self, group_label, row):
                return float(self.label_to_df[group_label]["square"].mean())

        with tempfile.TemporaryDirectory() as tmp_dir:
            base = BaseTable(index="i").get_df(target_indices=list(range(30)))
            results = {}
            for chunk_size in (1, 2, None):
                csv_path = os.path.join(tmp_dir, f"summary_{chunk_size}.csv")
                for df_ in (base[base["i"] < 10], base):
                    summary = Summary(
                        full_df=df_, csv_support_path=csv_path, include_all_group=True,
                        group_by=lambda d: [(f"mod{k}", g) for k, g in d.groupby(d["i"] % 3)])
                    df = summary.get_df(chunk_size=chunk_size)
                persisted = read_persistence(csv_path)
                results[chunk_size] = (stable_df(df).sort_values("group_label").reset_index(drop=True),
                                       stable_df(persisted).sort_values("group_label").reset_index(drop=True))
                assert sorted(persisted["group_label"]) == sorted(["All", "mod0", "mod1", "mod2"])
            for chunk_size in (1, 2):
                pd.testing.assert_frame_equal(results[chunk_size][0], results[None][0])
                pd.testing.assert_frame_equal(results[chunk_size][1], results[None][1])


class SquareTask(enb.experiment.ExperimentTask):
    def __init__(self, k):
        super().__init__(param_dict=dict(k=k))


class SizeExperiment(enb.experiment.Experiment):
    @atable.column_function("scaled_size")
    def set_scaled_size(self, index, row):
        path, task = self.index_to_path_task(index)
        row[_column_name] = os.path.getsize(path) * task.param_dict["k"]


def make_raw_images(dir_path, count):
    random_state = np.random.RandomState(0)
    paths = []
    for i in range(count):
        path = os.path.join(dir_path, f"img{i}-2x{4 + i}x{5 + i}_u8be.raw")
        isets.dump_array_bsq(
            array=random_state.randint(0, 255, size=(5 + i, 4 + i, 2)).astype(">u1"), file_or_path=path)
        paths.append(path)
    return paths


class TestExperimentPersistence(unittest.TestCase):
    def run_experiment(self, make_experiment, paths, chunk_sizes, check):
        original_persistence_dir = enb.config.options.persistence_dir
        try:
            for chunk_size in chunk_sizes:
                with tempfile.TemporaryDirectory() as persistence_dir:
                    enb.config.options.persistence_dir = persistence_dir
                    exp = make_experiment(paths[:3], 1)
                    exp.get_df(chunk_size=chunk_size)
                    updated = read_persistence(exp.csv_support_path).set_index("__atable_index")["row_updated"]

                    exp = make_experiment(paths, 2)
                    df = exp.get_df(chunk_size=chunk_size)
                    persisted = read_persistence(exp.csv_support_path)
                    assert persisted["__atable_index"].is_unique
                    assert len(persisted) == len(df) == 2 * len(paths) or len(persisted) == len(df), \
                        (len(persisted), len(df))
                    # Rows computed in the first run are not recomputed
                    now = persisted.set_index("__atable_index")["row_updated"]
                    assert (now.loc[updated.index] == updated).all()
                    check(df, persisted, paths)

                    # A new run changes nothing
                    before = open(exp.csv_support_path, "rb").read()
                    exp = make_experiment(paths, 2)
                    exp.get_df(chunk_size=chunk_size)
                    assert open(exp.csv_support_path, "rb").read() == before
        finally:
            enb.config.options.persistence_dir = original_persistence_dir

    def test_experiment(self):
        with tempfile.TemporaryDirectory() as data_dir:
            paths = make_raw_images(data_dir, 6)

            def make_experiment(selected_paths, task_count):
                return SizeExperiment(tasks=[SquareTask(k) for k in range(1, task_count + 1)],
                                      dataset_paths=selected_paths)

            def check(df, persisted, all_paths):
                assert len(df) == 2 * len(all_paths)
                assert (df["scaled_size"] == df["size_bytes"] * df["param_dict"].apply(lambda d: d["k"])).all()

            self.run_experiment(make_experiment, paths, (1, 4, None), check)

    def test_lossless_compression_experiment(self):
        with tempfile.TemporaryDirectory() as data_dir:
            paths = make_raw_images(data_dir, 5)

            def make_experiment(selected_paths, codec_count):
                codecs = [trivial_codecs.TrivialLosslessCodec(),
                          trivial_codecs.TrivialCpWrapper()][:codec_count]
                return LosslessCompressionExperiment(codecs=codecs, dataset_paths=selected_paths)

            def check(df, persisted, all_paths):
                assert len(df) == 2 * len(all_paths)
                assert df["lossless_reconstruction"].all()
                assert (df["compressed_size_bytes"] == df["size_bytes"]).all()
                assert not persisted.isnull().any().any()

            self.run_experiment(make_experiment, paths, (1, 3, None), check)


if __name__ == '__main__':
    unittest.main()
