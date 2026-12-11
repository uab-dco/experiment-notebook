#!/usr/bin/env python3
"""Tests for the persistence of Table in its Parquet store: every chunk is one atomic checkpoint
(new rows are appended, updated rows are replaced), the CSV file is only an export, and in all cases the
results must not depend on the chunk size.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/03/01"

import os
import pickle
import re
import shutil
import tempfile
import time
import unittest

import numpy as np
import pandas as pd

import enb
from enb.compression import LosslessCompressionExperiment
from codec_implementations import trivial_codecs
from test_atable import CustomType, TypesTable


def volatile_column(column):
    return column in ("row_created", "row_updated", "stamp") or "time" in column


class CountingMixin:
    """Count the calls to the persistence-related methods of a Table instance."""

    def start_counting(self):
        self.counts = dict(checkpoint=0, load=0, export=0)
        for key, method_name in (("checkpoint", "_checkpoint"), ("load", "_load_rows"),
                                 ("export", "export_csv")):
            self._wrap(key, method_name)

    def _wrap(self, key, method_name):
        original = getattr(self, method_name)

        def wrapper(*args, **kwargs):
            self.counts[key] += 1
            return original(*args, **kwargs)

        setattr(self, method_name, wrapper)


class BaseTable(enb.Table, CountingMixin):
    def column_square(self, index, row):
        return index * index

    def column_name(self, index, row):
        return f"name_{index}"

    def column_ratio(self, index, row):
        return index / 8

    def column_stamp(self, index, row):
        # Different every time the row is computed
        return time.time_ns()


class SquareOnlyTable(enb.Table, CountingMixin):
    """Subset of the columns of BaseTable: stored rows are incomplete for BaseTable."""

    def column_square(self, index, row):
        return index * index


class DeterministicTable(enb.Table, CountingMixin):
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


def persistence_store(csv_path):
    return enb.tables._storage.ParquetStore(enb.tables.persistence_folder_of(csv_path), "__atable_index")


def read_persistence(csv_path):
    """The stored table (not the CSV export), with the private index as a column."""
    return persistence_store(csv_path).read_all().reset_index()


class TestPersistenceStore(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.csv_path = os.path.join(self.tmp_dir.name, "persistence_Table.csv")
        self.folder = os.path.join(self.tmp_dir.name, "Table.parquet")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def new_table(self, cls=BaseTable, **kwargs):
        table = cls(index="i", csv_support_path=self.csv_path, **kwargs)
        table.start_counting()
        return table

    def reset(self):
        """Forget everything stored (the folder and the CSV)."""
        shutil.rmtree(self.folder, ignore_errors=True)
        if os.path.exists(self.csv_path):
            os.remove(self.csv_path)

    def csv_bytes(self):
        with open(self.csv_path, "rb") as f:
            return f.read()

    def test_folder_name(self):
        assert enb.tables.persistence_folder_of("/a/b/persistence_Table.csv") == "/a/b/Table.parquet"
        assert enb.tables.persistence_folder_of("/a/b/other.csv") == "/a/b/other.parquet"
        assert enb.tables.persistence_folder_of("/a/b/noext") == "/a/b/noext.parquet"
        assert enb.tables.persistence_folder_of(None) is None
        assert enb.tables.persistence_folder_of("") is None
        assert enb.tables.persistence_folder_of(os.devnull) is None

    def test_no_persistence_without_csv_path(self):
        table = BaseTable(index="i")
        df = table.get_df(target_indices=list(range(4)))
        assert len(df) == 4
        assert os.listdir(self.tmp_dir.name) == []

    def test_first_write_and_append(self):
        table = self.new_table()
        assert not os.path.exists(self.folder) and not os.path.exists(self.csv_path)
        df = table.get_df(target_indices=list(range(5)), chunk_size=5)
        assert len(df) == 5
        self.new_table().export_csv()
        assert table.counts["checkpoint"] == 1 and table.counts["export"] == 0, table.counts
        assert os.path.isdir(self.folder)
        first_bytes = self.csv_bytes()
        assert first_bytes.startswith(b"__atable_index,i,")
        assert first_bytes.endswith(b"\n")
        assert len(read_persistence(self.csv_path)) == 5
        assert len(pd.read_csv(self.csv_path)) == 5

        # New rows only: nothing already stored is touched
        before_blocks = persistence_store(self.csv_path).blocks
        table = self.new_table()
        df = table.get_df(target_indices=list(range(5, 20)), chunk_size=4)
        assert len(df) == 15
        assert table.counts["checkpoint"] == 4, table.counts
        # The CSV is not exported per chunk
        assert table.counts["export"] == 0, table.counts
        persisted = read_persistence(self.csv_path)
        assert list(persisted["i"]) == list(range(20))
        assert (persisted["square"] == persisted["i"] ** 2).all()
        self.new_table().export_csv()
        new_bytes = self.csv_bytes()
        assert new_bytes.startswith(first_bytes.split(b"\n")[0])
        assert new_bytes.count(b"\n") == 21, new_bytes.count(b"\n")
        assert persistence_store(self.csv_path).blocks[0]["file"] != before_blocks[0]["file"]

    def test_fill_stores_without_loading_the_table(self):
        """fill() computes and stores the same rows as get_df(), but does not load the complete table at the end."""
        table = self.new_table()
        assert table.fill(target_indices=list(range(10)), chunk_size=2) is None
        assert table.counts["checkpoint"] == 5 and table.counts["load"] == 5, table.counts
        stored = read_persistence(self.csv_path)
        assert list(stored["i"]) == list(range(10))
        assert (stored["square"] == stored["i"] ** 2).all()
        # Nothing left to compute: no checkpoints, and still no final load
        table = self.new_table()
        table.fill(target_indices=list(range(10)), chunk_size=2)
        assert table.counts["checkpoint"] == 0 and table.counts["load"] == 0, table.counts
        # overwrite recomputes the rows
        table = self.new_table()
        table.fill(target_indices=list(range(10)), chunk_size=2, overwrite=True)
        assert table.counts["checkpoint"] == 5, table.counts
        # get_df does the same plus the load of the complete table
        self.reset()
        table = self.new_table()
        df = table.get_df(target_indices=list(range(10)), chunk_size=2)
        assert table.counts["checkpoint"] == 5 and table.counts["load"] == 6, table.counts
        assert len(df) == 10

    def test_csv_is_only_written_on_demand(self):
        """get_df never writes the CSV; export_csv() does, and only if the stored table changed since the
        last export."""
        table = self.new_table()
        table.get_df(target_indices=list(range(10)), chunk_size=2)
        assert table.counts["checkpoint"] == 5 and table.counts["export"] == 0
        assert not os.path.exists(self.csv_path)
        table = self.new_table()
        assert table.export_csv() and len(pd.read_csv(self.csv_path)) == 10
        assert self.csv_bytes().startswith(b"__atable_index,i,")
        # Up to date: not exported again, unless forced
        assert not table.export_csv() and table.export_csv(force=True)
        # The store changes, the CSV does not until it is exported again
        self.new_table().get_df(target_indices=list(range(12)))
        assert len(pd.read_csv(self.csv_path)) == 10
        assert self.new_table().export_csv() and len(pd.read_csv(self.csv_path)) == 12
        # A deleted CSV is exported again
        os.remove(self.csv_path)
        assert self.new_table().export_csv() and len(pd.read_csv(self.csv_path)) == 12

    def test_export_is_what_the_previous_implementation_wrote(self):
        """The previous implementation wrote DataFrame.to_csv(index=True) of the whole table: same bytes now,
        for tables with scalar columns of every kind and with empty cells."""
        class Kinds(enb.Table):
            def column_i(self, index, row):
                return index

            def column_f(self, index, row):
                return index / 7

            def column_s(self, index, row):
                return f"s,{index}\"" if index % 2 else f"s{index}"

            def column_b(self, index, row):
                return index % 2 == 0

            def column_gap(self, index, row):
                return np.nan if index % 3 == 0 else index * 10

        table = Kinds(index="idx", csv_support_path=self.csv_path)
        table.get_df(target_indices=list(range(25)), chunk_size=4)
        expected = table._load_rows(target_locs=None).to_csv(index=True)  # indexed by the stored key
        table.export_csv()
        with open(self.csv_path, "rb") as f:
            assert f.read() == expected.encode()
        assert expected.startswith("__atable_index,idx,i,f,s,b,gap,row_created,row_updated\n")
        assert ",\"s,1\"\"\"," in expected

    def test_appended_rows_format_matches_full_write(self):
        """The exported CSV does not depend on the chunk size (timestamps aside)."""
        timestamp = re.compile(rb"\d{4}-\d\d-\d\dT[\d:.]+")
        results = []
        for chunk_size in (3, None):
            self.reset()
            table = self.new_table(DeterministicTable)
            table.get_df(target_indices=list(range(12)), chunk_size=chunk_size)
            assert (table.counts["checkpoint"] > 1) == (chunk_size is not None)
            table.export_csv()
            results.append(timestamp.sub(b"TS", self.csv_bytes()))
        assert results[0] == results[1]

    def test_float32_is_stored_as_its_decimal_text(self):
        """float32 cells are stored as the float64 of their text (0.1), whatever the chunking or the run."""
        table = self.new_table(Float32Table)
        table.get_df(target_indices=list(range(3)))
        table = self.new_table(Float32Table)
        table.get_df(target_indices=list(range(3, 6)))
        persisted = read_persistence(self.csv_path)
        assert (persisted["single"] == 0.1).all(), persisted["single"]
        table.export_csv()
        assert b",0.1\n" in self.csv_bytes() or b",0.1," in self.csv_bytes()

    def test_first_chunk_of_existing_complete_rows_does_not_write(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(10)), chunk_size=3)
        table.export_csv()
        content = self.csv_bytes()
        version = persistence_store(self.csv_path).version
        table = self.new_table()
        table.get_df(target_indices=list(range(10)), chunk_size=3)
        assert table.counts["checkpoint"] == 0 and table.counts["export"] == 0, table.counts
        assert persistence_store(self.csv_path).version == version
        assert self.csv_bytes() == content

    def test_complete_table_is_not_visited_chunk_by_chunk(self):
        """If everything is stored and complete, no chunk is processed (only one read of the result)."""
        table = self.new_table()
        table.get_df(target_indices=list(range(40)), chunk_size=4)
        table = self.new_table()
        df = table.get_df(target_indices=list(range(40)), chunk_size=4)
        assert len(df) == 40 and table.counts["checkpoint"] == 0
        assert table.counts["load"] == 1, table.counts
        # Incomplete tables still use the chunks
        T = type("T", (BaseTable,), {})
        enb.Table.add_column_function(
            T, lambda self, index, row: 2 * row["square"], enb.tables.ColumnProperties("double"))
        table = self.new_table(T)
        table.get_df(target_indices=list(range(40)), chunk_size=10)
        assert table.counts["checkpoint"] == 4 and table.counts["load"] == 5, table.counts

    def test_overwrite_recomputes_a_complete_table(self):
        """The complete-table shortcut must not skip rows when overwrite is set."""
        table = self.new_table()
        table.get_df(target_indices=list(range(12)), chunk_size=4)
        before = read_persistence(self.csv_path).set_index("i")["stamp"]
        table = self.new_table()
        df = table.get_df(target_indices=list(range(12)), chunk_size=5, overwrite=True)
        assert table.counts["checkpoint"] == 3, table.counts
        after = read_persistence(self.csv_path).set_index("i")["stamp"]
        assert (after.loc[before.index] != before).all() and len(df) == 12

    def test_adaptive_chunks_are_one_checkpoint_each(self):
        """Without chunk_size (adaptive chunks of variable size) every chunk is one checkpoint, whatever its size."""
        original = enb.tables.table.options.chunk_size
        try:
            enb.tables.table.options.chunk_size = None
            table = self.new_table()
            df = table.get_df(target_indices=list(range(200)))
            assert len(df) == 200 and 1 <= table.counts["checkpoint"] <= 200
            persisted = read_persistence(self.csv_path)
            assert sorted(persisted["i"]) == list(range(200))
            assert persistence_store(self.csv_path).version == table.counts["checkpoint"]
        finally:
            enb.tables.table.options.chunk_size = original

    def test_mixed_new_and_existing_rows(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(10)), chunk_size=3)
        before = read_persistence(self.csv_path)
        table = self.new_table()
        df = table.get_df(target_indices=list(range(5, 25)), chunk_size=6)
        assert len(df) == 20
        after = read_persistence(self.csv_path)
        assert list(after["i"]) == list(range(25))
        # Old rows are untouched
        assert after.iloc[:10].equals(before)

    def test_update_of_existing_rows(self):
        """Filling columns of existing rows replaces them."""
        table = self.new_table(SquareOnlyTable)
        table.get_df(target_indices=list(range(6)), chunk_size=3)
        assert "name" not in read_persistence(self.csv_path).columns

        table = self.new_table()
        df = table.get_df(target_indices=list(range(9)), chunk_size=3)
        assert table.counts["checkpoint"] == 3, table.counts
        persisted = read_persistence(self.csv_path)
        assert list(persisted["i"]) == list(range(9))
        assert not persisted.isnull().any().any()
        assert list(persisted["name"]) == [f"name_{i}" for i in range(9)]
        assert len(df) == 9 and not df.isnull().any().any()

    def test_overwrite(self):
        """With overwrite, the target rows are recomputed, no row is lost or duplicated, and the other ones
        are left untouched.
        """
        table = self.new_table()
        table.get_df(target_indices=list(range(8)), chunk_size=3)
        before = read_persistence(self.csv_path).set_index("i").sort_index()
        table = self.new_table()
        df = table.get_df(target_indices=[2, 3, 4, 8, 9], overwrite=True, chunk_size=2)
        assert len(df) == 5
        assert table.counts["checkpoint"] == 3, table.counts
        after = read_persistence(self.csv_path).set_index("i").sort_index()
        assert list(after.index) == list(range(10))
        untouched = [0, 1, 5, 6, 7]
        assert after.loc[untouched].equals(before.loc[untouched])
        assert (after.loc[2:4, "square"] == before.loc[2:4, "square"]).all()
        assert (after["square"] == after.index ** 2).all()
        assert (after.loc[2:4, "stamp"] != before.loc[2:4, "stamp"]).all(), "recomputed"

    def test_new_column_added_later(self):
        for chunk_size in (1, 4, None):
            self.reset()
            T = type("T", (BaseTable,), {})
            table = self.new_table(T)
            table.get_df(target_indices=list(range(6)), chunk_size=chunk_size)
            enb.Table.add_column_function(
                T, lambda self, index, row: 2 * row["square"], enb.tables.ColumnProperties("double"))
            table = self.new_table(T)
            df = table.get_df(target_indices=list(range(10)), chunk_size=chunk_size)
            assert (df["double"] == 2 * df["square"]).all()
            persisted = read_persistence(self.csv_path)
            assert "double" in persisted.columns
            assert not persisted.isnull().any().any()
            assert sorted(persisted["i"]) == list(range(10))
            # New rows can be appended afterwards
            table = self.new_table(T)
            table.get_df(target_indices=list(range(15)), chunk_size=chunk_size)
            persisted = read_persistence(self.csv_path)
            assert sorted(persisted["i"]) == list(range(15))
            assert not persisted.isnull().any().any()

    def test_new_column_only_for_the_requested_rows(self):
        T = type("T", (BaseTable,), {})
        table = self.new_table(T)
        table.get_df(target_indices=list(range(10)), chunk_size=4)
        enb.Table.add_column_function(
            T, lambda self, index, row: 2 * row["square"], enb.tables.ColumnProperties("double"))
        table = self.new_table(T)
        table.get_df(target_indices=[2, 3])
        persisted = read_persistence(self.csv_path).set_index("i")
        assert persisted["double"].notna().sum() == 2
        assert persisted["double"].dtype == np.float64
        assert (persisted.loc[[2, 3], "double"] == [8, 18]).all()
        # The rest is completed when requested, and the column becomes integer again, as read_csv would infer
        table = self.new_table(T)
        df = table.get_df(target_indices=list(range(10)))
        assert (df["double"] == 2 * df["square"]).all()
        assert read_persistence(self.csv_path)["double"].dtype == np.int64

    def test_removed_column(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(6)), chunk_size=2)

        class Fewer(enb.Table, CountingMixin):
            def column_square(self, index, row):
                return index * index

        table = self.new_table(Fewer)
        table.get_df(target_indices=list(range(6, 12)), chunk_size=2)
        persisted = read_persistence(self.csv_path)
        assert "name" not in persisted.columns and "ratio" not in persisted.columns, list(persisted.columns)
        assert sorted(persisted["i"]) == list(range(12))
        assert not persisted.isnull().any().any()
        table.export_csv()
        assert "name" not in pd.read_csv(self.csv_path).columns
        table = self.new_table(Fewer)
        table.get_df(target_indices=list(range(12, 18)), chunk_size=2)
        assert table.counts["checkpoint"] == 3, table.counts
        assert sorted(read_persistence(self.csv_path)["i"]) == list(range(18))

    def test_removed_columns_are_kept_with_the_option(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(6)), chunk_size=2)

        class Fewer(enb.Table, CountingMixin):
            def column_square(self, index, row):
                return index * index

        old = enb.config.options.keep_removed_columns
        enb.config.options.keep_removed_columns = True
        try:
            table = self.new_table(Fewer)
            # Rows 0-5 are stored and complete, rows 6-11 are new
            table.get_df(target_indices=list(range(6, 12)), chunk_size=2)
            table = self.new_table(Fewer)
            table.get_df(target_indices=[0, 1], overwrite=True)
        finally:
            enb.config.options.keep_removed_columns = old
        persisted = read_persistence(self.csv_path).set_index("i")
        assert "name" in persisted.columns and "ratio" in persisted.columns, list(persisted.columns)
        assert sorted(persisted.index) == list(range(12))
        # the rows that were computed again keep the old values of the removed columns, the new rows leave them empty

        assert persisted.loc[[0, 1, 2, 3, 4, 5], "name"].notna().all()
        assert persisted.loc[list(range(6, 12)), "name"].isna().all()
        # Without the option, they are dropped at the next write
        table = self.new_table(Fewer)
        table.get_df(target_indices=[12, 13])
        assert "name" not in read_persistence(self.csv_path).columns

    def test_ast_and_object_columns(self):
        indices = list("abcdefghij")
        table = TypesTable(csv_support_path=self.csv_path)
        table.get_df(target_indices=indices[:4], chunk_size=2)
        table.get_df(target_indices=indices, chunk_size=3)

        fresh = TypesTable(csv_support_path=self.csv_path)
        df = fresh.get_df(target_indices=indices, chunk_size=3)
        assert len(df) == len(indices)
        assert all(isinstance(v, CustomType) for v in df["custom_type_column"])
        assert list(df["custom_type_column"].apply(lambda v: v.custom_prop)) == [1] * len(indices)
        assert list(df["first_last_dict"]) == [dict(first=c, last=c) for c in df["index"]]
        assert list(df["uppercase"]) == [c.upper() for c in df["index"]]
        assert df["first_last_iterable"].apply(lambda v: isinstance(v, tuple)).all(), "tuples stay tuples"

    def test_ignored_columns(self):
        class T(BaseTable):
            ignored_columns = ["ratio"]

        table = self.new_table(T)
        table.get_df(target_indices=list(range(5)), chunk_size=2)
        table = self.new_table(T)
        table.get_df(target_indices=list(range(3, 12)), chunk_size=2)
        assert table.counts["checkpoint"] == 4, table.counts
        persisted = read_persistence(self.csv_path)
        assert sorted(persisted["i"]) == list(range(12))
        assert "ratio" not in persisted.columns
        assert (persisted["square"] == persisted["i"] ** 2).all()

    def test_empty_target(self):
        table = self.new_table()
        with self.assertRaises(ValueError):
            table.get_df(target_indices=[])
        assert not os.path.exists(self.csv_path) and not os.path.exists(self.folder)

    def test_chunked_equals_unchunked(self):
        results = {}
        for chunk_size in (1, 3, 7, None):
            self.reset()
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
        """A run killed between two checkpoints keeps all the completed chunks and never a partial one."""
        self.addCleanup(setattr, enb.tables._storage, "LEFTOVER_AGE_SECONDS", enb.tables._storage.LEFTOVER_AGE_SECONDS)
        enb.tables._storage.LEFTOVER_AGE_SECONDS = 0  # the killed run left old files, as far as the next writer cares
        stores = enb.tables._storage._open_stores  # pylint: disable=protected-access

        class Killed(BaseException):
            pass

        for stage in ("blocks_written", "manifest_swapped"):
            self.reset()
            table = self.new_table()
            table.get_df(target_indices=list(range(4)), chunk_size=2)
            table.export_csv()
            content = self.csv_bytes()
            store = enb.tables._storage.get_store(self.folder, "__atable_index")
            calls = []

            def hook(name, calls=calls, stage=stage):
                if name == stage:
                    calls.append(name)
                    if len(calls) == 3:
                        raise Killed()

            store.fault_hook = hook
            table = self.new_table()
            with self.assertRaises(Killed):
                table.get_df(target_indices=list(range(4, 20)), chunk_size=2)
            store.fault_hook = None
            store.release_writer()
            stores.clear()   # as a new process would see it
            # Chunks 1 and 2 are complete; the third chunk is either wholly there or wholly absent
            persisted = read_persistence(self.csv_path)
            assert len(persisted) == (8 if stage == "blocks_written" else 10), (stage, len(persisted))
            assert persisted["__atable_index"].is_unique
            assert not persisted.isnull().any().any()
            assert (persisted["square"] == persisted["i"] ** 2).all()
            assert self.csv_bytes() == content, "the CSV is exported only at the end of a get_df"
            # Resume: the missing rows are computed, nothing is duplicated
            table = self.new_table()
            df = table.get_df(target_indices=list(range(20)), chunk_size=3)
            assert len(df) == 20
            persisted = read_persistence(self.csv_path)
            assert persisted["__atable_index"].is_unique and sorted(persisted["i"]) == list(range(20))
            assert (persisted["square"] == persisted["i"] ** 2).all()
            table.export_csv()
            assert len(pd.read_csv(self.csv_path)) == 20
            live = {b["file"] for b in persistence_store(self.csv_path).blocks}
            assert {f for f in os.listdir(self.folder) if f.startswith("block_")} == live

    def test_external_modification_is_seen(self):
        """The store is read again when someone else replaces its manifest."""
        table = self.new_table(BaseTable)
        table.get_df(target_indices=list(range(4)))
        other = persistence_store(self.csv_path)
        other.commit(table.indices_and_columns, updates=table._load_rows(target_locs=["(0,)"]).assign(
            name="modified"))
        df = table.get_df(target_indices=[0, 1])
        assert list(df["name"]) == ["modified", "name_1"]
        other.release_writer()

    def test_modification_between_chunks_is_seen(self):
        """Another writer changes the store between two chunks of one get_df: nothing of it is lost."""
        table = self.new_table(BaseTable)
        table.get_df(target_indices=list(range(4)))

        def other_writer(call):
            if call == 1:
                other = persistence_store(self.csv_path)
                current = table._load_rows(target_locs=["(0,)"])
                other.commit(table.indices_and_columns, updates=current.assign(name="modified"))
                other.release_writer()

        table = self.new_table(HookTable)
        table.hook = other_writer
        table.get_df(target_indices=list(range(4, 16)), chunk_size=4)
        persisted = read_persistence(self.csv_path).set_index("i")
        assert persisted.loc[0, "name"] == "modified"
        assert sorted(persisted.index) == list(range(16))
        assert not persisted.isnull().any().any()

    def test_second_writer_process_is_refused(self):
        """Only one writer process per table: a second live one gets a clear error and writes nothing."""
        table = self.new_table(BaseTable)
        table.get_df(target_indices=list(range(4)))
        code = (
            "import enb, enb.tables as tables\n"
            "from enb.tables._storage import StoreLockedError\n"
            "class T(tables.Table):\n"
            "    def column_square(self, index, row):\n"
            "        return index * index\n"
            f"t = T(index='i', csv_support_path={self.csv_path!r})\n"
            "try:\n"
            "    t.get_df(target_indices=list(range(10)))\n"
            "except StoreLockedError as ex:\n"
            "    print('LOCKED', ex)\n")
        import subprocess, sys  # pylint: disable=import-outside-toplevel,multiple-imports
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=False,
                                cwd=self.tmp_dir.name)
        assert "LOCKED" in result.stdout and "Only one writer" in result.stdout, result.stdout + result.stderr
        assert len(read_persistence(self.csv_path)) == 4

    def test_old_csv_is_imported_once(self):
        """With no Parquet folder, an existing CSV file is imported (and left untouched)."""
        table = self.new_table()
        table.get_df(target_indices=list(range(8)), chunk_size=4)
        table.export_csv()
        old_csv = self.csv_bytes()
        expected = pd.read_csv(self.csv_path, low_memory=False)
        shutil.rmtree(self.folder)
        enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access
        table = self.new_table()
        df = table.get_df(target_indices=list(range(4)))
        assert table.counts["checkpoint"] == 0, "complete rows: nothing computed"
        assert self.csv_bytes() == old_csv, "the imported CSV is not touched"
        assert os.path.isdir(self.folder)
        pd.testing.assert_frame_equal(read_persistence(self.csv_path), expected.assign(), check_exact=False)
        # The folder is the source of truth from now on: more rows are appended to it
        df = table.get_df(target_indices=list(range(12)), chunk_size=4)
        assert len(df) == 12
        assert len(read_persistence(self.csv_path)) == 12
        table.export_csv()
        assert len(pd.read_csv(self.csv_path)) == 12

    def test_duplicated_rows_in_old_csv_are_repaired(self):
        table = self.new_table(BaseTable)
        table.get_df(target_indices=list(range(6)))
        table.export_csv()
        with open(self.csv_path, "rb") as f:
            lines = f.read().split(b"\n")
        with open(self.csv_path, "wb") as f:
            f.write(b"\n".join(lines + lines[2:4]))  # rows 1 and 2 duplicated
        shutil.rmtree(self.folder)
        enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access
        table = self.new_table(BaseTable)
        df = table.get_df(target_indices=list(range(9)), chunk_size=3)
        assert len(df) == 9
        persisted = read_persistence(self.csv_path)
        assert persisted["i"].is_unique and sorted(persisted["i"]) == list(range(9))

    def test_append_then_update_in_one_call(self):
        """Chunk 0 appends new rows, chunk 1 completes existing rows."""
        self.new_table(BaseTable).get_df(target_indices=list(range(4)))
        # Make the stored rows incomplete by emptying a column
        store = persistence_store(self.csv_path)
        table = self.new_table(BaseTable)
        stored = table._load_rows(target_locs=None)
        stored["name"] = np.nan
        store.commit(table.indices_and_columns, updates=stored)
        store.release_writer()
        table = self.new_table(BaseTable)
        table.get_df(target_indices=list(range(10, 14)) + list(range(4)), chunk_size=4)
        assert table.counts["checkpoint"] == 2, table.counts
        persisted = read_persistence(self.csv_path)
        assert persisted["i"].is_unique
        assert sorted(persisted["i"]) == [0, 1, 2, 3, 10, 11, 12, 13]
        assert not persisted.isnull().any().any()

    def test_store_is_never_serialized(self):
        """Tables and their methods are sent to parallel workers: the store must not travel with them."""
        table = self.new_table(BaseTable)
        table.get_df(target_indices=list(range(300)))
        store = enb.tables._storage.get_store(self.folder, "__atable_index")
        assert len(store.keys()) == 300
        assert len(pickle.dumps(store)) < 2000
        assert len(pickle.dumps(enb.tables._storage._open_stores)) < 4000  # pylint: disable=protected-access

    def test_scope_not_kept_after_get_df(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(4)), chunk_size=2)
        assert id(table) not in enb.tables.table._persistence_scope_depths  # pylint: disable=protected-access

    def test_remove_persistence(self):
        table = self.new_table()
        table.get_df(target_indices=list(range(4)))
        table.export_csv()
        assert os.path.isdir(self.folder) and os.path.isfile(self.csv_path)
        table.remove_persistence()
        assert not os.path.exists(self.folder) and not os.path.exists(self.csv_path)
        assert len(self.new_table().get_df(target_indices=list(range(4)))) == 4


class TestSummaryTablePersistence(unittest.TestCase):
    def test_summary_table_chunks(self):
        class Summary(enb.tables.SummaryTable):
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


class SquareTask(enb.experiments.ExperimentTask):
    def __init__(self, k):
        super().__init__(param_dict=dict(k=k))


class SizeExperiment(enb.Experiment):
    @enb.tables.column_function("scaled_size")
    def set_scaled_size(self, index, row):
        path, task = self.index_to_path_task(index)
        row[_column_name] = os.path.getsize(path) * task.param_dict["k"]


def make_raw_images(dir_path, count):
    random_state = np.random.RandomState(0)
    paths = []
    for i in range(count):
        path = os.path.join(dir_path, f"img{i}-2x{4 + i}x{5 + i}_u8be.raw")
        enb.datasets.dump_array_bsq(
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
                    exp.export_csv()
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


class DispatchCountMixin:
    """Record the indices that compute_target_rows sends to the workers."""

    def start_recording(self):
        self.dispatched = []
        original = self.compute_target_rows

        def wrapper(*args, **kwargs):
            self.dispatched.extend(kwargs["target_indices"])
            return original(*args, **kwargs)

        self.compute_target_rows = wrapper


class RecordingTable(BaseTable, DispatchCountMixin):
    pass


class AllNanTable(enb.Table, DispatchCountMixin):
    @enb.tables.column_function("valid", nan_is_valid=True)
    def set_valid(self, index, row):
        row["valid"] = float("nan")


class TestRowsAreNotDispatchedAgain(unittest.TestCase):
    """Rows that are stored complete are never sent to the workers again: only the missing rows,
    the rows with a missing cell (e.g., a column added later), or every row with overwrite."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.csv_path = os.path.join(self.tmp_dir.name, "persistence_Table.csv")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def get_df(self, cls, target_indices, **kwargs):
        table = cls(index="i", csv_support_path=self.csv_path)
        table.start_recording()
        df = table.get_df(target_indices=target_indices, **kwargs)
        return df, sorted(table.dispatched)

    def test_complete_rows_are_not_dispatched(self):
        for chunk_size in (None, 4):
            shutil.rmtree(enb.tables.persistence_folder_of(self.csv_path), ignore_errors=True)
            df, dispatched = self.get_df(RecordingTable, list(range(10)), chunk_size=chunk_size)
            assert dispatched == list(range(10)), dispatched
            for _ in range(2):
                df_again, dispatched = self.get_df(RecordingTable, list(range(10)), chunk_size=chunk_size)
                assert dispatched == [], dispatched
                assert df_again.equals(df)
            # A subset of the stored rows, in another order
            df_again, dispatched = self.get_df(RecordingTable, [7, 2, 5], chunk_size=chunk_size)
            assert dispatched == [], dispatched
            assert df_again.equals(df.loc[df_again.index])

    def test_only_the_missing_rows_are_dispatched(self):
        self.get_df(RecordingTable, list(range(10)))
        df, dispatched = self.get_df(RecordingTable, list(range(5, 15)))
        assert dispatched == list(range(10, 15)), dispatched
        assert len(df) == 10

    def test_only_the_rows_with_missing_cells_are_dispatched(self):
        T = type("T", (RecordingTable,), {})
        self.get_df(T, list(range(10)))
        enb.Table.add_column_function(
            T, lambda self, index, row: 2 * row["square"], enb.tables.ColumnProperties("double"))
        # The column added later is computed for the requested rows only
        _, dispatched = self.get_df(T, [2, 3])
        assert dispatched == [2, 3], dispatched
        # Then only the rows still incomplete for that column are dispatched, with the stored values kept
        before = read_persistence(self.csv_path).set_index("i")
        df, dispatched = self.get_df(T, list(range(10)))
        assert dispatched == [i for i in range(10) if i not in (2, 3)], dispatched
        after = read_persistence(self.csv_path).set_index("i")
        assert (after["double"] == 2 * after["square"]).all()
        stable = [c for c in before.columns if c != "double" and not volatile_column(c)]
        assert after[stable].equals(before[stable])
        assert after.loc[[2, 3], "double"].tolist() == before.loc[[2, 3], "double"].tolist()
        assert after.loc[[2, 3], "row_updated"].tolist() == before.loc[[2, 3], "row_updated"].tolist()
        assert (df["double"] == 2 * df["square"]).all()
        _, dispatched = self.get_df(T, list(range(10)))
        assert dispatched == [], dispatched

    def test_overwrite_dispatches_every_row(self):
        self.get_df(RecordingTable, list(range(10)))
        _, dispatched = self.get_df(RecordingTable, list(range(10)), overwrite=True)
        assert dispatched == list(range(10)), dispatched
        _, dispatched = self.get_df(RecordingTable, [3, 4, 12], overwrite=True)
        assert dispatched == [3, 4, 12], dispatched

    def test_stored_nan_is_not_dispatched_when_valid(self):
        self.get_df(AllNanTable, list(range(6)))
        df, dispatched = self.get_df(AllNanTable, list(range(6)))
        assert dispatched == [], dispatched
        assert df["valid"].isna().all() and len(df) == 6


if __name__ == '__main__':
    unittest.main()


class TestGetDfAll(unittest.TestCase):
    """get_df(all=True) returns the complete persisted table without computing or selecting anything."""

    def test_all(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "persistence_TypesTable.csv")
            indices = ["a", "bc", "def"]
            TypesTable(index="index", csv_support_path=path).get_df(target_indices=indices[:2])
            table = TypesTable(index="index", csv_support_path=path)
            everything = table.get_df(all=True, fill=False)
            self.assertEqual(list(everything["index"]), indices[:2])
            self.assertEqual(list(everything["uppercase"]), ["A", "BC"])
            # Same as asking for those rows, and nothing was added
            selected = table.get_df(target_indices=indices[:2], fill=False)
            self.assertEqual(list(everything.columns), list(selected.columns))
            self.assertEqual(list(everything["uppercase"]), list(selected["uppercase"]))
            with self.assertRaises(ValueError):
                table.get_df(all=True)                                       # fill must be explicitly False
            with self.assertRaises(ValueError):
                table.get_df(all=True, target_indices=["a"])
            with self.assertRaises(ValueError):
                table.get_df(all=True, fill=True)

    def test_all_in_file_properties_table_does_not_scan_the_dataset(self):
        with tempfile.TemporaryDirectory() as d:
            data = os.path.join(d, "data")
            os.makedirs(data)
            for name in ("x.raw", "y.raw"):
                with open(os.path.join(data, name), "wb") as f:
                    f.write(b"abc")
            path = os.path.join(d, "persistence_FilePropertiesTable.csv")
            table = enb.datasets.FilePropertiesTable(base_dir=data, csv_support_path=path)
            self.assertEqual(len(table.get_df()), 2)
            os.remove(os.path.join(data, "y.raw"))        # no longer in the dataset, still stored
            table = enb.datasets.FilePropertiesTable(base_dir=data, csv_support_path=path)
            self.assertEqual(len(table.get_df(all=True, fill=False)), 2)
            with self.assertRaises(ValueError):
                table.get_df(all=True)                      # fill defaults to True here
            self.assertEqual(len(table.get_df()), 1)        # the usual call still selects from the dataset


class TestSlowStepMessage(unittest.TestCase):
    """The messages of the silent steps of big tables (reloading the table, fsync) are info messages."""

    def test_messages_are_debug_and_only_for_big_tables(self):
        import unittest.mock
        with unittest.mock.patch.object(enb.logger, "info") as info, \
                unittest.mock.patch("builtins.print") as printed:
            with enb.Table._slow_step_message(enb.tables.table.SLOW_STEP_MIN_ROWS - 1, "small"):
                pass
            with enb.Table._slow_step_message(enb.tables.table.SLOW_STEP_MIN_ROWS, "big"):
                pass
        info.assert_called_once_with("big...")
        printed.assert_not_called()
